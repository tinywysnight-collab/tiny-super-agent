"""ER-01, ER-03 and ER-04. Real MCP SDK with a local in-memory HTTP transport."""

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import timedelta

import httpx
import pytest
from test_deep_worker import instruction, reply
from test_harness_review_followups import tools_for
from test_workspace_delegation_graph import OWNER, define

from agentos import mcp_connections as mcp
from agentos.runtime import ChatModel, Worker
from agentos.store import Problem, Settings, Store


@pytest.fixture
def store(tmp_path):
    work = Store(Settings(tmp_path / "test.sqlite", password="test", native_harness=True))
    work.initialize()
    return work


@pytest.fixture
def rpc(monkeypatch):
    # A 202 response ends the HTTP request but provides no JSON-RPC reply.
    requests = []
    original = mcp.streamable_http_client

    async def respond(request):
        data = json.loads(request.content)
        method = data["method"]
        requests.append(method)
        if method == "initialize":
            result = {
                "protocolVersion": data["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "fixture", "version": "1"},
            }
        elif method == "tools/list":
            result = {"tools": [{"name": "lookup", "inputSchema": {"type": "object"}}]}
        elif method == "tools/call" and data["params"]["arguments"]["record"] != "A":
            result = {"content": [{"type": "text", "text": "available"}]}
        else:
            return httpx.Response(202)
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": data["id"], "result": result})

    @asynccontextmanager
    async def transport(url, *, http_client):
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http,
            original(url, http_client=http) as streams,
        ):
            yield streams

    monkeypatch.setattr(mcp, "streamable_http_client", transport)
    monkeypatch.setattr(mcp, "RPC_TIMEOUT", timedelta(seconds=0.1), raising=False)
    return requests


async def test_unanswered_read_isolated_and_new_session_available(store, rpc):
    entry = tools_for(store, False, ("lookup", True))["lookup"]
    tool = entry["id"]
    agent = define(store, "Reader", tools=[tool])
    task = store.enqueue(OWNER, "Read records", "test", agent=agent["id"])
    batch = [instruction(tool, {"record": key}, key)["tool_calls"][0] for key in ("A", "B")]
    script = iter([{"tool_calls": batch}, instruction(tool, {"record": "C"}, "C"),
                   {"content": "B and C are available. A timed out."}])
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: reply(next(script)))) as http:
        async with asyncio.timeout(3):
            assert await Worker(store, ChatModel(http), None).once()
    detail = store.thread(OWNER, task["thread_id"])
    assert detail["status"] == "completed"
    assert [item["args"]["record"] for item in detail["calls"]] == ["A", "B", "C"]
    assert detail["calls"][0]["result"]["error"] == "mcp_request_timeout"
    assert any(
        event["kind"] == "tool_result" and event["data"].get("error") == "mcp_request_timeout"
        for event in detail["execution_log"][0]["events"]
    )
    assert [item["status"] for item in detail["calls"]] == ["failed", "completed", "completed"]
    assert rpc.count("initialize") == 2


async def test_unanswered_mutation_keeps_dispatch_fence(store, rpc):
    entry = tools_for(store, False, ("create_record", False))["create_record"]
    agent = define(store, "Creator", tools=[entry["id"]])
    store.enqueue(OWNER, "Create record", "test", agent=agent["id"])
    run = store.claim() | {"dispatch_step": "turn-1/0"}
    async with asyncio.timeout(3), mcp.run_sessions():
        for _ in range(2):
            with pytest.raises(Problem, match="tool_outcome_unknown"):
                await mcp.invoke(store, run, entry, {"record": "A"})
    assert rpc.count("tools/call") == 1


async def failed_merge(store, monkeypatch, *, revoke=False):
    entry = tools_for(store, False, ("lookup", True))["lookup"]
    agent = define(store, "Research", tools=[entry["id"]])
    task = store.enqueue(OWNER, "Compare inventories", "dispatch", agent=agent["id"])

    async def read(*args):
        return {"catalog": "payload-never-inline" + "a" * 320000}

    monkeypatch.setattr(mcp, "invoke", read)
    script = iter([
        instruction(entry["id"], {}, "catalog"),
        instruction("delegate_contexts", {"briefs": ["Inventory A", "Inventory B"]}, "split"),
    ])

    def provider(request):
        turn = next(script, None)
        if turn is not None:
            return reply(turn)
        if revoke:
            with store.connection(True) as db:
                db.execute("UPDATE mcp_tools SET active=0")
        return httpx.Response(429, json={"error": {"message": "usage limit"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        worker = Worker(store, ChatModel(http), None)
        assert await worker.once()
        a = store.claim()
        b = store.claim()
        store.tool_call(a, entry["id"], {}, {"count": 12}, "completed", "model", "count")
        store.finish(a, "completed", "Inventory A has 12 items.")
        store.finish(b, "failed", "model_context_exhausted")
        assert await worker.once()
    detail = store.thread(OWNER, task["thread_id"])
    assert detail["status"] == "failed"
    return detail, detail["execution_log"][-1]["run"]


@pytest.mark.parametrize("revoke", [False, True])
async def test_failed_parent_does_not_dump_tool_contents(store, monkeypatch, revoke):
    detail, _ = await failed_merge(store, monkeypatch, revoke=revoke)
    text = detail["messages"][-2]["text"]
    assert "payload-never-inline" not in text and len(text) <= 4096
    if revoke:
        assert "12 items" not in text
    else:
        assert "12 items" in text and "model_context_exhausted" in text
        assert f"#{detail['calls'][0]['seq']}" in text
        assert detail["messages"][-1]["text"] == "model_quota_usage"


async def retry(store, task, failed, *, member="owner"):
    from agentos.api import create_app

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(store)), base_url="http://test",
        headers={"X-Workspace-Request": "1"},
    ) as client:
        session = await client.post("/api/login", json={"username": member, "password": "test"})
        assert session.status_code == 200
        return await client.post(f"/api/tasks/{task}/retry-synthesis", json={"run_id": failed})


def end_cooldown(store):
    with store.connection(True) as db:
        db.execute("UPDATE model_cooldowns SET until=0")


async def test_retry_only_synthesis_reuses_results_without_tools(store, monkeypatch):
    task, failed = await failed_merge(store, monkeypatch)
    store.add_member("other", "test")
    store.invite(OWNER, task["thread_id"], "other")
    assert (await retry(store, task["id"], failed, member="other")).status_code == 403
    end_cooldown(store)
    queued = await retry(store, task["id"], failed)
    assert queued.status_code == 200
    assert (await retry(store, task["id"], failed)).status_code == 409
    payloads = []

    def provider(request):
        payloads.append(json.loads(request.content))
        return reply({"content": "12 items in inventory A. B remains unavailable."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        worker = Worker(Store(store.cfg), ChatModel(http), None)
        assert await worker.once()
        assert not await worker.once()
    assert len(payloads) == 1 and not payloads[0].get("tools")
    assert "Inventory A has 12 items" in str(payloads)
    assert "model_context_exhausted" in str(payloads)
    assert "external_data" in str(payloads)
    assert payloads[0]["messages"][-1]["content"] == "Compare inventories"
    assert len(str(payloads)) < 35000
    result = store.thread(OWNER, task["thread_id"])
    assert result["status"] == "completed" and "12 items" in result["messages"][-1]["text"]
    assert len(task["calls"]) == len(result["calls"]) and len(result["children"]) == 2
    last = result["execution_log"][-1]
    assert last["run"] == queued.json()["run_id"] and last["run"] != failed
    assert sum(e["kind"] == "model_response" for e in last["events"]) == 1


async def test_quota_before_evidence_cannot_trigger_empty_recovery(store):
    task = store.enqueue(OWNER, "First question", "empty", agent="general")
    run = store.claim()
    store.finish(run, "failed", "model_quota_usage")
    assert (await retry(store, task["id"], run["id"])).status_code == 409
    assert store.claim() is None


async def test_unrelated_receipt_does_not_confirm_a_write(store, monkeypatch):
    from agentos.execution_log import record

    task, failed = await failed_merge(store, monkeypatch)
    with store.connection(True) as db:
        receipt = db.execute(
            "SELECT run,model_turn,call_id FROM tool_calls WHERE call_id='catalog'"
        ).fetchone()
        record(db, receipt["run"], "tool_request", {
            "effect": True, "name": "other_action", "id": receipt["call_id"],
            "model_turn": receipt["model_turn"],
        })
    result = await retry(store, task["id"], failed)
    assert result.status_code == 409
    assert store.claim() is None


@pytest.mark.parametrize("hazard", ["unconfirmed", "revoked", "reclaimed"])
async def test_unsafe_summary_retry_makes_no_call(store, monkeypatch, hazard):
    task, failed = await failed_merge(store, monkeypatch)
    end_cooldown(store)
    queued = await retry(store, task["id"], failed)
    assert queued.status_code == 200
    if hazard == "reclaimed":
        run = store.claim()
        store.trace(run, "review_synthesis", {"reason": "retry"})
        with store.connection(True) as db:
            db.execute("UPDATE runs SET lease_until=0 WHERE id=?", (run["id"],))
    elif hazard == "revoked":
        with store.connection(True) as db:
            db.execute("UPDATE mcp_tools SET active=0")
    else:
        with store.connection(True) as db:
            db.execute("INSERT INTO pending_tool_writes VALUES ('w',?,'t','args','k')", (task["id"],))
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: pytest.fail("model call"))) as http:
        assert await Worker(Store(store.cfg), ChatModel(http), None).once()
    assert store.thread(OWNER, task["thread_id"])["status"] == "failed"


@pytest.mark.parametrize("reject_effort", [True, False])
async def test_reserved_summary_retry_no_delegation_or_compatibility_replay(store, reject_effort):
    agent = store.save_agent(OWNER, {
        "name": "Reader", "instructions": "Read", "model": "reader", "tools": [],
        "reasoning_enabled": True, "reasoning_effort": "max",
    })
    task = store.enqueue(OWNER, "Compare counts", "single", agent=agent["id"])
    run = store.claim()
    store.tool_call(run, "lookup", {}, {"count": 13}, "completed", "turn", "result")
    store.trace(run, "review_synthesis", {"reason": "collection_deadline"})
    store.trace(run, "review_summary_failed", {"error": "model_timeout"})
    store.finish(run, "failed", "model_timeout")
    queued = await retry(store, task["id"], run["id"])
    assert queued.status_code == 200
    attempts = []

    def provider(request):
        attempts.append(json.loads(request.content))
        if reject_effort:
            return httpx.Response(400, text="unsupported reasoning_effort")
        return reply(instruction("delegate_contexts", {"briefs": ["A", "B"]}, "split"))

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        assert await Worker(store, ChatModel(http), None).once()
    detail = store.thread(OWNER, task["thread_id"])
    assert len(attempts) == 1 and "13" in str(attempts[0]["messages"])
    assert attempts[0]["reasoning_effort"] == "max"
    assert detail["status"] == "failed" and not detail["children"]
