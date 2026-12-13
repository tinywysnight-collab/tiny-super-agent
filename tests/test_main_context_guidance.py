"""Native decision guidance stays in the outgoing tail, including on failover."""

import json
import re

import httpx
import pytest
import test_model_connections
from langchain.agents.middleware import ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from test_deep_worker import instruction
from test_delegation_budget import split
from test_harness_model_policy import reply
from test_native_history import OWNER, make_model, setup_run

from agentos import batch_budget, model_recovery
from agentos.deep_model import reserved_summary
from agentos.evidence_harness import EvidenceHarness
from agentos.model_history import platform_status
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store

pytestmark = pytest.mark.raw_requests
workspace = test_model_connections.workspace


@pytest.fixture
def store(tmp_path):
    db = Store(Settings(tmp_path / "guidance.sqlite", password="test", native_harness=True))
    db.initialize()
    return db


@pytest.mark.parametrize("force_synthesis", [False, True])
async def test_main_guidance_is_ephemeral_and_preserves_system(store, force_synthesis):
    agent = store.save_agent(
        OWNER,
        {"name": "Helper", "model": "test", "instructions": "Compare", "tools": [],
         "harness_limits": {"input_limit": 5_000_000}},
    )
    thread = store.enqueue(OWNER, "Compare cities", "first", agent=agent["id"])["thread_id"]
    calls = []

    def respond(request):
        calls.append(json.loads(request.content))
        if len(calls) == 1:
            tokens = 5_000_000 if force_synthesis else 4_000_000
            return reply(instruction("ls", {"path": "/"}, "list"), tokens, 2)
        return reply({"content": "Done."}, 500, 2)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(store, ChatModel(http), None).once()
    detail = store.thread(OWNER, thread)
    assert detail["status"] == "completed"
    first, last = calls
    assert first["messages"][0] == last["messages"][0]
    for call in calls:
        *prefix, tail = call["messages"]
        assert tail["role"] == "user"
        for marker in ("[Available:", "[Stage:", "[Context:", "[Budget: turn"):
            assert tail["content"].count(marker) == 1
            assert marker not in str(prefix) and marker not in str(detail)
    assert "Compare cities" in first["messages"][-1]["content"]
    assert "64 steps incl. current | input 5,000,000" in first["messages"][-1]["content"]
    assert "[Stage: collection]" in first["messages"][-1]["content"]
    closing = last["messages"][-1]["content"]
    assert ("[Stage: final summary]" if force_synthesis else "[Stage: collection]") in closing
    if force_synthesis:
        assert not last.get("tools")
        assert "Tool execution is closed" in closing
        assert "Unverified / Low Confidence" in closing and "Do NOT present unverified" in closing
        assert "1 step incl. current | input 0" in closing
        assert "Remaining collection budget" not in closing
    else:
        assert last["tools"] and last["messages"][-2]["tool_call_id"] == "list"
        assert "63 steps incl. current | input 1,000,000" in closing
        assert "Remaining collection budget" in closing


def test_unreported_usage_counts_for_both_guidance_and_collection_stop(store):
    store.enqueue(OWNER, "Compare cities", "original", agent="general")
    run = store.claim()
    run["harness_limits"] = {"input_limit": 20_000}
    store.trace(run, "model_request", {
        "stage": "agent", "request_id": "reserved", "estimated_input": 20_000, "model": "test",
    })
    store.model_call(run, "reserved", "test", None, 1, decision={"stage": "agent", "action": "tool"})
    harness = EvidenceHarness(store, run, set())
    assert harness.restore()
    assert "input 0 |" in harness.budget_status()[0]
    summary = harness.reserve_summary()
    assert summary["reason"] == "review_input_budget" and summary["input_tokens"] == 20_000


def test_delegated_main_accounts_for_pending_reservations_on_restore(store):
    _, run, _ = split(store, True)
    assert batch_budget.request(
        store, run,
        {"stage": "agent", "request_id": "pending", "estimated_input": 5000, "model": "test"},
    )
    harness = EvidenceHarness(store, run, set())
    assert harness.restore()
    status, warning = harness.budget_status()
    assert "input 5,000/100,000 (5%)" in status
    assert "input 95,000 | shared 15,000" in status
    assert "Remaining collection budget" in warning
    replacement = EvidenceHarness(store, run, set())
    assert replacement.restore()
    assert not replacement.budget_status()[1]


async def test_tools_stay_open_as_projection_recovers_context(workspace):
    store, thread, run = setup_run(workspace)
    calls = []

    def respond(request):
        calls.append(json.loads(request.content))
        return reply({"content": "Done."}, 500, 2)

    def batch(call_id, size):
        return [
            AIMessage(
                id=call_id, content="", additional_kwargs={"reasoning_content": "r" * 300},
                tool_calls=[{"name": "lookup", "id": call_id, "args": {}}],
            ),
            ToolMessage(content="x" * size, tool_call_id=call_id),
        ]

    messages = [HumanMessage("Compare cities"), *batch("early", 73_000)]
    status = platform_status("[Budget: turn 1]")
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        base = make_model(http, store, run, 32_000)
        model = base.bind_tools([{"name": "lookup", "parameters": {"type": "object"}}])
        await model.ainvoke([*messages, status])
        await model.ainvoke([*messages, *batch("a", 5), *batch("b", 5), status])
        with reserved_summary():
            await base.ainvoke([*messages, status])
    before, after, closing = calls
    assert before["tools"] == after["tools"] and after["tools"]
    assert "Narrow the next step" in before["messages"][-1]["content"]
    assert closing["messages"][-1]["content"].endswith("32,000 tokens free]")
    assert after["messages"][-1]["content"].endswith("32,000 tokens free]")
    assert after["messages"][-3]["reasoning_content"] == "r" * 300
    events = store.thread(OWNER, thread)["execution_log"][0]["events"]
    before_event, after_event, _ = [e["data"] for e in events if e["kind"] == "model_request"]
    assert after_event["compacted_turns"] > 0
    assert after_event["estimated_input"] < before_event["estimated_input"]


async def test_main_context_recomputed_for_fallback_window(workspace, monkeypatch):
    store, thread, run = setup_run(workspace)
    monkeypatch.setattr(model_recovery, "retry_delay", lambda *_: 0)
    run["harness_limits"] = {"input_limit": 5_000_000}
    store.model_call(run, "previous", "primary", 3_970_000, 5)
    harness = EvidenceHarness(store, run, set())
    assert harness.restore()
    calls = []

    def respond(request):
        calls.append(json.loads(request.content))
        if calls[-1]["model"] == "primary":
            harness.collection_deadline -= 30
            return httpx.Response(503, request=request)
        return reply({"content": "Done."}, 20_000, 2)

    question = HumanMessage("Do not replace [Budget: turn 123] " + "x" * 60_000)
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        model = make_model(http, store, run, 128_000)

        async def invoke(request):
            return ModelResponse(result=[await request.model.ainvoke(request.messages)])

        await harness.awrap_model_call(
            ModelRequest(model=model, messages=[question], state={"messages": [question]}),
            invoke,
        )
    assert [calls[0]["model"], calls[-1]["model"]] == ["primary", "secondary"]
    assert "[Context:" not in question.content
    events = store.thread(OWNER, thread)["execution_log"][0]["events"]
    requests = [e["data"] for e in events if e["kind"] == "model_request"]
    remaining = 1_030_000
    previous_time = 1801
    for call, event in zip(calls, requests, strict=True):
        tail = call["messages"][-1]["content"]
        assert tail.startswith(question.content)
        assert f"63 steps incl. current | input {remaining:,} | " in tail
        seconds = int(re.search(r"\| (\d+)s\]", tail)[1])
        assert seconds < previous_time
        previous_time = seconds
        assert tail.count("Remaining collection budget") == int(remaining <= 1_000_000)
        if remaining <= 1_000_000:
            assert f'"input_tokens": {remaining}' in tail
        remaining -= event["estimated_input"]
        match = re.search(r"\[Context: ~([\d,]+)/([\d,]+) tokens free", tail)
        assert match and tail.count("[Context:") == 1
        free, window = (int(n.replace(",", "")) for n in match.groups())
        assert window == event["context_window"]
        assert 0 <= window - free - event["estimated_input"] <= 96
        assert ("Avoid repeated work" in tail) == (window == 32_000)
    assert sum(e["kind"] == "budget_warning" for e in events) == 1
