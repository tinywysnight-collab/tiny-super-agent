"""BH-03/04. Inspect actual projections, including the model selected after failover."""

import json

import httpx
import pytest
import test_model_connections
from deepagents.middleware.summarization import SummarizationMiddleware
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from test_deep_worker import reply

from agentos import model_recovery
from agentos.deep_model import MeteredChatModel, reserved_summary

OWNER = {"id": "owner", "ws": "workspace"}


workspace = test_model_connections.workspace


def setup_run(workspace):
    store, api, _ = workspace
    connection = (
        api.post(
            "/api/model-connections",
            json={
                "name": "Fallback",
                "base_url": "https://secondary.test",
                "model": "secondary",
                "context_window": 32_000,
            },
        )
        .raise_for_status()
        .json()
    )
    primary = test_model_connections.connection(api, "primary")
    agent = (
        api.post(
            "/api/agents",
            json={
                "name": "Desk",
                "instructions": "Help",
                "tools": [],
                "model_connection": primary["id"],
                "fallback_model_connection": connection["id"],
            },
        )
        .raise_for_status()
        .json()
    )
    thread = store.enqueue(OWNER, "Check the policy", "one", agent=agent["id"])["thread_id"]
    return store, thread, store.claim() | {"native_harness": True}


def exchanges():
    messages = [HumanMessage("Keep my original question.")]
    for i in range(4):
        calls = [{"name": "lookup", "id": f"{i}-{j}", "args": {"index": j}} for j in range(2)]
        messages.append(AIMessage(content=f"Finding {i}", id=f"turn{i}", tool_calls=calls))
        for call in calls:
            body = "Unverified: missing" if i == 0 else "Data"
            messages.append(ToolMessage(content=body + "x" * 17_500, tool_call_id=call["id"]))
    return messages


def make_model(http, store, run, window):
    return MeteredChatModel(
        http=http,
        model_name="primary",
        api_key=None,
        base_url="https://primary.test",
        run=run | {"context_window": window},
        store=store,
    )


async def graph_turn(model, messages):
    """Inspect the real graph middleware even when testing a transport fallback."""
    from deepagents.backends import StateBackend
    from deepagents.middleware.filesystem import FilesystemState
    from langchain.agents import create_agent
    from langgraph.checkpoint.memory import InMemorySaver

    from agentos import native_history

    backend = StateBackend()
    middleware = native_history.history_middleware(model, backend)
    assert isinstance(middleware, SummarizationMiddleware)
    assert middleware.name == "SummarizationMiddleware"
    graph = create_agent(
        model, state_schema=FilesystemState, middleware=[middleware], checkpointer=InMemorySaver()
    )
    return await graph.ainvoke({"messages": messages}, {"configurable": {"thread_id": "candidate"}})


@pytest.mark.parametrize("window", [32_000, 128_000])
async def test_use_framework_summary_trigger_across_model_profiles(workspace, window):
    from deepagents.middleware.summarization import compute_summarization_defaults

    store, thread, run = setup_run(workspace)
    requests = []

    def respond(request):
        data = json.loads(request.content)
        requests.append(data)
        return reply({"content": "Overview" if data.get("max_tokens") else "Done"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        model = make_model(client, store, run, window)
        unit, trigger = compute_summarization_defaults(model)["trigger"]
        assert unit == "fraction"
        for fraction, count in [(trigger - 0.06, 0), (trigger + 0.02, 1)]:
            requests.clear()
            history = exchanges()
            for item in history:
                if isinstance(item, ToolMessage):
                    item.content = "x" * int(window * fraction * 3 / 8)
            await graph_turn(model, history)
            assert sum("max_tokens" in request for request in requests) == count
    events = store.thread(OWNER, thread)["execution_log"][0]["events"]
    assert "history_fraction" not in str(events)


@pytest.mark.parametrize("summary", ["ok", "timeout", "rate_limit", "malformed"])
async def test_native_history_on_first_fallback_and_tool_free_finish(
    workspace, monkeypatch, summary
):
    store, thread, run = setup_run(workspace)
    monkeypatch.setattr(model_recovery, "retry_delay", lambda *_: 0)
    requests, windows = [], []
    native = SummarizationMiddleware.awrap_model_call

    async def inspected(self, req, handler):
        windows.append((req.model.model_name, req.model.profile["max_input_tokens"]))
        return await native(self, req, handler)

    monkeypatch.setattr(SummarizationMiddleware, "awrap_model_call", inspected)

    def respond(request):
        data = json.loads(request.content)
        requests.append(data)
        if data["model"] == "primary" and len(requests) <= model_recovery.MAX_ATTEMPTS:
            return httpx.Response(503, request=request)
        if data.get("max_tokens") == 1536:
            if summary == "timeout":
                raise httpx.ReadTimeout("private body", request=request)
            if summary == "rate_limit":
                return httpx.Response(429, request=request)
            if summary == "malformed":
                return httpx.Response(200, json={"choices": ["garbage"], "usage": ["bad"]})
            return httpx.Response(200, json={"choices": [{"message": {"content": "Overview"}}]})
        return reply({"content": "Done"})

    messages = exchanges()
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        model = make_model(http, store, run, 128_000)
        await graph_turn(model, messages)
        assert model.profile["max_input_tokens"] == 128_000
        assert windows == [("primary", 128_000), ("secondary", 32_000)]
        assert len(requests) == model_recovery.MAX_ATTEMPTS + 2
        primary, reduction, secondary = requests[-3:]
        assert "x" * 17_500 in primary["messages"][2]["content"]
        assert reduction["model"] == secondary["model"] == "secondary"
        assert reduction["max_tokens"] == 1536 and not reduction.get("tools")
        assert "external_data" in reduction["messages"][0]["content"]
        projected = secondary["messages"]
        assert projected[0]["content"] == messages[0].text
        assert "/run_history/turn0" in str(projected)
        assert "Unverified: missing" in str(projected)
        assert ("Overview" in str(projected)) == (summary == "ok")
        assert [m["tool_call_id"] for m in projected[-6:] if m["role"] == "tool"] == [
            "2-0",
            "2-1",
            "3-0",
            "3-1",
        ]
        assert all("x" * 17_500 in m["content"] for m in projected[-6:] if m["role"] == "tool")
        assert len(json.dumps(secondary).encode()) < 32_000 * 0.8 * 3
        assert "x" * 17_500 in messages[2].text
        before = len(requests)
        with reserved_summary():
            await make_model(http, store, run, 32_000).ainvoke(messages)
        assert len(requests) == before + 1
        assert not requests[-1].get("tools") and "max_tokens" not in requests[-1]
    detail = store.thread(OWNER, thread)
    events = detail["execution_log"][0]["events"]
    assert "private body" not in str(events)
    compaction = [e for e in events if e["data"].get("stage") == "compaction"]
    [request_id] = [e["data"]["request_id"] for e in compaction if e["kind"] == "model_request"]
    if summary == "ok":
        [receipt] = [e["data"] for e in compaction if e["kind"] == "model_response"]
        assert receipt["call_id"] == request_id
        assert receipt["input"] is None and receipt["output"] is None
    else:
        [failure] = [e["data"] for e in compaction if e["kind"] == "model_attempt_failed"]
        assert failure["request_id"] == request_id
        assert (
            failure["error"]
            == {
                "timeout": "model_first_data_timeout",
                "rate_limit": "model_http_429",
                "malformed": "invalid_compaction_summary",
            }[summary]
        )
        assert any(e["kind"] == "compaction_degraded" for e in events)


async def test_oversized_summary_keeps_handles_without_sending_a_partial_prefix(workspace):
    store, thread, run = setup_run(workspace)
    sent = []

    def respond(request):
        sent.append(json.loads(request.content))
        return reply({"content": "Done"})

    messages = exchanges()
    messages[2].content += "Late correction " * 6000
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        state = await graph_turn(make_model(http, store, run, 32_000), messages)
    [only] = sent
    assert "max_tokens" not in only
    assert "/run_history/turn0" in str(only["messages"])
    assert any(path.startswith("/conversation_history/") for path in state["files"])
    events = store.thread(OWNER, thread)["execution_log"][0]["events"]
    [failure] = [e for e in events if e["kind"] == "compaction_degraded"]
    assert failure["data"]["error"] == "model_context_exhausted"


async def test_tool_definitions_consume_space_in_one_history_policy(workspace):
    store, _, run = setup_run(workspace)
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        return reply({"content": "OK"})

    history = exchanges()[:10]
    for item in history:
        if isinstance(item, ToolMessage):
            item.content = "y" * 8200
    tools = [{"type": "function", "function": {"name": "lookup", "description": "z" * 44_000}}]
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        model = make_model(http, store, run, 32_000)
        await model.ainvoke(history)
        await model.ainvoke(history, tools=tools)
    plain, with_tools = requests
    assert "y" * 8200 in plain["messages"][2]["content"]
    assert "/run_history/turn0" in with_tools["messages"][2]["content"]
    assert with_tools["messages"][-6:] == plain["messages"][-6:]
    assert len(json.dumps(with_tools).encode()) < 32_000 * 0.95 * 3


async def test_irreducible_exchange_never_leaves_the_worker(workspace):
    from agentos.deep_model import BusinessToolError

    store, thread, run = setup_run(workspace)
    sent = []

    def respond(request):
        sent.append(request.content)
        return reply({"content": "OK"})

    messages = exchanges()
    messages[-4].content = "Private large passage " * 5000
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        model = make_model(http, store, run, 32_000)
        with pytest.raises(BusinessToolError, match="model_context_exhausted"):
            await model.ainvoke(messages)
    assert not sent
    events = store.thread(OWNER, thread)["execution_log"][0]["events"]
    assert "model_context_exhausted" in str(events)
    assert "Private large passage" not in str(events)


async def test_finalization_restores_delivered_support_and_counterevidence(workspace):
    store, _, run = setup_run(workspace)
    sent = []

    def respond(request):
        sent.append(json.loads(request.content))
        return reply({"content": "OK"})

    messages = exchanges()
    messages[2].content = "Section A retires rule 6.\n" + "a" * 1500
    messages[3].content = "Section B restores the equivalent rule.\n" + "b" * 1500
    messages[5].content = "Unverified: access denied."
    messages[6].content = "No further findings."
    # Fit both of the original excerpts and both recent batches inside the budget.
    for item in messages[-6:]:
        if isinstance(item, ToolMessage):
            item.content = "x" * 15_000
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        with reserved_summary():
            await make_model(http, store, run, 32_000).ainvoke(messages)
    [payload] = sent
    assert not payload.get("tools")
    assert "Section A retires" in str(payload["messages"])
    assert "Section B restores" in str(payload["messages"])
    assert "Unverified: access denied." in str(payload["messages"])


@pytest.mark.parametrize("revoked", ["credential", "tool", "expiry"])
async def test_resumed_history_does_not_bypass_revocation(tmp_path, monkeypatch, revoked):
    from cryptography.fernet import Fernet
    from test_deep_worker import instruction
    from test_harness_review_followups import tools_for
    from test_workspace_delegation_graph import define

    from agentos import mcp_connections as mcp
    from agentos.runtime import ChatModel, Worker
    from agentos.store import Settings, Store

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store = Store(Settings(tmp_path / "native.sqlite", password="test", native_harness=True))
    store.initialize()
    tool = tools_for(store, False, ("handbook", True))["handbook"]["id"]
    with store.connection(True) as db:
        db.execute("UPDATE mcp_servers SET auth='pat' WHERE id='test'")
    mcp.set_credential(store, "test", "owner", {"access_token": "fixture"})
    agent = define(store, "Reader", tools=[tool])
    thread = store.enqueue(OWNER, "Look up the entitlement", "one", agent=agent["id"])["thread_id"]
    calls = []

    async def fetch(*args):
        return "restricted-passage " * 500

    monkeypatch.setattr(mcp, "invoke", fetch)

    def respond(request):
        calls.append(request.content)
        if len(calls) == 1:
            return reply(instruction(tool, {}, "handbook"))
        if len(calls) == 2:
            return reply(instruction("ask_user", {"text": "Which paragraph?"}, "ask"))
        return reply({"content": "restricted-passage"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(store, ChatModel(http), None).once()
        waiting = store.thread(OWNER, thread)
        assert waiting["status"] == "waiting"
        if revoked == "tool":
            mcp.replace_catalog(store, "test", [])
        elif revoked == "expiry":
            mcp.set_credential(store, "test", "owner", {"access_token": "expired", "expires_at": 0})
        else:
            mcp.forget(store, "test", "owner")
        reopened = Store(store.cfg)
        reopened.initialize()
        reopened.enqueue(OWNER, "2", "reply", thread=thread, question=waiting["question_id"])
        assert await Worker(reopened, ChatModel(http), None).once()
    assert len(calls) == 2
    detail = reopened.thread(OWNER, thread)
    assert "source_unavailable" in str(detail["execution_log"][-1])
    assert "restricted-passage" not in str(detail["messages"])


@pytest.mark.parametrize("child", [False, True])
async def test_candidate_graph_uses_the_same_native_policy_in_each_scope(workspace, child):
    from langgraph.checkpoint.memory import InMemorySaver
    from test_deep_worker import instruction

    from agentos.deep_graph import build_graph

    store, _, run = setup_run(workspace)
    requests, calls = [], []

    async def fetch(name, args, call_id, turn):
        calls.append(call_id)
        return f"Delivered section {call_id}."

    async def record(*args):
        pass

    def respond(request):
        data = json.loads(request.content)
        requests.append(data)
        if data.get("max_tokens"):
            assert data["max_tokens"] == 1536
            assert "Delivered section item-0." in str(data)
            assert "private thoughts" not in str(data)
            return reply({"content": "Condensed findings"})
        if child and len(requests) == 1:
            return reply(
                instruction(
                    "task",
                    {"description": "Collect data", "subagent_type": "general-purpose"},
                    "child",
                )
            )
        if len(calls) < 4:
            return reply(
                instruction("lookup", {}, f"item-{len(calls)}")
                # Cross the stock profile trigger on the fourth exchange even
                # with the smaller tool list offered to the local child.
                | {"reasoning_content": "private thoughts " * 1180}
            )
        return reply({"content": "Completed."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        model = make_model(http, store, run | {"tools": ["lookup"]}, 32_000)
        spec = {"description": "Look up data.", "parameters": {"type": "object"}, "read_only": True}
        graph = build_graph(
            model,
            "",
            ["lookup"],
            {"lookup": spec},
            fetch,
            InMemorySaver(),
            record,
            native_harness=True,
        )
        await graph.ainvoke(
            {"messages": [("user", "Collect data")]}, {"configurable": {"thread_id": "test"}}
        )
    assert len([b for b in requests if b.get("max_tokens")]) == 1
    [projected] = [b for b in requests if "Condensed findings" in str(b)]
    assert "Collect data" in str(projected)
    assert "/run_history/" in str(projected)
    assert [m["tool_call_id"] for m in projected["messages"] if m["role"] == "tool"] == [
        "item-2",
        "item-3",
    ]
    assert calls == [f"item-{n}" for n in range(4)]


@pytest.mark.parametrize("window", [32_000, 128_000])
async def test_thirty_six_batches_retain_pairing_and_a_stable_prefix(workspace, window):
    store, _, run = setup_run(workspace)
    seen = []

    def respond(request):
        seen.append(json.loads(request.content))
        return reply({"content": "Checked"})

    messages = [HumanMessage("Find unresolved gaps.")]
    for i in range(36):
        calls = [{"name": "lookup", "id": f"{i}-{j}", "args": {"page": i}} for j in range(2)]
        text = "Finding: missing end date. Which month?" if i == 0 else ""
        messages.append(AIMessage(content=text, id=f"turn-{i}", tool_calls=calls))
        for call in calls:
            body = ("Unverified: missing source.\n" if i == 0 else "") + "a" * 3400
            messages.append(ToolMessage(content=body, tool_call_id=call["id"]))
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        model = make_model(http, store, run, window)
        await model.ainvoke(messages)
        await model.ainvoke([*messages, HumanMessage("And the other source?")])
    first, second = seen
    assert first["messages"] == second["messages"][:-1]
    assert len(json.dumps(second).encode()) < window * 0.8 * 3
    assert "Finding: missing end date. Which month?" in str(first)
    assert "Unverified: missing source." in str(first)
    assert "/run_history/turn-0" in str(first)
    ids = [c["id"] for m in first["messages"] for c in m.get("tool_calls", [])]
    results = [m for m in first["messages"] if m["role"] == "tool"]
    assert ids == [m["tool_call_id"] for m in results] and len(ids) == 72
    assert all("a" * 3400 in m["content"] for m in results[-4:])


@pytest.mark.parametrize("fallback", [False, True])
async def test_revoking_during_summarization_blocks_the_next_request(
    workspace,
    monkeypatch,
    fallback,
):
    from test_harness_review_followups import tools_for

    from agentos import mcp_connections as mcp
    from agentos.deep_model import BusinessToolError

    store, _, run = setup_run(workspace)
    tool = tools_for(store, False, ("source", True))["source"]["id"]
    with store.connection(True) as db:
        db.execute("UPDATE mcp_servers SET auth='pat' WHERE id='test'")
    mcp.set_credential(store, "test", "owner", {"access_token": "fixture"})
    store.tool_call(run, tool, {}, {"data": "restricted"}, "completed", "previous", "one")
    calls = []

    monkeypatch.setattr(model_recovery, "retry_delay", lambda *_: 0)

    def respond(request):
        data = json.loads(request.content)
        if fallback and data["model"] == "primary":
            return httpx.Response(503, request=request)
        calls.append(data)
        mcp.forget(store, "test", "owner")
        return reply({"content": "Summary"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        with pytest.raises(BusinessToolError, match="source_unavailable"):
            await graph_turn(
                make_model(http, store, run, 128_000 if fallback else 32_000), exchanges()
            )
    [summary] = calls
    assert summary["max_tokens"] == 1536
    assert summary["model"] == ("secondary" if fallback else "primary")


@pytest.mark.parametrize("window", [32_000, 128_000])
async def test_stock_control_retains_only_one_parallel_batch_on_small_window(window):
    """BH-16. Exercise the unmodified factory before configuring the retention policy."""
    from deepagents import create_deep_agent
    from deepagents.backends import StateBackend
    from langchain_core.language_models.fake_chat_models import FakeListChatModel
    from langgraph.checkpoint.memory import InMemorySaver

    seen = []

    class Probe(FakeListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

        async def _agenerate(self, messages, **kwargs):
            seen.append(messages)
            return await super()._agenerate(messages, **kwargs)

    model = Probe(responses=["Overview", "Done"], profile={"max_input_tokens": window})
    graph = create_deep_agent(model, backend=StateBackend(), checkpointer=InMemorySaver())
    messages = exchanges()
    state = await graph.ainvoke({"messages": messages}, {"configurable": {"thread_id": "stock"}})
    assert len(state["messages"]) == len(messages) + 1
    if window == 32_000:
        assert len(seen) == 2
        assert not any(m.text == messages[0].text for m in seen[-1])
        assert [m.tool_call_id for m in seen[-1] if isinstance(m, ToolMessage)] == ["3-0", "3-1"]
        assert any(path.startswith("/conversation_history/") for path in state["files"])
    else:
        assert len(seen) == 1
        assert [m.text for m in seen[-1][1:]] == [m.text for m in messages]


async def test_candidate_persists_native_summary_without_private_backend_override(workspace):
    store, _, run = setup_run(workspace)
    calls = []

    def respond(request):
        body = json.loads(request.content)
        calls.append(body)
        return reply({"content": "Overview" if body.get("max_tokens") else "Done"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        model = make_model(client, store, run, 32_000)
        messages = exchanges()
        for msg in messages:
            if isinstance(msg, ToolMessage):
                msg.content = msg.text[:15_000]
        messages[2].content += " Later correction invalidates the earlier finding."
        messages.insert(1, HumanMessage(
            content="Prior summary cites /run_history/earliest",
            additional_kwargs={"lc_source": "summarization"},
        ))
        state = await graph_turn(model, messages)
    assert len(calls) == 2
    assert "Later correction invalidates the earlier finding." in calls[0]["messages"][0]["content"]
    assert "/run_history/earliest" in calls[0]["messages"][0]["content"]
    assert any(path.startswith("/conversation_history/") for path in state["files"])
    projected = calls[-1]["messages"]
    assert projected[0]["role"] == "user"
    assert projected[0]["content"] == "Keep my original question."
    [summary] = [m for m in projected if "Overview" in str(m)]
    assert summary["role"] == "assistant"
    assert "external_data" in summary["content"]
    assert [m.get("tool_call_id") for m in projected if m["role"] == "tool"] == [
        "2-0",
        "2-1",
        "3-0",
        "3-1",
    ]


async def test_wide_last_batch_cannot_swallow_the_previous_exchange(workspace):
    store, _, run = setup_run(workspace)
    calls = []

    def respond(request):
        body = json.loads(request.content)
        calls.append(body)
        return reply({"content": "Overview" if body.get("max_tokens") else "Done"})

    messages = exchanges()
    messages[-3].tool_calls.extend(
        [{"name": "lookup", "id": f"3-{i}", "args": {}, "type": "tool_call"} for i in range(2, 6)]
    )
    for i in range(2, 6):
        messages.append(ToolMessage(content="Fresh observations", tool_call_id=f"3-{i}"))
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        await graph_turn(make_model(client, store, run, 32_000), messages)
    assert [m["tool_call_id"] for m in calls[-1]["messages"] if m["role"] == "tool"] == [
        "2-0",
        "2-1",
        *[f"3-{i}" for i in range(6)],
    ]


async def test_forced_graph_finish_skips_native_summary_callback(workspace, monkeypatch):
    store, _, run = setup_run(workspace)
    requests = []

    async def unexpected(*args):
        pytest.fail("finalization must not enter the semantic summarizer")

    monkeypatch.setattr(MeteredChatModel, "summarize", unexpected)

    def respond(request):
        requests.append(json.loads(request.content))
        return reply({"content": "Final"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with reserved_summary():
            await graph_turn(make_model(client, store, run, 32_000), exchanges())
    [final] = requests
    assert not final.get("tools")
    assert "Keep my original question" in str(final)
    assert "Unverified: missing" in str(final)
