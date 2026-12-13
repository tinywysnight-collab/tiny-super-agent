import time

import httpx
import pytest
from langchain.agents.middleware import ModelRequest, ModelRetryMiddleware
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from test_harness_model_policy import OWNER, reply, workspace  # noqa: F401
from test_model_connections import connection

from agentos import model_recovery
from agentos.runtime import ChatModel, Worker
from agentos.store import Store


async def test_stock_retry_control_for_hard_http_quota():
    """Revisit the adapter policy if the pinned retry middleware gains HTTP quota support."""
    attempts = 0
    request = ModelRequest(model=FakeListChatModel(responses=["unused"]), messages=[])
    retry = ModelRetryMiddleware(max_retries=1, initial_delay=0, jitter=False, on_failure="error")

    async def exhausted(_):
        nonlocal attempts
        attempts += 1
        httpx.Response(
            429,
            request=httpx.Request("POST", "https://fixture.invalid"),
            json={"error": {"code": "insufficient_quota"}},
        ).raise_for_status()

    with pytest.raises(httpx.HTTPStatusError) as failure:
        await retry.awrap_model_call(request, exhausted)
    assert attempts == 2
    assert model_recovery.classify(failure.value, False) == ("quota", "model_quota_credit", False)


@pytest.mark.parametrize(
    "error", ["usage_limit_reached", "spend_limit_exceeded", "insufficient_quota"]
)
async def test_depleted_binding_survives_worker_change(workspace, error):  # noqa: F811
    store, api, _ = workspace
    agents = []
    for name in ("first", "second"):
        conn = connection(api, name)
        agents.append(
            api.post(
                "/api/agents",
                json={
                    "name": name,
                    "instructions": "Help",
                    "tools": [],
                    "model_connection": conn["id"],
                },
            )
            .raise_for_status()
            .json()["id"]
        )
    calls = []

    def provider(req):
        calls.append(req.url.host)
        if len(calls) == 1:
            return httpx.Response(
                429, json={"error": {"code": error}}, headers={"Retry-After": "7200"}
            )
        return reply({"content": "Hello"}, 6, 1)

    async def once(i, label):
        tid = store.enqueue(OWNER, "Hello", label, agent=agents[i])["thread_id"]
        async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
            assert await Worker(Store(store.cfg), ChatModel(http), None).once()
        return store.thread(OWNER, tid)

    a = await once(0, "initial")
    b = await once(0, "depleted")
    assert a["status"] == b["status"] == "failed"
    assert a["messages"][-1]["text"] == b["messages"][-1]["text"]
    assert b["usage"]["model_requests"] == 0
    assert any(e["kind"] == "model_cooldown" for e in b["execution_log"][-1]["events"])
    assert (await once(1, "other"))["status"] == "completed"
    with store.connection(True) as db:
        expiry = db.execute("SELECT until FROM model_cooldowns").fetchone()[0]
        assert 7100 < expiry - time.time() <= 7200
        db.execute("UPDATE model_cooldowns SET until=0")
    assert (await once(0, "retry"))["status"] == "completed"
    assert calls == ["first.example", "second.example", "first.example"]


def test_cooldown_scope_and_reset(workspace):  # noqa: F811
    store, _, _ = workspace
    run = {"model": "x", "ws": "workspace"}
    response = httpx.Response(429, json={"error": {"message": "weekly quota exceeded"}})
    exc = httpx.HTTPStatusError(
        "quota", request=httpx.Request("POST", "https://fake"), response=response
    )
    scope = model_recovery.binding_scope(run, "https://fake", "fixture-key")
    assert scope != model_recovery.binding_scope(run, "https://fake", "another")
    assert scope != model_recovery.binding_scope(run | {"ws": "two"}, "https://fake", "fixture-key")
    assert model_recovery.open_cooldown(store, scope, exc) == "model_quota_usage"
    with store.connection() as db:
        assert "fixture-key" not in " ".join(db.iterdump())
        assert (
            295
            <= db.execute("SELECT until FROM model_cooldowns").fetchone()[0] - time.time()
            <= 300
        )
    response = httpx.Response(429, json={"error": {"message": "per minute quota exceeded"}})
    exc = httpx.HTTPStatusError(
        "limit", request=httpx.Request("POST", "https://fake"), response=response
    )
    assert model_recovery.open_cooldown(store, scope, exc) is None
