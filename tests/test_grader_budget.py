"""MT-01 through MT-03. Measure real rubric sends separately from native file calls."""

import pytest
from test_answer_verification import decisions, execute, grader
from test_deep_worker import reply
from test_evidence_navigation import ANSWER, CHOICES, DOC, READ, names
from test_large_answer_verification import evaluate, file_calls, source
from test_native_revision import grader as task_grader
from test_native_revision import scripted
from test_streaming_verification import events
from test_workspace_delegation_graph import OWNER

from agentos.answer_verification import delivery_context, freeze

pytestmark = pytest.mark.raw_requests


def main_turns(store, run, total):
    for n in range(total):
        action = "finish" if n == total - 1 else "tools" if n == 0 else "tool"
        store.model_call(run, f"agent-{n}", run["model"], None, None,
                         decision={"stage": "agent", "action": action})


def reads(count):
    return [file_calls((f"inspect-{n}", "read_file", READ)) for n in range(count)]


@pytest.mark.parametrize(("turns", "steps"), [
    (0, 3), (1, 3), (2, 3), (3, 3), (4, 3), (5, 4), (8, 7), (17, 16), (27, 26), (32, 31), (64, 63),
])
async def test_effective_main_turns_control_the_actual_last_request(tmp_path, turns, steps):
    store, run = source(tmp_path, DOC)
    main_turns(store, run, turns)
    for i, (stage, action) in enumerate([
        ("agent", "invalid"), ("agent", "incomplete"), ("agent", "ask"),
        ("compaction", "finish"), ("verification", "finish"), ("revision", "finish"),
    ]):
        store.model_call(run, f"other-{i}", run["model"], 1, 1, decision={"stage": stage, "action": action})
    store.model_call(run, "child", run["model"], 1, 1,
                     decision={"stage": "agent", "action": "finish", "subagent": True})
    store.trace(run, "model_request", {
        "stage": "agent", "attempt": 2, "request_id": "failed", "model": run["model"],
    })
    assert freeze(store, run, {"state": "completed", "text": ANSWER})
    sent, result = await evaluate(store, run, *reads(steps), grader(), answer=ANSWER, seconds=60)
    assert len(sent) == result["attempts"] == steps + 1
    assert f"At most {steps + 1} model requests" in str(sent[0]["messages"])
    requests = [e for e in events(store, run, "model_request") if e["stage"] == "verification"]
    assert [r["request_limit"] for r in requests] == [steps + 1] * (steps + 1)
    assert all(names(req) == CHOICES for req in sent[:-1])
    assert names(sent[-1]) == {"GraderResponse"}
    assert "1 step incl. current" in sent[-1]["messages"][-1]["content"]
    assert result["status"] == "passed" and result["checked_references"] == [1]
    assert result["evidence_tools"]["calls"]["read_file"] == steps


@pytest.mark.parametrize("reserved", [15, 16, 17])
async def test_replacement_keeps_the_frozen_limit_and_spent_slots(tmp_path, reserved):
    store, run = source(tmp_path, DOC)
    main_turns(store, run, 17)
    assert freeze(store, run, {"state": "completed", "text": ANSWER})
    main_turns(store, run, 28)  # Later receipts must never increase a frozen limit.
    for n in range(reserved):
        store.trace(run, "model_request", {
            "stage": "verification", "request_id": f"taken-{n}", "model": run["model"], "round": 1,
        })
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until=0")
    remaining = [*reads(1), grader()][reserved - 15:]
    provider, sent = scripted(*remaining)
    await execute(store, provider)
    thread = store.thread(OWNER, run["thread_id"])
    [result] = decisions(thread)
    assert thread["status"] == "completed"
    assert len(sent) == 17 - reserved and result["attempts"] == 17
    assert not sent or names(sent[-1]) == {"GraderResponse"}
    assert (result["status"] == "passed") == (reserved == 15)


@pytest.mark.parametrize("frozen", [None, 13])
async def test_legacy_candidate_keeps_its_original_ceiling(tmp_path, frozen):
    store, run = source(tmp_path, DOC)
    main_turns(store, run, 27)
    with store.connection(True) as db:
        db.execute("UPDATE run_harness_policy SET candidate=json_object('text', ?) WHERE run=?", (ANSWER, run["id"]))
        if frozen:
            db.execute("UPDATE run_harness_policy SET candidate=json_set(candidate,'$._grader_limit',?) WHERE run=?",
                       (frozen, run["id"]))
    limit = frozen or 4
    sent, result = await evaluate(store, run, *reads(limit - 1), grader(), answer=ANSWER)
    assert result["status"] == "passed" and len(sent) == limit
    assert names(sent[-1]) == {"GraderResponse"}


@pytest.mark.parametrize("limit", [36, 32])
async def test_long_grade_and_revision_do_not_share_collection_slots(tmp_path, limit):
    store, run = source(tmp_path, DOC)
    run.update(verification_trigger=None, verification_criteria="Check the corrected totals.",
               harness_limits={"turn_limit": limit})
    for n in range(32):
        store.trace(run, "model_request", {
            "stage": "agent", "model": run["model"], "request_id": f"agent-{n}", "estimated_input": 100,
        })
    main_turns(store, run, 32)
    draft = "East total 8."
    assert freeze(store, run, {"state": "completed", "text": draft})
    sent, result = await evaluate(
        store, run, *reads(10), task_grader(False), reply({"content": ANSWER}),
        *reads(1), task_grader(), answer=draft,
    )
    assert len(sent) == 14 and result["status"] == "passed"
    assert not sent[11].get("tools") and result["attempts"] == 13
    assert delivery_context(store, run)[0]["_revision"] == ANSWER
    requests = events(store, run, "model_request")[32:]
    assert [r["round"] for r in requests if r["stage"] == "verification"] == [1] * 11 + [2] * 2
    for index, stage in ((0, "initial grading"), (12, "recheck")):
        tail = sent[index]["messages"][-1]["content"]
        assert requests[index]["request_limit"] == 32
        assert "32 steps incl. current" in tail and f"[Stage: {stage}]" in tail


async def test_early_verdict_and_fresh_recheck_get_same_allowance(tmp_path):
    store, run = source(tmp_path, DOC)
    run.update(verification_trigger=None, verification_criteria="Check the corrected totals.")
    main_turns(store, run, 27)
    draft = "East total 8."
    assert freeze(store, run, {"state": "completed", "text": draft})

    sent, result = await evaluate(
        store, run, *reads(1), task_grader(False), reply({"content": ANSWER}),
        *reads(26), task_grader(), answer=draft, seconds=60,
    )
    assert result["revision_attempted"] and result["status"] == "passed"
    assert names(sent[1]) == CHOICES and not sent[2].get("tools")
    assert not any(m["role"] == "tool" for m in sent[3]["messages"])
    assert names(sent[-1]) == {"GraderResponse"}
    rounds = [e["round"] for e in events(store, run, "model_request") if e["stage"] == "verification"]
    assert rounds == [1] * 2 + [2] * 27
    for index in (0, 3):
        assert "27 steps incl. current" in sent[index]["messages"][-1]["content"]
    revision = next(e for e in events(store, run, "model_request") if e["stage"] == "revision")
    remaining = 999_999 - 45 - 31 - revision["estimated_input"]
    assert f"input {remaining:,}" in sent[3]["messages"][-1]["content"]
    assert delivery_context(store, run)[0]["_revision"] == ANSWER


async def test_last_send_cannot_read_or_enable_an_extra_request(tmp_path):
    store, run = source(tmp_path, DOC)
    main_turns(store, run, 27)
    assert freeze(store, run, {"state": "completed", "text": ANSWER})
    sent, result = await evaluate(store, run, *reads(27), grader(), answer=ANSWER, seconds=60)
    assert len(sent) == 27 and names(sent[-1]) == {"GraderResponse"}
    assert result["status"] == "unverified" and result["evidence_tools"]["calls"]["read_file"] == 26
    assert result["limit_detail"] == {"stage": "initial_grading", "kind": "requests", "used": 27, "limit": 27}


@pytest.mark.parametrize("size,recheck", [(17, False), (18, True), (40, False)])
async def test_large_native_file_batch_is_one_decision(tmp_path, size, recheck):
    store, run = source(tmp_path, DOC)
    run.update(verification_trigger=None, verification_criteria="Check the corrected totals.")
    draft = "East total 8." if recheck else ANSWER
    assert freeze(store, run, {"state": "completed", "text": draft})
    before = [*reads(1), task_grader(False), reply({"content": ANSWER})] if recheck else []
    ids = [f"read-{i}" for i in range(size)]
    batch = file_calls(*[(key, "read_file", READ) for key in ids])
    sent, result = await evaluate(store, run, *before, batch, task_grader(), answer=draft)
    assert result["status"] == "passed" and len(sent) == len(before) + 2
    assert "at most 16 file calls" not in str(sent[-2]["messages"])
    assert [m["tool_call_id"] for m in sent[-1]["messages"] if m["role"] == "tool"] == ids
    assert result["checked_references"] == [1]
    assert result["evidence_tools"]["calls"]["read_file"] == size


async def test_large_batch_checks_last_call_before_any_dispatch(tmp_path):
    store, run = source(tmp_path, DOC)
    calls = [(f"read-{i}", "read_file", READ) for i in range(17)]
    calls.append(("bad", "read_file", READ | {"offset": "invalid"}))
    sent, result = await evaluate(store, run, file_calls(*calls), *reads(1), grader(), answer=ANSWER)
    issue = events(store, run, "model_response")[0]
    assert issue["grader_issue"] == "invalid_arguments" and issue["grader_call_index"] == 18
    assert len(sent) == 3 and result["status"] == "passed"
    assert result["evidence_tools"]["calls"]["read_file"] == 1


async def test_a_file_batch_does_not_prevent_a_later_read(tmp_path):
    store, run = source(tmp_path, DOC)
    batch = file_calls(*[(f"path-{n}", "ls", {"path": "/evidence/"}) for n in range(16)])
    sent, result = await evaluate(store, run, batch, *reads(1), grader(), answer=ANSWER)
    assert len(sent) == 3 and result["status"] == "passed"
    assert result["checked_references"] == [1]
    assert result["evidence_tools"]["calls"] == {"ls": 16, "glob": 0, "grep": 0, "read_file": 1}
