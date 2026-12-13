"""BH-10. Probe the real Deep Agents tool node and the platform's scheduling boundary."""

import asyncio
import json
from threading import Barrier

import httpx
import pytest
from deepagents import create_deep_agent
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import Field
from test_deep_worker import instruction, reply
from test_harness_review_followups import tools_for
from test_workspace_delegation_graph import OWNER

from agentos import mcp_connections as mcp
from agentos.deep_graph import build_graph
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store
from agentos.tool_batch import before_receipt, dispatch_step


def pair():
    return [
        {
            "name": "task",
            "args": {"description": key, "subagent_type": "general-purpose"},
            "id": key,
        }
        for key in ("left", "right")
    ]


class Probe(BaseChatModel):
    """A start barrier distinguishes overlap from merely completing quickly."""

    wait_for_pair: bool = True
    both_started: asyncio.Event = Field(default_factory=asyncio.Event)
    entered: asyncio.Event = Field(default_factory=asyncio.Event)
    timeline: list[str] = Field(default_factory=list)

    @property
    def _llm_type(self):
        return "native-probe"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, *args, **kwargs):
        raise AssertionError("async model only")

    async def _agenerate(self, messages, **kwargs):
        user = next(m.content for m in messages if isinstance(m, HumanMessage))
        if user == "compare":
            response = (
                AIMessage(content="done")
                if any(isinstance(m, ToolMessage) for m in messages)
                else AIMessage(id="pair", content="", tool_calls=pair())
            )
        else:
            self.timeline.append(f"start:{user}")
            if self.wait_for_pair:
                if len(self.timeline) == 2:
                    self.both_started.set()
                try:
                    await asyncio.wait_for(self.both_started.wait(), 1)
                    if user == "left":
                        await asyncio.wait_for(self.entered.wait(), 1)
                except TimeoutError:
                    self.timeline.append("serialized")
            elif user == "left":
                await asyncio.sleep(0.03)
            self.timeline.append(f"end:{user}")
            if user == "right":
                self.entered.set()
            response = AIMessage(content=f"result:{user}")
        return ChatResult(generations=[ChatGeneration(message=response)])


@pytest.mark.parametrize(
    "mode", ["factory", "platform", "read", "write", "unknown", "resume", "legacy"]
)
async def test_local_children_observe_effects_and_receipt_order(mode):
    overlap = mode in {"factory", "platform", "read"}
    model = Probe(wait_for_pair=overlap)
    receipts = []
    starts = []

    async def requested(name, turn, call):
        starts.append((name, turn, call))

    async def receipt(name, status, turn, call, evidence):
        await before_receipt()
        receipts.append((name, call, status, dispatch_step()))

    async def unexpected(*args):
        pytest.fail("the probe requests no external actions")

    plugins = {}
    if mode in {"read", "write", "unknown"}:
        definition = {"description": "Read only", "parameters": {"type": "object"}}
        if mode != "unknown":
            definition["read_only"] = mode == "read"
        plugins = {"lookup": definition}
    graph = (
        create_deep_agent(model=model, checkpointer=InMemorySaver()).with_config(max_concurrency=8)
        if mode == "factory"
        else build_graph(
            model,
            "",
            list(plugins),
            plugins,
            unexpected,
            InMemorySaver(),
            receipt,
            serial_resume=mode == "resume",
            native_harness=mode != "legacy",
            framework_request=requested,
        )
    )
    result = await asyncio.wait_for(
        graph.ainvoke({"messages": [("user", "compare")]}, {"configurable": {"thread_id": "test"}}),
        8,
    )
    if overlap:
        assert sorted(model.timeline[:2]) == ["start:left", "start:right"], model.timeline
        assert model.timeline[2:] == ["end:right", "end:left"]
    else:
        assert model.timeline == ["start:left", "end:left", "start:right", "end:right"]
    assert [
        (m.tool_call_id, m.content) for m in result["messages"] if isinstance(m, ToolMessage)
    ] == [
        ("left", "result:left"),
        ("right", "result:right"),
    ]
    if mode != "factory":
        assert sorted(starts) == [("task", "pair", "left"), ("task", "pair", "right")]
        assert receipts == [
            ("task", "left", "completed", "turn-1/0"),
            ("task", "right", "completed", "turn-1/1"),
        ]


@pytest.mark.parametrize("mode", ["direct", "decline", "delayed", "fallback"])
async def test_model_decides_whether_and_when_to_delegate(tmp_path, monkeypatch, mode):
    workspace = Store(Settings(tmp_path / "parallel.sqlite", password="test", native_harness=True))
    workspace.initialize()
    lookup = tools_for(workspace, False, ("lookup", True))["lookup"]["id"]
    agent = workspace.save_agent(
        OWNER,
        {
            "name": "Reader",
            "model": "small",
            "instructions": "Compare records.",
            "tools": [lookup],
            "reasoning_enabled": True,
            "reasoning_effort": "high" if mode in {"direct", "decline"} else "low",
        },
    )
    thread = workspace.enqueue(OWNER, "compare", "choice", agent=agent["id"])["thread_id"]
    requests = []
    steps = {}
    right_done = asyncio.Event()
    exits = []
    # Force both same-ID business receipts to exist before either offload is logged.
    both_stored = Barrier(2, timeout=4)
    record_saved = workspace.saved_tool_result

    def simultaneous_saves(*args, **kwargs):
        both_stored.wait()
        record_saved(*args, **kwargs)

    monkeypatch.setattr(workspace, "saved_tool_result", simultaneous_saves)

    async def read(store, run, entry, args):
        key = args["record"]
        steps[key] = run["dispatch_step"]
        return f"record:{key}" if key == "seed" else f"record:{key}\n" * 1000

    async def provider(request):
        body = json.loads(request.content)
        requests.append(body)
        if mode == "fallback" and len(requests) == 1:
            return httpx.Response(
                400, json={"error": {"message": "unsupported parameter reasoning_effort"}}
            )
        messages = body["messages"]
        user = next(m["content"] for m in messages if m["role"] == "user")
        results = [m for m in messages if m["role"] == "tool"]
        if user == "compare":
            if mode == "direct":
                return reply({"content": "direct"})
            if not results:
                return reply(instruction(lookup, {"record": "seed"}, "first"))
            if mode == "decline":
                return reply({"content": "declined"})
            if len(results) == 1:
                return reply(
                    {
                        "tool_calls": [
                            instruction(c["name"], c["args"], c["id"])["tool_calls"][0]
                            for c in pair()
                        ]
                    }
                )
            return reply({"content": "combined"})
        if not results:
            return reply(instruction(lookup, {"record": user}, "shared"))
        if len(results) == 1:
            return reply(
                instruction("write_file", {"file_path": "/mine", "content": user}, "write")
            )
        if len(results) == 2:
            return reply(instruction("read_file", {"file_path": "/mine"}, "read"))
        assert user in json.loads(results[-1]["content"])["data"]
        if user == "right":
            right_done.set()
        else:
            await asyncio.wait_for(right_done.wait(), 2)
        exits.append(user)
        return reply({"content": f"read:{user}"})

    monkeypatch.setattr(mcp, "invoke", read)
    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        await asyncio.wait_for(Worker(workspace, ChatModel(http), None).once(), 10)
    detail = workspace.thread(OWNER, thread)
    assert detail["status"] == "completed", (detail["messages"][-1], steps)
    assert all("write_todos" in {t["function"]["name"] for t in req["tools"]} for req in requests)
    assert requests[0]["reasoning_effort"] == agent["reasoning_effort"]
    if mode in {"direct", "decline"}:
        assert len(requests) == (1 if mode == "direct" else 2)
        assert not exits
        return
    if mode == "fallback":
        assert "reasoning_effort" not in requests[1]
        assert requests[0]["tools"] == requests[1]["tools"]
    assert len(requests) == 11 + int(mode == "fallback")
    assert exits == ["right", "left"]
    assert steps == {"seed": "turn-1/0", "left": "turn-2/0/sub-1/0", "right": "turn-2/1/sub-1/0"}
    assert detail["usage"]["model_calls"] == 11
    assert [c["call_id"] for c in detail["calls"] if c["name"] == "task"] == ["left", "right"]
    assert [c["call_id"] for c in detail["calls"]].count("shared") == 2
    assert [m["tool_call_id"] for m in requests[-1]["messages"] if m["role"] == "tool"] == [
        "first",
        "left",
        "right",
    ]
    events = detail["execution_log"][0]["events"]
    responses = [e["data"] for e in events if e["kind"] == "model_response"]
    assert [r["action"] for r in responses if not r.get("subagent")] == ["tool", "tools", "finish"]
    assert sum(bool(r.get("subagent")) for r in responses) == 8
    saved = [e["data"] for e in events if e["kind"] == "tool_result_saved"]
    assert len(saved) == 2
    assert {s["receipt"] for s in saved} == {
        c["seq"] for c in detail["calls"] if c["call_id"] == "shared"
    }
    assert len({s["path"] for s in saved}) == 2
    pending = set()
    starts = 0
    for event in events:
        if event["kind"] not in {"tool_request", "tool_result"}:
            continue
        data = event["data"]
        key = data["model_turn"], data["id"], data["name"]
        if event["kind"] == "tool_request":
            assert key not in pending
            pending.add(key)
            starts += 1
        else:
            pending.remove(key)
    assert not pending and starts == len(detail["calls"])


@pytest.mark.parametrize("flag", [False, None, "false"])
async def test_interrupted_writer_waits_for_prior_child_and_resumes_without_replay(flag):
    from langgraph.types import Command
    from test_deep_graph import ScriptModel, config, invoke_tool

    model = ScriptModel(
        responses=[
            AIMessage(content="", id="pair", tool_calls=pair()),
            invoke_tool("change", {"part": "left"}, "same"),
            AIMessage(content="result:left"),
            invoke_tool("ask_user", {"text": "Continue?"}, "ask"),
            invoke_tool("change", {"part": "right"}, "same"),
            AIMessage(content="result:right"),
            AIMessage(content="done"),
        ]
    )
    definition = {
        "description": "Read only",
        "parameters": {"type": "object", "properties": {"part": {"type": "string"}}},
        "read_only": flag,
    }
    writes = []
    receipts = []

    async def write(name, args, call_id, turn):
        writes.append((args["part"], dispatch_step()))
        return "accepted"

    async def record(name, status, turn, call_id, evidence):
        await before_receipt()
        receipts.append((name, call_id, status))

    saver = InMemorySaver()

    def graph(resume):
        return build_graph(
            model,
            "",
            ["change"],
            {"change": definition},
            write,
            saver,
            record,
            serial_resume=resume,
            native_harness=True,
        )

    waiting = await asyncio.wait_for(
        graph(False).ainvoke({"messages": [("user", "compare")]}, config("write")),
        6,
    )
    [question] = waiting["__interrupt__"]
    assert writes == [("left", "turn-1/0/sub-1/0")]
    assert receipts == [("task", "left", "completed")]
    result = await asyncio.wait_for(
        graph(True).ainvoke(Command(resume={question.id: "Yes"}), config("write")),
        6,
    )
    assert result["messages"][-1].content == "done"
    assert writes == [("left", "turn-1/0/sub-1/0"), ("right", "turn-1/1/sub-2/0")]
    assert receipts == [("task", "left", "completed"), ("task", "right", "completed")]


@pytest.mark.parametrize("limit,workers", [(None, 5), (2, 5), (None, 1)])
def test_five_queued_contexts_share_the_ceiling_and_wake_once(tmp_path, limit, workers):
    store = Store(Settings(tmp_path / "queue.sqlite", password="test"))
    store.initialize()
    agent = store.save_agent(
        OWNER,
        {
            "name": "Reader",
            "model": "small",
            "instructions": "Compare records.",
            "tools": [],
            "harness_limits": {"child_limit": limit} if limit else {},
        },
    )
    task = store.enqueue(OWNER, "Compare records", "context", agent=agent["id"])
    run = store.claim()
    assignments = [
        {"agent_id": agent["id"], "brief": label, "required_tools": []} for label in "ABCDE"
    ]
    assert store.delegate(
        run,
        assignments,
        isolated=True,
        checkpoint_ref={"checkpoint_id": "point"},
        interrupt_id="handoff",
    )
    active = []
    ceiling = min(limit or 4, workers)
    for _ in range(5):
        active.append(store.claim())
        assert active[-1]
        if len(active) == ceiling:
            if workers > ceiling:
                assert store.claim() is None
            child = active.pop()
            store.finish(child, "completed", child["input"])
            store.finish(child, "completed", "duplicate")
    while active:
        child = active.pop()
        store.finish(child, "completed", child["input"])
    synthesis = store.claim()
    assert synthesis["task"] == task["id"]
    assert [r["answer"] for r in synthesis["delegation_results"]] == list("ABCDE")
    assert store.claim() is None
    store.finish(synthesis, "completed", "combined")
    assert store.claim() is None
    assert [m["text"] for m in store.thread(OWNER, task["thread_id"])["messages"]] == [
        "Compare records",
        "combined",
    ]


async def test_cancel_pair_never_records_a_success_for_an_unfinished_child():
    class WaitingProbe(Probe):
        cancelled: set[str] = Field(default_factory=set)

        async def _agenerate(self, messages, **kwargs):
            user = next(m.content for m in messages if isinstance(m, HumanMessage))
            if user == "compare":
                return await super()._agenerate(messages, **kwargs)
            self.timeline.append(user)
            if len(self.timeline) == 2:
                self.both_started.set()
            try:
                await asyncio.Event().wait()
            finally:
                self.cancelled.add(user)

    model = WaitingProbe()
    receipts = []

    async def unexpected(*args):
        receipts.append(args)

    graph = build_graph(
        model, "", [], {}, unexpected, InMemorySaver(), unexpected, native_harness=True
    )
    invocation = asyncio.create_task(
        graph.ainvoke(
            {"messages": [("user", "compare")]}, {"configurable": {"thread_id": "cancel"}}
        )
    )
    try:
        await asyncio.wait_for(model.both_started.wait(), 2)
    finally:
        invocation.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(invocation, 2)
    assert model.cancelled == {"left", "right"} and not receipts
