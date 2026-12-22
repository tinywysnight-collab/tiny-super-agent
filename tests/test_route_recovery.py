import json

import httpx
import pytest

from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store

pytestmark = pytest.mark.usefixtures("demo_tools")


def _completion(message: dict[str, object], *, prompt_tokens: int = 4, completion_tokens: int = 1) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "cmpl-route-test",
            "model": "glm-5.4",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", **message},
                    "finish_reason": "tool_calls" if message.get("tool_calls") else "stop",
                }
            ],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
        },
    )


async def test_retry_failed_selection_uses_original_candidate_snapshot(pg_dsn):
    store = Store(Settings(pg_dsn, password="test"))
    store.initialize()
    user = {"ws": "workspace", "id": "owner"}
    reader = store.save_agent(
        user,
        {"name": "Reader", "instructions": "Read README", "tools": ["github_readme"], "model": ""},
    )
    initial = "Read the Flask README"
    task = store.enqueue(user, initial, "first")
    route_calls: list[tuple[str, list[dict[str, object]]]] = []
    fail_routing = True

    def transport(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        blob = json.dumps(body["messages"], ensure_ascii=False)
        if "Choose the best available agent" in blob:
            payload = json.loads(body["messages"][-1]["content"])
            route_calls.append((payload["request"], payload["agents"]))
            if fail_routing:
                return httpx.Response(503, headers={"Retry-After": "0"})
            assert body.get("tools"), "Expected function_calling structured output tools on route"
            fn_name = body["tools"][0]["function"]["name"]
            return _completion(
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "route-call-1",
                            "type": "function",
                            "function": {
                                "name": fn_name,
                                "arguments": json.dumps({"agent_id": reader["id"]}),
                            },
                        }
                    ],
                },
                prompt_tokens=4,
                completion_tokens=1,
            )
        sys_prompt = body["messages"][0]["content"]
        assert "Read README" in sys_prompt and "New instructions" not in sys_prompt
        offered = {t["function"]["name"] for t in body.get("tools", [])}
        assert "github_readme" in offered and "weather" not in offered
        return _completion({"content": "done"}, prompt_tokens=3, completion_tokens=2)

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        worker = Worker(store, ChatModel(http), None)
        assert await worker.once()
        failed = store.thread(user, task["thread_id"])
        assert failed["status"] == "failed" and not failed["routing"] and failed["routing_failed"]
        assert store.tasks(user)[0]["routing_failed"]
        store.save_agent(
            user, {**reader, "name": "New reader", "instructions": "New instructions"}, reader["id"]
        )
        fail_routing = False
        store.enqueue(user, "Retry", "second", thread=task["thread_id"])
        assert await worker.once()
    result = store.thread(user, task["thread_id"])
    assert route_calls[0] == route_calls[-1] and route_calls[-1][0] == initial
    assert result["agent_id"] == reader["id"] and result["version"] == 1
    assert result["agent_name"] == "New reader"
    assigned = next(
        e["data"] for e in result["execution_log"][-1]["events"] if e["kind"] == "assigned"
    )
    decision = next(
        e["data"]
        for e in result["execution_log"][-1]["events"]
        if e["data"].get("action") == "select"
    )
    assert (decision["selected_id"], decision["agent"], decision["version"]) == (
        reader["id"],
        "Reader",
        1,
    )
    assert (assigned["agent_id"], assigned["agent"], assigned["version"]) == (
        reader["id"],
        "New reader",
        1,
    )
    assert next(a for a in route_calls[-1][1] if a["id"] == reader["id"])["name"] == "Reader"
    assert (
        result["status"] == "completed" and not result["routing"] and not result["routing_failed"]
    )


@pytest.mark.parametrize("claimed_again", [True, False])
def test_late_tool_receipt_counted_but_excluded_from_continuation(pg_dsn, claimed_again):
    store = Store(Settings(pg_dsn, password="test"))
    store.initialize()
    user = {"ws": "workspace", "id": "owner"}
    task = store.enqueue(user, "Weather", "first", agent="general")
    stale = store.claim()
    store.tool_call(stale, "weather", {}, {"city": "on time"}, "completed")
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until=0 WHERE id=%s", (stale["id"],))
    if claimed_again:
        current = store.claim()
        assert [m["role"] for m in current["history"]] == ["user", "tool"]
        store.tool_call(current, "weather", {}, {"city": "fresh"}, "completed")
        store.finish(current, "completed", "fresh answer")
    assert not store.tool_call(stale, "weather", {}, {"city": "late"}, "completed")
    assert not store.renew(stale)
    store.finish(stale, "completed", "stale answer")
    if not claimed_again:
        current = store.claim()
        store.finish(current, "completed", "fresh answer")
    store.enqueue(user, "What city?", "second", thread=task["thread_id"])
    history = store.claim()["history"]
    assert all("late" not in row["text"] for row in history)
    assert any("on time" in row["text"] for row in history)
    assert all(row["text"] != "stale answer" for row in history)
    detail = store.thread(user, task["thread_id"])
    assert detail["calls"][-1]["status"] == "superseded"
    assert detail["usage"]["tool_calls"] == len(detail["calls"])


async def test_worker_stops_when_reclaimed_during_tool_io(pg_dsn):
    store = Store(Settings(pg_dsn, password="test"))
    store.initialize()
    user = {"ws": "workspace", "id": "owner"}
    task = store.enqueue(user, "Weather", "first", agent="general")
    seen: list[int] = []

    def transport(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(len(body["messages"]))
        assert len(seen) == 1, "stale Worker sent another request"
        return _completion(
            {
                "content": "",
                "tool_calls": [
                    {
                        "id": "wx-call-1",
                        "type": "function",
                        "function": {
                            "name": "weather",
                            "arguments": json.dumps({"city": "Shanghai"}),
                        },
                    }
                ],
            }
        )

    async def weather(name, args):
        with store.connection(True) as db:
            db.execute("UPDATE runs SET lease_until=0 WHERE state='running'")
        replacement = store.claim()
        store.finish(replacement, "completed", "replacement response")
        return {"city": "late response"}

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        assert await Worker(store, ChatModel(http), weather).once()
    detail = store.thread(user, task["thread_id"])
    assert detail["messages"][-1]["text"] == "replacement response"
    assert len(seen) == detail["usage"]["model_calls"] == detail["usage"]["tool_calls"] == 1
    assert detail["calls"][0]["status"] == "superseded"


async def test_router_decide_removed_and_stage_plan_opens_quota_cooldown(pg_dsn):
    import agentos.runtime as rt_mod

    assert not hasattr(ChatModel, "decide")
    assert not hasattr(rt_mod, "ModelReply")

    store = Store(Settings(pg_dsn, password="test"))
    store.initialize()
    user = {"ws": "workspace", "id": "owner"}
    peer = store.save_agent(
        user,
        {"name": "Peer", "instructions": "Review.", "tools": [], "model": ""},
    )
    hits: list[str] = []

    def quota_transport(request: httpx.Request) -> httpx.Response:
        hits.append(str(request.url))
        return httpx.Response(
            429,
            json={"error": {"message": "Insufficient quota: account credit balance exhausted"}},
        )

    t1 = store.enqueue(
        user,
        "@General Agent @Peer Parallel check",
        "sp-quota-1",
        agent_ids=["general", peer["id"]],
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(quota_transport)) as http:
        # stage_plan hits quota 429 -> opens model_cooldowns and falls back to a single parallel stage!
        assert await Worker(store, ChatModel(http), None).once()
        assert len(hits) == 1
        with store.connection() as db:
            cd_cnt = db.execute("SELECT COUNT(*) AS c FROM model_cooldowns").fetchone()["c"]
            assert cd_cnt == 1
            wis = db.execute(
                "SELECT stage_index, status FROM task_work_items WHERE task = %s ORDER BY ordinal",
                (t1["id"],),
            ).fetchall()
            assert [(w["stage_index"], w["status"]) for w in wis] == [(0, "queued"), (0, "queued")]
            sp_spans = db.execute(
                "SELECT stage, status, error_code FROM trace_spans WHERE task = %s AND operation = 'chat'",
                (t1["id"],),
            ).fetchall()
            assert len(sp_spans) == 1
            assert sp_spans[0]["stage"] == "router" and sp_spans[0]["status"] == "error"
            assert sp_spans[0]["error_code"] == "model_quota_credit"
        # Next derived agent run sees open model_cooldowns immediately with 0 extra HTTP hits!
        assert await Worker(store, ChatModel(http), None).once()
        assert len(hits) == 1
