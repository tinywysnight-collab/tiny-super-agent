import httpx
import pytest

from agentos.runtime import ModelReply, Worker
from agentos.store import Settings, Store

pytestmark = pytest.mark.usefixtures("demo_tools")


async def test_retry_failed_selection_uses_original_candidate_snapshot(tmp_path):
    store = Store(Settings(tmp_path / "db", password="test"))
    store.initialize()
    user = {"ws": "workspace", "id": "owner"}
    reader = store.save_agent(
        user,
        {"name": "Reader", "instructions": "Read README", "tools": ["github_readme"], "model": ""},
    )
    initial = "Read the Flask README"
    task = store.enqueue(user, initial, "first")
    route_calls = []

    class Model:
        async def route(self, model, text, agents):
            route_calls.append((text, agents))
            if len(route_calls) == 1:
                r = httpx.Response(503, request=httpx.Request("POST", "https://example.test"))
                r.raise_for_status()
            return ModelReply({"agent_id": reader["id"]}, model, 4, 1)

        async def decide(self, model, instructions, history, tools):
            assert tools == ["github_readme"] and instructions == "Read README"
            return ModelReply({"action": "finish", "text": "done"}, model, 3, 2)

    worker = Worker(store, Model(), None)
    assert await worker.once()
    failed = store.thread(user, task["thread_id"])
    assert failed["status"] == "failed" and not failed["routing"] and failed["routing_failed"]
    assert store.tasks(user)[0]["routing_failed"]
    store.save_agent(
        user, {**reader, "name": "New reader", "instructions": "New instructions"}, reader["id"]
    )
    store.enqueue(user, "Retry", "second", thread=task["thread_id"])
    assert await worker.once()
    result = store.thread(user, task["thread_id"])
    assert route_calls[0] == route_calls[1] and route_calls[1][0] == initial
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
    assert next(a for a in route_calls[1][1] if a["id"] == reader["id"])["name"] == "Reader"
    assert (
        result["status"] == "completed" and not result["routing"] and not result["routing_failed"]
    )


@pytest.mark.parametrize("claimed_again", [True, False])
def test_late_tool_receipt_counted_but_excluded_from_continuation(tmp_path, claimed_again):
    store = Store(Settings(tmp_path / "db", password="test"))
    store.initialize()
    user = {"ws": "workspace", "id": "owner"}
    task = store.enqueue(user, "Weather", "first", agent="general")
    stale = store.claim()
    store.tool_call(stale, "weather", {}, {"city": "on time"}, "completed")
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until=0 WHERE id=?", (stale["id"],))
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


async def test_worker_stops_when_reclaimed_during_tool_io(tmp_path):
    store = Store(Settings(tmp_path / "db", password="test"))
    store.initialize()
    user = {"ws": "workspace", "id": "owner"}
    task = store.enqueue(user, "Weather", "first", agent="general")
    seen = []

    class Model:
        async def decide(self, model, instructions, history, tools):
            seen.append(len(history))
            assert len(seen) == 1, "stale Worker sent another request"
            return ModelReply(
                {"action": "tool", "name": "weather", "arguments": {"city": "Shanghai"}},
                model,
                4,
                1,
            )

    async def weather(name, args):
        with store.connection(True) as db:
            db.execute("UPDATE runs SET lease_until=0 WHERE state='running'")
        replacement = store.claim()
        store.finish(replacement, "completed", "replacement response")
        return {"city": "late response"}

    assert await Worker(store, Model(), weather).once()
    detail = store.thread(user, task["thread_id"])
    assert detail["messages"][-1]["text"] == "replacement response"
    assert len(seen) == detail["usage"]["model_calls"] == detail["usage"]["tool_calls"] == 1
    assert detail["calls"][0]["status"] == "superseded"
