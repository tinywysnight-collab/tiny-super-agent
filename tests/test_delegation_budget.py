"""CE-03. Shared admission must survive parallel Workers and replacement."""

import asyncio
import json
import time

import httpx
import pytest
from test_deep_worker import instruction
from test_harness_model_policy import reply
from test_workspace_delegation_graph import OWNER, define

from agentos import batch_budget
from agentos.answer_verification import JudgeTransport, snapshot
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store


@pytest.fixture
def workspace(tmp_path):
    store = Store(Settings(tmp_path / "budget.db", password="test", native_harness=True))
    store.initialize()
    return store


def split(store, isolated):
    reader = define(store, "Reader")
    agent = store.save_agent(
        OWNER,
        {
            "name": "Coordinator",
            "model": "test",
            "instructions": "Compare",
            "tools": [],
            "delegate_ids": [] if isolated else [reader["id"]],
            "harness_limits": {"input_limit": 100000},
        },
    )
    store.enqueue(OWNER, "Compare", "first", agent=agent["id"])
    parent = store.claim()
    store.model_call(parent, "dispatch", "test", 55000, 500)
    store.delegate(
        parent,
        [
            {
                "agent_id": (agent if isolated else reader)["id"],
                "brief": brief,
                "required_tools": [],
            }
            for brief in ("One", "Two")
        ],
        checkpoint_ref={},
        interrupt_id="split",
        isolated=isolated,
    )
    return parent, store.claim(), store.claim()


@pytest.mark.parametrize("isolated", [True, False])
async def test_atomic_admission_and_missing_usage(workspace, isolated):
    root, a, b = split(workspace, isolated)
    assert a["budget_batch"] == b["budget_batch"] == root["id"]

    def request(run, name, stage="agent", size=15000, final=False):
        return batch_budget.request(
            Store(workspace.cfg),
            run,
            {
                "stage": stage,
                "request_id": name,
                "model": "test",
                "estimated_input": size,
            },
            final=final,
        )

    admitted = await asyncio.gather(
        asyncio.to_thread(request, a, "a"), asyncio.to_thread(request, b, "b")
    )
    assert sum(admitted) == 1
    winner, other, request_id = (a, b, "a") if admitted[0] else (b, a, "b")
    workspace.model_call(winner, request_id, "test", None, None)
    with workspace.connection(True) as db:
        db.execute("UPDATE runs SET lease_until=0 WHERE id=?", (other["id"],))
    reclaimed = Store(workspace.cfg).claim()
    assert reclaimed["id"] == other["id"]
    assert not request(reclaimed, "second", "compaction")
    assert request(reclaimed, "final", size=12000, final=True)
    workspace.model_call(reclaimed, "final", "test", 4000, 3)
    assert request(winner, "small", size=500)
    workspace.finish(winner, "completed", "A")
    workspace.finish(reclaimed, "completed", "B")
    synthesis = workspace.claim()
    assert synthesis["budget_batch"] == root["id"] and not synthesis["budget_child"]
    assert request(synthesis, "synthesis", size=20000, final=True)
    assert not request(synthesis, "more", size=1000, final=True)
    assert request(synthesis, "check", "verification", size=2000)
    assert not request(synthesis, "too-large", "verification", size=4000)
    workspace.finish(synthesis, "completed", "Delivered")
    workspace.enqueue(OWNER, "New task", "next", agent=root["agent_id"])
    assert not workspace.claim().get("budget_batch")
    with workspace.connection() as db:
        assert db.execute("SELECT sum(input) FROM model_calls").fetchone()[0] == 59000


def test_compaction_checks_followup_room_without_charging_it(workspace):
    _, first, other = split(workspace, True)
    summary = {"stage": "compaction", "request_id": "summary", "estimated_input": 5000}
    assert not batch_budget.request(workspace, first, summary, followup_tokens=15_001)
    assert batch_budget.request(workspace, first, summary, followup_tokens=15_000)
    with workspace.connection() as db:
        assert batch_budget.used(db, other) == 60_000
        rows = db.execute(
            """SELECT kind, json_extract(data,'$.followup_tokens') FROM run_events
               WHERE run=? AND kind IN ('batch_input_budget', 'model_request') ORDER BY seq""",
            (first["id"],),
        )
        assert [tuple(r) for r in rows] == [
            ("batch_input_budget", 15_001),
            ("model_request", 15_000),
        ]
    # A sibling can still claim the remaining capacity. The actual next turn
    # must independently clear normal atomic admission.
    turn = {"stage": "agent", "request_id": "next", "estimated_input": 15_000}
    assert batch_budget.request(workspace, other, turn)
    assert not batch_budget.request(workspace, first, turn)


def test_compaction_also_checks_local_limit_without_a_batch(workspace):
    workspace.enqueue(OWNER, "Check", "q", agent="general")
    run = workspace.claim() | {"harness_limits": {"input_limit": 100_000}}
    workspace.model_call(run, "first", "test", 80_000, 500)
    summary = {"stage": "compaction", "request_id": "summary", "estimated_input": 5000}
    assert not batch_budget.request(workspace, run, summary, followup_tokens=15_001)
    assert batch_budget.request(workspace, run, summary, followup_tokens=15_000)
    with workspace.connection() as db:
        assert batch_budget.used_for_run(db, run) == 85_000
        assert (
            db.execute(
                "SELECT COUNT(*) FROM run_events WHERE kind='review_input_budget'"
            ).fetchone()[0]
            == 1
        )


def test_only_confirmed_rejections_release_matching_unreceipted_input(workspace):
    _, first, other = split(workspace, False)
    data = {"stage": "agent", "estimated_input": 1000}
    for key in ("a", "b", "c", "d", "e"):
        assert batch_budget.request(workspace, first, data | {"request_id": key})
    assert batch_budget.request(workspace, other, data | {"request_id": "a"})
    for key, details in (
        ("a", {"input_rejected": True}),
        ("a", {"input_rejected": True}),  # A duplicate failure cannot release another estimate.
        ("b", {"input_rejected": True, "received_output": True}),
        ("c", {"error": "model_http_429"}),  # Older records lack an explicit rejection marker.
        ("d", {"input_rejected": True}),
        ("e", {"input_rejected": True}),
    ):
        workspace.trace(first, "model_attempt_failed", {"request_id": key, **details})
    workspace.model_call(first, "d", "test", 777, 50)
    workspace.model_call(first, "e", "test", None, 50)
    with workspace.connection() as db:
        assert batch_budget.used(db, other) == 55_000 + 4000 + 777
        assert batch_budget.used_for_run(db, first) == 3777
        assert db.execute("SELECT sum(input) FROM model_calls").fetchone()[0] == 55_777


def test_only_http_429_before_output_qualifies_for_release():
    request = httpx.Request("POST", "https://provider.test")
    for status in (429, 408, 500, 503):
        with pytest.raises(httpx.HTTPStatusError) as exc:
            httpx.Response(status, request=request).raise_for_status()
        assert batch_budget.input_rejected(exc.value, {}) is (status == 429)
        assert not batch_budget.input_rejected(exc.value, {"received_output": True})
    assert not batch_budget.input_rejected(httpx.ReadTimeout("429"), {})
    for body in ({"usage": {"prompt_tokens": 73}}, {"choices": [{"message": {"content": "hi"}}]}):
        with pytest.raises(httpx.HTTPStatusError) as exc:
            httpx.Response(429, request=request, json=body).raise_for_status()
        assert not batch_budget.input_rejected(exc.value, {})


@pytest.mark.parametrize("status", [429, 503])
@pytest.mark.parametrize("streaming", [False, True])
async def test_verification_releases_only_rejected_input_and_keeps_attempts(workspace, status, streaming):
    body = {"stream": True, "stream_options": {"include_usage": True}} if streaming else {}
    size = len(httpx.Request("POST", "https://provider.test", json=body).content)
    estimate = 64 + (size + 2) // 3
    _, run, _ = split(workspace, True)
    deadline = time.time() + 60
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(status))
    ) as client:
        view = snapshot(workspace, run)
        first = JudgeTransport(workspace, run, ChatModel(client), view, deadline, estimate, streaming=streaming)
        with pytest.raises(httpx.HTTPStatusError):
            await first.handle_async_request(
                httpx.Request("POST", "https://provider.test", content=b"{}")
            )
        with workspace.connection() as db:
            assert batch_budget.used(db, run) == 55_000 + (0 if status == 429 else estimate)
        second = JudgeTransport(workspace, run, ChatModel(client), view, deadline, estimate, streaming=streaming)
        if status == 429:
            assert second.reserve(size)
            second.limit = 9999
            # The rejected request released its input estimate, but consumed
            # attempt one. Only two of the four physical slots remain.
            assert second.reserve(size, file_tools=True)
            assert second.reserve(size)
        with pytest.raises(ValueError, match="verification_budget"):
            second.reserve(size)


async def test_collection_crossing_batch_limit_suppresses_tools(workspace):
    agent = workspace.save_agent(
        OWNER,
        {
            "name": "Coordinator",
            "model": "test",
            "instructions": "Compare",
            "tools": [],
            "harness_limits": {"input_limit": 100000},
        },
    )
    tid = workspace.enqueue(OWNER, "Compare A and B", "q", agent=agent["id"])["thread_id"]
    requests = []

    def provider(req):
        body = json.loads(req.content)
        requests.append(body)
        if len(requests) == 1:
            return reply(
                instruction("delegate_contexts", {"briefs": ["A", "B"]}, "split"), 60000, 3
            )
        if len(requests) == 2:
            return reply(instruction("ls", {}, "late"), 16000, 3)
        return reply({"content": "No more evidence."}, 1000, 4)

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as client:
        for _ in range(4):
            assert await Worker(Store(workspace.cfg), ChatModel(client), None).once()
    assert workspace.thread(OWNER, tid)["status"] == "completed"
    assert not requests[2].get("tools") and not requests[3].get("tools")
    with workspace.connection() as db:
        assert not db.execute("SELECT 1 FROM tool_calls WHERE name='ls'").fetchone()
        assert (
            db.execute("""SELECT count(*) FROM run_events WHERE kind='review_synthesis'
                          AND json_extract(data,'$.reason')='batch_input_budget'""").fetchone()[0]
            == 2
        )
