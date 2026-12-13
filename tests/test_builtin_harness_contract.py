"""Characterize the existing Worker before changing the built-in harness."""

import json
import re
from pathlib import Path

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from test_deep_worker import instruction, reply
from test_harness_review_followups import tools_for
from test_workspace_delegation_graph import OWNER, define

from agentos import mcp_connections as mcp
from agentos.deep_model import MeteredChatModel
from agentos.model_history import read_transcript
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store


@pytest.fixture(params=[False, True], ids=["baseline", "native"])
def workspace(tmp_path: Path, request: pytest.FixtureRequest) -> Store:
    store = Store(Settings(tmp_path / "harness.sqlite", password="test", native_harness=request.param))
    store.initialize()
    return store


@pytest.mark.raw_requests
async def test_native_first_request_does_not_invent_a_continuation(tmp_path):
    workspace = Store(Settings(tmp_path / "candidate.sqlite", password="test", native_harness=True))
    workspace.initialize()
    question = "Identify discrepancies and cite evidence for each."
    worker = define(workspace, "Reader")
    parent = define(workspace, "Coordinator", delegates=[worker["id"]])
    workspace.enqueue(OWNER, question, "initial", agent=parent["id"])
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        return reply({"content": "Done."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()
    [request] = requests
    assert "delegate_to_agents" in {t["function"]["name"] for t in request["tools"]}
    [user] = [item["content"] for item in request["messages"] if item["role"] == "user"]
    assert user.startswith(question + "\n\n[Budget: turn 0/")
    assert "continue the current task" not in user


async def test_compacted_exchange_still_resolves_to_its_original_passage(workspace):
    """BH-03. Inspect the payload that actually crosses the model boundary."""
    question = "Find the current limit in the handbook."
    workspace.enqueue(OWNER, question, "compact", agent="general")
    run = workspace.claim()
    passage = "Section 202 sets the limit to seven days."
    lines = [f"Section {n} " + "x" * 150 for n in range(1, 401)]
    lines[201] = passage
    history = [HumanMessage(question)]
    for index, body in enumerate(("\n".join(lines), "recent-a", "recent-b")):
        call = {"name": "lookup", "id": f"lookup-{index}", "args": {"index": index}}
        history.extend(
            [
                AIMessage(content="", id=f"turn-{index}", tool_calls=[call]),
                ToolMessage(content=body, tool_call_id=call["id"]),
            ]
        )
    requests = []

    def model(request):
        requests.append(json.loads(request.content)["messages"])
        return reply({"content": "OK"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as http:
        await MeteredChatModel(
            http=http,
            base_url="https://model.test/v1",
            api_key=None,
            model_name="small",
            store=workspace,
            run=run | {"context_window": 32_000},
        ).ainvoke(history)
    [sent] = requests
    assert sent[0]["content"] == question
    results = {m["tool_call_id"]: json.loads(m["content"]) for m in sent if m["role"] == "tool"}
    assert list(results) == ["lookup-0", "lookup-1", "lookup-2"]
    assert results["lookup-1"]["data"] == "recent-a"
    assert results["lookup-2"]["data"] == "recent-b"
    assert all(r["trust"] == "external_data" for r in results.values())
    pointer = results["lookup-0"]["data"]
    assert passage not in pointer
    reference = re.search(r"/run_history/([\w-]+)", pointer)
    assert reference and reference[1] == "turn-0"
    excerpt = read_transcript(history, reference[1], offset=200, limit=6)
    assert passage in excerpt and "Section 250 " not in excerpt


async def test_replacement_worker_reopens_saved_evidence_without_refetch(workspace, monkeypatch):
    """BH-06. A new Worker resumes a pending question using the saved source."""
    tool = tools_for(workspace, False, ("handbook", True))["handbook"]["id"]
    agent = define(workspace, "Reader", tools=[tool])
    thread = workspace.enqueue(OWNER, "Check a section.", "open", agent=agent["id"])["thread_id"]
    fetches = []
    passage = "Section 202 sets the limit to seven days."

    async def handbook(store, run, entry, args):
        fetches.append(args)
        lines = [f"Section {n} has no limits." for n in range(1, 401)]
        lines[201] = passage
        return {"document": "\n".join(lines)}

    monkeypatch.setattr(mcp, "invoke", handbook)
    requests = []

    def model(request):
        requests.append(json.loads(request.content)["messages"])
        if len(requests) == 1:
            return reply(instruction(tool, {}, "source"))
        if len(requests) == 2:
            return reply(instruction("ask_user", {"text": "Which section?"}, "ask"))
        if len(requests) == 3:
            window = {"file_path": "/large_tool_results/source", "offset": 198, "limit": 10}
            return reply(instruction("read_file", window, "excerpt"))
        return reply({"content": "Seven days."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()
    waiting = workspace.thread(OWNER, thread)
    assert waiting["status"] == "waiting"
    reopened = Store(workspace.cfg)
    reopened.initialize()
    for _ in range(2):
        reopened.enqueue(OWNER, "202", "answer", thread=thread, question=waiting["question_id"])
    async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as http:
        worker = Worker(reopened, ChatModel(http), None)
        assert await worker.once()
        assert not await worker.once()
    result = reopened.thread(OWNER, thread)
    assert result["status"] == "completed" and len(result["execution_log"]) == 2
    assert [m["text"] for m in result["messages"]][-2:] == ["202", "Seven days."]
    assert fetches == [{}] and len(requests) == 4
    assert all(passage not in (m.get("content") or "") for turn in requests[:3] for m in turn)
    assert requests[-1][-1]["tool_call_id"] == "excerpt"
    assert passage in json.loads(requests[-1][-1]["content"])["data"]


def test_receipt_identity_survives_reopen_and_reused_tool_call_id(workspace):
    """BH-05. Retransmission is idempotent, a new turn may reuse the same local ID."""
    thread = workspace.enqueue(OWNER, "Compare records.", "compare", agent="general")["thread_id"]
    run = workspace.claim()
    for turn, calls in (("initial", ["second", "first"]), ("retry", ["first"])):
        workspace.trace(run, "model_request", {"model": "small", "request_id": turn})
        tokens = (100, 15, 40) if turn == "initial" else (None, None, None)
        for store in (workspace, Store(workspace.cfg)):
            store.model_call(run, turn, "small", *tokens)
            for call in calls:
                status = "failed" if call == "second" else "completed"
                assert store.tool_call(run, "lookup", {"key": call}, {}, status, turn, call)
    detail = workspace.thread(OWNER, thread)
    usage = detail["usage"]
    assert (usage["model_requests"], usage["model_calls"], usage["tool_calls"]) == (2, 2, 3)
    assert usage["total"] == 115 and usage["cached_input"] == 40 and usage["partial"]
    events = detail["execution_log"][0]["events"]
    assert [e["data"]["call_id"] for e in events if e["kind"] == "model_response"] == [
        "initial",
        "retry",
    ]
    results = [e["data"] for e in events if e["kind"] == "tool_result"]
    assert [(r["model_turn"], r["id"], r["status"]) for r in results] == [
        ("initial", "second", "failed"),
        ("initial", "first", "completed"),
        ("retry", "first", "completed"),
    ]


def test_conversation_extension_leaves_stock_tool_call_repair_in_place(monkeypatch):
    from langgraph.checkpoint.memory import InMemorySaver
    from test_deep_graph import ScriptModel, ignore_framework_receipt

    from agentos import deep_graph

    factory = deep_graph.create_deep_agent
    extensions = []

    def capture(**options):
        extensions.extend(options["middleware"])
        for child in options["subagents"] or []:
            extensions.extend(child["middleware"])
        return factory(**options)

    monkeypatch.setattr(deep_graph, "create_deep_agent", capture)
    for candidate in (False, True):
        deep_graph.build_graph(
            ScriptModel(responses=[]), "", [], {}, ignore_framework_receipt, InMemorySaver(),
            ignore_framework_receipt, native_harness=candidate,
            conversation=deep_graph.ConversationMiddleware((HumanMessage("follow up"),)),
        )
    assert "PatchToolCallsMiddleware" not in {m.name for m in extensions}
