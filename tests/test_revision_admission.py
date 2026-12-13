"""Revision timeout replacements require a live lease and fresh admission."""

import time

import httpx
import pytest
from test_answer_verification import decisions, execute, setup
from test_harness_review_followups import tools_for
from test_native_revision import DRAFT, FIXED, grader, scripted, start
from test_streaming_verification import events, part, stream
from test_workspace_delegation_graph import OWNER

from agentos import answer_verification as verification
from agentos import batch_budget, model_recovery, model_stream
from agentos.grading_context import estimated_tokens
from agentos.runtime import ChatModel
from agentos.store import Store

pytestmark = pytest.mark.raw_requests


def stalled(usage=None):
    frames = [{"choices": [], "usage": usage}] if usage else []
    return stream(part({"content": "PRIVATE fragment"}), *frames, 0.2)


async def test_revision_notice_is_fresh_transient_and_metered(tmp_path, monkeypatch):
    monkeypatch.setattr(model_stream, "STREAM_STALL_SECONDS", 0.04)
    store = setup(tmp_path, designated=False)
    thread = start(store)
    run = store.claim()
    run["harness_limits"] = {"turn_limit": 2}
    run.update(budget_batch=run["id"], budget_child=False, budget_limit=500_000)
    assert verification.freeze(store, run, {"state": "completed", "text": DRAFT})
    model, calls = scripted(grader(False), stalled({"prompt_tokens": 123, "completion_tokens": 7}),
                            FIXED, grader())
    async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as client:
        await verification.verify(store, run, ChatModel(client), DRAFT, time.time() + 900, 999_999)
    detail = store.thread(OWNER, thread)
    assert "[Available:" not in str(detail) and decisions(detail)[0]["status"] == "passed"
    assert "limit_detail" not in decisions(detail)[0]
    _, first, second, _ = events(store, run, "model_request")
    for request, body, balance in ((first, calls[1], "input 999,968 | shared 499,969"),
                                   (second, calls[2], "input 999,845 | shared 499,846")):
        assert not body.get("tools")
        assert "[Stage: revision]" in body["messages"][-1]["content"]
        tail = body["messages"][-1]["content"]
        assert f"[Available: 1 step incl. current | {balance} | " in tail
        assert "s]" in tail and "[Context:" in tail and "PRIVATE explanation" in tail
        assert request["estimated_input"] == estimated_tokens(len(httpx.Request("POST", "http://test", json=body).content))
        assert request["context_window"] > request["projected_input"]


@pytest.mark.parametrize("condition,reason", [
    ("run", "verification_budget"), ("shared", "verification_budget"),
    ("estimate", "verification_budget"), ("output_only", "verification_budget"),
    ("shared_estimate", "verification_budget"), ("shared_output_only", "verification_budget"),
    ("deadline", "verification_timeout"),
    ("cooldown", "verification_failed"), ("binding", "verification_failed"),
    ("evidence", "source_unavailable"), ("access", "source_unavailable"),
    ("concurrent_access", "source_unavailable"),
])
async def test_revision_replacement_needs_fresh_admission(tmp_path, monkeypatch, condition, reason):
    monkeypatch.setattr(model_stream, "STREAM_STALL_SECONDS", 0.04)
    store = setup(tmp_path, designated=False)
    thread = start(store)
    run = store.claim()
    if condition in ("evidence", "access", "concurrent_access"):
        tool = tools_for(store, False, ("lookup", True))["lookup"]["id"]
        store.tool_call(run, tool, {}, {"data": "Seven"}, "completed", "step", "a")
    shared = condition.startswith("shared")
    if shared:
        run.update(budget_batch=run["id"], budget_child=False, budget_limit=18_000)
    # One large revision fits, but two estimates exceed the remaining allowance.
    estimated = condition.endswith(("estimate", "output_only"))
    draft = DRAFT + (" " * 30_000 if estimated else "")
    assert verification.freeze(store, run, {"state": "completed", "text": draft})
    usage = {"prompt_tokens": 18_000, "completion_tokens": 7}
    if estimated:
        usage = {"completion_tokens": 7} if condition.endswith("output_only") else None
    model, calls = scripted(grader(False), stalled(usage), FIXED, grader())
    changes = {
        "access": "UPDATE mcp_tools SET active=0",
        "evidence": "UPDATE tool_calls SET result='{}'",
        "binding": "UPDATE run_model_bindings SET model='replacement' WHERE stage='agent'",
    }
    connection = store.connection

    def revoke_before_lock(write=False):
        # A competing writer commits just before the first write after the stalled receipt.
        if write and any(r["stage"] == "revision" for r in events(store, run, "model_response")):
            monkeypatch.setattr(store, "connection", connection)
            with connection(True) as db:
                db.execute(changes["access"])
        return connection(write)

    def observe(request):
        response = model(request)
        if len(calls) == 2:
            if condition in changes:
                with store.connection(True) as db:
                    db.execute(changes[condition])
            elif condition == "concurrent_access":
                monkeypatch.setattr(store, "connection", revoke_before_lock)
            elif condition == "cooldown":
                monkeypatch.setattr(model_recovery, "blocked", lambda *args: True)
            elif condition == "deadline":
                now = time.time()
                monkeypatch.setattr(time, "time", lambda: now + 11)
        return response

    limit = 18_000 if condition in ("run", "estimate", "output_only") else 999_999
    async with httpx.AsyncClient(transport=httpx.MockTransport(observe)) as client:
        assert await verification.verify(store, run, ChatModel(client), draft, time.time() + 10, limit) is None
    [result] = decisions(store.thread(OWNER, thread))
    assert result["status"] == "unverified" and result["reason"] == reason
    assert result["attempts"] == 1 and len(calls) == 2
    [failure] = events(store, run, "model_attempt_failed")
    assert failure["error"] == "model_stream_stalled"
    _, revision = events(store, run, "model_request")
    assert revision["stage"] == "revision" and revision["attempt"] == 1
    assert "revision_retry_for" not in revision
    if condition == "deadline":
        assert result["limit_detail"]["stage"] == "revision" and result["limit_detail"]["kind"] == "time"
    if shared or limit == 18_000:
        detail = result["limit_detail"]
        assert detail["stage"] == "revision" and detail["limit"] == 18_000
        assert detail["kind"] == ("shared_input" if shared else "input")
        assert detail["used"] + detail["estimated_input"] > detail["limit"]
        assert result["grade_detail"] == ("shared_input_limit" if shared else "run_input_limit")
        with store.connection() as db:
            actual = batch_budget.used(db, run) if shared else batch_budget.used_for_run(db, run)
            assert actual == 31 + (revision["estimated_input"] if estimated else 18_000)


@pytest.mark.parametrize("interrupted", [1, 2])
async def test_replacement_worker_cannot_reopen_revision(tmp_path, monkeypatch, interrupted):
    monkeypatch.setattr(model_stream, "STREAM_STALL_SECONDS", 0.04)
    store = setup(tmp_path, designated=False)
    thread = start(store)
    run = store.claim()
    assert verification.freeze(store, run, {"state": "completed", "text": DRAFT})
    model, calls = scripted(grader(False), stalled(), stalled(), FIXED, grader())

    def observe(request):
        response = model(request)
        if len(calls) == 1 + interrupted:
            with store.connection(True) as db:
                db.execute("UPDATE runs SET lease_until=0")
        return response

    async with httpx.AsyncClient(transport=httpx.MockTransport(observe)) as client:
        await verification.verify(store, run, ChatModel(client), DRAFT, time.time() + 10, 999_999)
    assert len(calls) == 1 + interrupted and not decisions(store.thread(OWNER, thread))
    await execute(Store(store.cfg), model)
    detail = store.thread(OWNER, thread)
    assert len(calls) == 1 + interrupted and detail["messages"][-1]["text"] == DRAFT
    [result] = decisions(detail)
    assert result["status"] == "unverified" and result["attempts"] == 1
    [evaluation] = events(store, run, "grader_evaluation")
    assert evaluation["round"] == 1 and evaluation["result"] == "needs_revision"
    _, *revisions = events(store, run, "model_request")
    assert [r["attempt"] for r in revisions] == list(range(1, interrupted + 1))
    if interrupted == 2:
        assert revisions[1]["revision_retry_for"] == revisions[0]["request_id"]
    with store.connection() as db:
        assert batch_budget.used_for_run(db, run) == 31 + sum(r["estimated_input"] for r in revisions)
