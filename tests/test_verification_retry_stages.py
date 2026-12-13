"""A manual continuation starts at exactly one frozen native grading boundary."""

import json

import httpx
import pytest
from test_answer_verification import CHECKS, decisions, execute, setup
from test_deep_worker import instruction, reply
from test_evidence_handoff import CURRENT, LATER, REF, check, frozen
from test_large_answer_verification import file_calls
from test_native_revision import DRAFT, FIXED, grader, scripted, start
from test_streaming_verification import events, part, stream
from test_workspace_delegation_graph import OWNER

from agentos.answer_verification import freeze
from agentos.store import Store

pytestmark = pytest.mark.raw_requests
NAMES = [name + ": check the original answer" for name in (*CHECKS, "Task")]


def retry_state(store, run):
    with store.connection() as db:
        return json.loads(db.execute(
            "SELECT candidate FROM run_harness_policy WHERE run=?", (run["id"],)
        ).fetchone()[0]).get("_retry")


def retry(store, thread):
    from agentos.verification_retry import enqueue

    detail = store.thread(OWNER, thread)
    info = enqueue(store, OWNER, detail["id"], detail["execution_log"][-1]["run"])
    return info["stage"]


@pytest.mark.parametrize("stage", ["grader", "revision", "recheck"])
async def test_interruption_retains_only_the_stage_needed_for_recovery(tmp_path, stage):
    store = setup(tmp_path, designated=False)
    start(store)
    run = store.claim()
    assert freeze(store, run, {"state": "completed", "text": DRAFT})
    prefix = {"grader": [], "revision": [grader(False)], "recheck": [grader(False), FIXED]}[stage]
    interrupted = stream(part({"reasoning_content": "DISCARD private reasoning"}))
    _, decision = await check(store, run, *prefix, interrupted, answer=DRAFT)
    assert decision["status"] == "unverified"
    state = retry_state(store, run)
    assert state["stage"] == stage and state["digest"] == decision["candidate"]
    assert ("PRIVATE explanation" in str(state)) == (stage == "revision")
    assert (FIXED in str(state)) == (stage == "recheck")
    assert "DISCARD" not in str(state)
    public = str(store.thread(OWNER, run["thread_id"]))
    assert "PRIVATE" not in public and FIXED not in public and "DISCARD" not in public


@pytest.mark.parametrize("mode", [
    "denied", "rejected", "refused", "negative", "final", "input", "malformed", "ceiling",
])
async def test_only_technical_unverified_outcomes_become_retryable(tmp_path, mode):
    store = setup(tmp_path, designated=False)
    start(store)
    run = store.claim()
    assert freeze(store, run, {"state": "completed", "text": DRAFT})
    responses = {
        "denied": [httpx.Response(403)],
        "rejected": [stream(part({"refusal": "No"}, "stop"))],
        "refused": [grader(False), stream(part({"refusal": "No"}, "stop"))],
        "negative": [grader(False), FIXED, grader(False)],
        "final": [grader()],
        "input": [],
        "malformed": [grader(missing=True), grader(missing=True)],
        "ceiling": [reply({"role": "assistant", "content": "PRIVATE ordinary text"}) for _ in range(4)],
    }
    _, decision = await check(store, run, *responses[mode], answer=DRAFT, budget=1 if mode == "input" else 999_999)
    state = retry_state(store, run)
    if mode in ("malformed", "ceiling"):
        assert decision["status"] == "unverified" and state["stage"] == "grader"
    else:
        assert state is None


@pytest.mark.parametrize("stage", ["grader", "revision", "recheck"])
async def test_each_stage_preserves_json_negotiation_plan_and_native_iteration(tmp_path, stage):
    store = setup(tmp_path, designated=False)
    thread = start(store)
    names = [*NAMES, "Plan: Check the open task"]
    prefix = [DRAFT, grader(False, names=names), FIXED, grader(names=names)]
    stop = {"grader": 1, "revision": 2, "recheck": 3}[stage]
    plan = [{"content": "Validate the number", "status": "in_progress"}]
    model, original = scripted(httpx.Response(400, text="stream not supported"),
                               reply(instruction("write_todos", {"todos": plan}, "plan")),
                               *prefix[:stop], httpx.Response(503))
    await execute(store, model)
    assert len(original) == stop + 3 and retry(store, thread) == stage
    model, sent = scripted(*prefix[stop:])
    await execute(Store(store.cfg), model)
    assert len(sent) == 4 - stop
    assert all(not call.get("stream") and "Validate the number" in str(call["messages"]) for call in sent)
    if stage != "recheck":
        assert not sent[-2].get("tools") and "PRIVATE explanation" in str(sent[-2])
        assert "[Available:" in str(sent[-2]) and "[Context:" in str(sent[-2])
    assert "grader iteration 1" in str(sent[-1]) and all(name in str(sent[-1]) for name in names)
    assert FIXED in str(sent[-1])
    detail = store.thread(OWNER, thread)
    assert "PRIVATE" not in str(detail)
    assert decisions(detail)[0]["status"] == "passed"
    assessments = [e["data"]["round"] for e in detail["execution_log"][-1]["events"]
                   if e["kind"] == "grader_evaluation"]
    assert assessments == ([1, 2] if stage == "grader" else [2])


@pytest.mark.parametrize("changed", [False, True])
async def test_recheck_retry_cannot_rewrite_or_relax_frozen_criteria(tmp_path, changed):
    store = setup(tmp_path, designated=False)
    thread = start(store)
    model, _ = scripted(DRAFT, grader(False, names=NAMES), FIXED, httpx.Response(503))
    await execute(store, model)
    assert retry(store, thread) == "recheck"
    model, sent = scripted(grader() if changed else grader(False, names=NAMES))
    await execute(Store(store.cfg), model)
    detail = store.thread(OWNER, thread)
    assert len(sent) == 1 and FIXED in str(sent[0]) and FIXED not in str(detail)
    assert decisions(detail)[0]["status"] != "passed"
    if not changed:
        assert not detail.get("verification_retry")
        [assessment] = events(store, {"thread_id": thread}, "grader_evaluation")
        assert assessment["result"] == "max_iterations_reached"


async def test_protected_grader_retry_has_no_revision_authority(tmp_path):
    store = setup(tmp_path, designated=True)
    thread = start(store)
    model, _ = scripted(DRAFT, httpx.Response(503))
    await execute(store, model)
    assert retry(store, thread) == "grader"
    model, sent = scripted(grader(False), FIXED, grader())
    await execute(Store(store.cfg), model)
    detail = store.thread(OWNER, thread)
    assert len(sent) == 1 and detail["messages"][-1]["text"] == DRAFT
    assert not detail.get("verification_retry") and not decisions(detail)[0]["revision_attempted"]


async def test_retry_reuses_only_delivered_excerpts_then_moves_to_the_recheck(tmp_path):
    store, run = frozen(tmp_path, [REF], answer=DRAFT)
    lookup = ("more", "grep", {"pattern": "Amended", "output_mode": "content"})
    original, _ = await check(store, run, file_calls(lookup), grader(False), httpx.Response(503), answer=DRAFT)
    store.finish(run, "completed", DRAFT)
    assert retry(store, run["thread_id"]) == "revision"
    model, sent = scripted(FIXED, httpx.Response(503))
    await execute(Store(store.cfg), model)
    assert len(sent) == 2 and CURRENT in str(sent[0]) and LATER in str(sent[0])
    assert "padding" not in str(sent[0]) and not sent[0].get("tools")
    assert original[-1]["messages"][-1]["content"].partition("[Available:")[0] == (
        sent[0]["messages"][-1]["content"].partition("[Available:")[0]
    )
    assert retry(store, run["thread_id"]) == "recheck"
    model, rechecked = scripted(grader())
    await execute(Store(store.cfg), model)
    assert len(rechecked) == 1 and CURRENT in str(rechecked[0]) and FIXED in str(rechecked[0])
    detail = store.thread(OWNER, run["thread_id"])
    assert decisions(detail)[0]["status"] == "passed" and len(detail["calls"]) == 1


@pytest.mark.parametrize("passed", [True, False])
async def test_replacement_publishes_committed_retry_without_replaying_it(tmp_path, passed):
    store = setup(tmp_path, designated=False)
    thread = start(store)
    await execute(store, scripted(DRAFT, grader(False), httpx.Response(503))[0])
    assert retry(store, thread) == "revision"
    run = store.claim()
    _, verdict = await check(store, run, FIXED, grader() if passed else httpx.Response(503), answer=DRAFT)
    assert (verdict["status"] == "passed") == passed
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until=0 WHERE id=?", (run["id"],))
    model, sent = scripted("Must not run")
    await execute(Store(store.cfg), model)
    detail = store.thread(OWNER, thread)
    assert not sent and decisions(detail) == [verdict]
    assert detail["messages"][-1]["text"] == (FIXED if passed else DRAFT)
    with store.connection() as db:
        saved = db.execute("SELECT candidate FROM run_harness_policy WHERE run=?", (run["id"],)).fetchone()[0]
    if passed:
        assert saved is None and not detail.get("verification_retry")
    else:
        assert "_resume" not in saved and "PRIVATE" not in saved
        assert retry(store, thread) == "recheck"


@pytest.mark.parametrize("when", ["before_send", "before_publish"])
async def test_recheck_requires_the_original_source_at_send_and_publication(tmp_path, when):
    store, run = frozen(tmp_path, [REF], answer=DRAFT)
    await check(store, run, grader(False), FIXED, httpx.Response(503), answer=DRAFT)
    store.finish(run, "completed", DRAFT)
    assert retry(store, run["thread_id"]) == "recheck"
    model, sent = scripted(grader())

    def mutate():
        with store.connection(True) as db:
            db.execute("UPDATE tool_calls SET result='{}'")

    def handler(req):
        if when == "before_publish":
            mutate()
        return model(req)

    if when == "before_send":
        mutate()
    await execute(Store(store.cfg), handler)
    detail = store.thread(OWNER, run["thread_id"])
    assert len(sent) == int(when == "before_publish")
    assert not detail.get("verification_retry") and FIXED not in str(detail)
    assert decisions(detail)[0]["reason"] == "source_unavailable"


@pytest.mark.parametrize("stage", ["grader", "revision", "recheck"])
async def test_retry_during_quota_cooldown_preserves_the_same_stage(tmp_path, stage):
    store = setup(tmp_path, designated=False)
    thread = start(store)
    prefix = {"grader": [], "revision": [grader(False)], "recheck": [grader(False), FIXED]}[stage]
    await execute(store, scripted(DRAFT, *prefix, httpx.Response(402))[0])
    assert retry(store, thread) == stage
    model, sent = scripted("Must not run")
    await execute(Store(store.cfg), model)
    assert not sent
    detail = store.thread(OWNER, thread)
    assert decisions(detail)[0]["status"] == "unverified"
    assert detail["verification_retry"]["stage"] == stage
    with store.connection(True) as db:
        db.execute("UPDATE model_cooldowns SET until=0")
    assert retry(store, thread) == stage
    model, sent = scripted(*([FIXED] if stage == "revision" else []), grader())
    await execute(Store(store.cfg), model)
    assert decisions(store.thread(OWNER, thread))[0]["status"] == "passed"
    assert len(sent) == (2 if stage == "revision" else 1)
