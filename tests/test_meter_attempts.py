from pathlib import Path

import httpx
import pytest
from demo_tools import Adapter

from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store

pytestmark = pytest.mark.usefixtures("demo_tools")


async def test_request_receipt_pricing_counts_across_scopes(tmp_path: Path):
    store = Store(Settings(tmp_path / "meter.db", password="test", default_model="requested-alias"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}

    def enqueue(label):
        return store.enqueue(owner, label, label, agent="general")

    failed = enqueue("failed")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(503))
    ) as http:
        assert await Worker(store, ChatModel(http), Adapter(http).call).once()

    failed_usage = store.thread(owner, failed["thread_id"])["usage"]
    assert failed_usage["model_requests"] == 1
    assert failed_usage["requests_complete"]
    assert failed_usage["model_calls"] == failed_usage["priced_calls"] == 0
    assert failed_usage["estimated_usd"] is None
    assert failed_usage["total"] is None and not failed_usage["partial"]
    assert failed_usage["models"][0]["requests"] == 1

    current = enqueue("successful")
    run = store.claim()
    store.trace(run, "model_request", {"model": "requested-alias", "stage": "router"})
    store.model_call(run, "a", "glm-5.4", 100, 20)
    store.model_call(run, "a", "glm-5.4", 100, 20)
    store.trace(run, "model_request", {"model": "unknown-rate", "stage": "agent"})
    store.model_call(run, "b", "unknown-rate", 100, 20)
    store.finish(run, "completed", "ok")
    usage = store.thread(owner, current["thread_id"])["usage"]
    assert (usage["model_requests"], usage["model_calls"], usage["priced_calls"]) == (2, 2, 0)
    assert not usage["partial"]
    by_model = {m["model"]: (m["requests"], m["calls"], m["priced_calls"]) for m in usage["models"]}
    assert by_model == {
        "requested-alias": (1, 0, 0),
        "glm-5.4": (0, 1, 0),
        "unknown-rate": (1, 1, 0),
    }

    old = enqueue("legacy")
    legacy_run = store.claim()
    store.model_call(legacy_run, "old-receipt", "glm-5.4", 100, 20)
    with store.connection(write=True) as db:
        db.execute("DELETE FROM run_events WHERE run=?", (legacy_run["id"],))
    legacy = store.thread(owner, old["thread_id"])["usage"]
    assert not legacy["requests_complete"]
    assert (legacy["model_requests"], legacy["model_calls"], legacy["priced_calls"]) == (0, 1, 0)
    all_usage = store.workspace_usage(owner)
    assert not all_usage.requests_complete
    assert (all_usage.model_requests, all_usage.model_calls, all_usage.priced_calls) == (3, 3, 0)
    assert all_usage.partial  # A legacy receipt cannot cover another run's missing response.
    assert {t["id"]: t["usage"] for t in store.tasks(owner)}[current["id"]] == usage


async def test_same_thread_retry_counts_only_received_tokens_as_partial(tmp_path):
    store = Store(Settings(tmp_path / "retry.db", password="test", default_model="alias"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    thread = store.enqueue(owner, "Hello", "initial", agent="general")["thread_id"]

    def timeout(request):
        raise httpx.ReadTimeout("timed out", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(timeout)) as http:
        assert await Worker(store, ChatModel(http), Adapter(http).call).once()

    reply = {
        "id": "second",
        "model": "glm-5.4",
        "choices": [{"message": {"content": "Hello."}}],
        "usage": {"prompt_tokens": 11, "completion_tokens": 2},
    }
    store.enqueue(owner, "Continue", "retry", thread=thread)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=reply))
    ) as http:
        assert await Worker(store, ChatModel(http), Adapter(http).call).once()

    for usage in (
        store.thread(owner, thread)["usage"],
        store.tasks(owner)[0]["usage"],
        store.workspace_usage(owner).model_dump(),
    ):
        assert (usage["model_requests"], usage["model_calls"], usage["total"]) == (2, 1, 13)
        assert usage["partial"]
