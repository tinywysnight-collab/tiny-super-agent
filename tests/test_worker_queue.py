import asyncio
from unittest.mock import AsyncMock

import psycopg
import pytest

from agentos.runtime import Worker
from agentos.store import Settings, Store


@pytest.fixture
def queue(pg_dsn):
    store = Store(Settings(pg_dsn, password="test"))
    store.initialize()
    return store, {"id": "owner", "ws": "workspace"}


def expire(store, run):
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until=0 WHERE id=%s", (run["id"],))


def test_three_expired_leases_fail_once_and_release_the_queue(queue):
    store, user = queue
    thread = store.enqueue(user, "Original request", "start", agent="general")["thread_id"]
    first = store.claim()
    store.enqueue(user, "Continue here", "follow-up", thread=thread)
    leases = [first]
    for _ in range(2):
        expire(store, leases[-1])
        replacement = store.claim()
        assert replacement["id"] == first["id"]
        leases.append(replacement)
    expire(store, leases[-1])

    following = store.claim()
    assert following["input"] == "Continue here"
    for stale in leases:
        store.finish(stale, "completed", "Stale answer")
    expire(store, following)
    following = store.claim()
    store.finish(following, "completed", "Delivered")
    assert store.claim() is None
    detail = store.thread(user, thread)
    assert [m["text"] for m in detail["messages"] if m["role"] == "assistant"] == [
        "run_attempts_exhausted",
        "Delivered",
    ]
    failed, finished = detail["execution_log"]
    assert failed["state"] == "failed" and failed["error"] == "run_attempts_exhausted"
    assert [e["kind"] for e in failed["events"]].count("started") == 3
    assert [e["kind"] for e in failed["events"]].count("failed") == 1
    assert finished["state"] == "completed"


def test_expired_legacy_run_without_start_records_can_be_reclaimed(queue):
    store, user = queue
    store.enqueue(user, "Read a report", "old", agent="general")
    old = store.claim()
    with store.connection(True) as db:
        db.execute("DELETE FROM run_events WHERE run=%s AND kind='started'", (old["id"],))
        db.execute("UPDATE runs SET attempts=0 WHERE id=%s", (old["id"],))
    expire(store, old)
    recovered = store.claim()
    assert recovered["id"] == old["id"] and recovered["lease"] != old["lease"]


async def test_claim_busy_then_process_same_task_after_unlock(queue, monkeypatch):
    store, user = queue
    task = store.enqueue(user, "Work", "id", agent="general")
    thread = task["thread_id"]
    worker = Worker(store, None, None)

    async def complete(run):
        store.finish(run, "completed", "Done")

    monkeypatch.setattr(worker, "execute", complete)
    # Holding FOR UPDATE on the parent task row causes FOR UPDATE OF t, r SKIP LOCKED to skip without blocking.
    with psycopg.connect(store.cfg.database) as blocker, blocker.transaction():
        blocker.execute("SELECT 1 FROM tasks WHERE id=%s FOR UPDATE", (task["id"],))
        assert not await worker.once()
    assert await worker.once()
    assert store.thread(user, thread)["status"] == "completed"


@pytest.mark.parametrize("initial_failure", [False, True])
async def test_busy_terminal_write_preserves_run_for_recovery(
    queue, monkeypatch, initial_failure
):
    store, user = queue
    thread = store.enqueue(user, "Work", "first", agent="general")["thread_id"]
    other = store.enqueue(user, "Next", "next", agent="general")["thread_id"]
    worker = Worker(store, None, None)
    publish = store.finish
    locked = True
    attempts = []

    def finish(run, state, text):
        nonlocal locked
        if locked:
            locked = False
            raise psycopg.errors.LockNotAvailable("canceling statement due to lock timeout")
        publish(run, state, text)

    async def execute(run):
        attempts.append(run)
        if initial_failure and len(attempts) == 1:
            raise ValueError("test provider failure")
        store.finish(run, "completed", "Delivered")

    monkeypatch.setattr(worker, "execute", execute)
    monkeypatch.setattr(store, "finish", finish)
    await worker.once()
    assert store.thread(user, thread)["status"] == "running"
    assert await worker.once()
    assert store.thread(user, other)["status"] == "completed"
    expire(store, attempts[0])
    assert await worker.once()
    assert attempts[2]["id"] == attempts[0]["id"] and attempts[2]["lease"] != attempts[0]["lease"]
    assert store.thread(user, thread)["status"] == "completed"


async def test_heartbeat_continues_after_locked_transaction(queue, monkeypatch):
    store, user = queue
    store.enqueue(user, "Work", "first", agent="general")
    run = store.claim()
    worker = Worker(store, None, None)
    attempts = []

    def renew(claimed):
        attempts.append(claimed["lease"])
        if len(attempts) == 1:
            raise psycopg.errors.DeadlockDetected("deadlock detected")
        return False

    monkeypatch.setattr(store, "renew", renew)
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    await worker.heartbeat(run)
    assert attempts == [run["lease"], run["lease"]]
