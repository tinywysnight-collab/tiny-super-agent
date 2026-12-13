"""Run the installed rubric graph against complete and streamed model mistakes."""

import json
import time

import httpx
import pytest
from test_answer_verification import decisions, execute, grader
from test_evidence_navigation import ANSWER, CHOICES, DOC, READ, names
from test_large_answer_verification import evaluate, file_calls, source
from test_lookup_retry import omission
from test_native_revision import grader as task_grade
from test_native_revision import scripted
from test_streaming_verification import events, part, streamed
from test_streaming_verification import stream as frames
from test_workspace_delegation_graph import OWNER

from agentos import model_recovery
from agentos.answer_verification import freeze, verify
from agentos.runtime import ChatModel

pytestmark = pytest.mark.raw_requests

READ_CALL = ("read", "read_file", READ)
LIST = ("list", "ls", {"path": "/evidence/"})
INVALID = ("bad", "read_file", {"file_path": "PRIVATE path", "offset": "PRIVATE offset"})


def issue_log(store, run):
    return [r for r in events(store, run, "model_response") if r.get("grader_issue")]


@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("kind", ["missing_call", "invalid_arguments"])
async def test_correct_once_with_native_history_and_charge_each_attempt(tmp_path, stream, kind):
    store, run = source(tmp_path, DOC)
    bad = omission() if kind == "missing_call" else file_calls(INVALID)
    if stream:
        bad = (frames(part({"content": "PRIVATE marker"}, "stop"),
                      {"usage": bad.json()["usage"]}) if kind == "missing_call" else streamed(bad))
    sent, result = await evaluate(
        store, run, file_calls(LIST), bad, file_calls(READ_CALL), grader(), answer=ANSWER,
    )
    assert len(sent) == result["attempts"] == 4 and result["status"] == "passed"
    assert result["evidence_tools"]["calls"] == {"ls": 1, "read_file": 1, "grep": 0, "glob": 0}
    assert result["checked_references"] == [1] and not result["revision_attempted"]
    assert sent[2]["messages"][:-1] == sent[1]["messages"][:-1]
    assert [names(req) for req in sent] == [CHOICES, CHOICES, CHOICES, {"GraderResponse"}]
    assert "2 steps incl. current" in sent[2]["messages"][-1]["content"]
    assert ["Correction:" in str(req) for req in sent] == [False, False, True, False]
    assert "PRIVATE" not in json.dumps(sent)
    [issue] = issue_log(store, run)
    assert issue["grader_issue"] == kind and issue["round"] == 1
    assert issue["grader_call_count"] == (0 if kind == "missing_call" else 1)
    if kind == "invalid_arguments":
        assert issue["grader_call_index"] == 1
        assert "offset" in sent[2]["messages"][-1]["content"]
    reqs = events(store, run, "model_request")
    receipts = events(store, run, "model_response")
    assert reqs[2]["grader_retry_for"] == reqs[1]["request_id"] == issue["call_id"]
    assert [r["request_id"] for r in reqs] == [r["call_id"] for r in receipts]
    assert sum(r["input"] for r in receipts) == 121 + (12 if kind == "missing_call" else 45)
    assert "PRIVATE" not in json.dumps([reqs, receipts, result])


@pytest.mark.parametrize("case,code", [
    ("unknown", "unknown_tool"), ("mixed", "mixed_verdict"), ("duplicate", "duplicate_id"),
    ("arguments", "invalid_arguments"), ("invalid_json", "malformed_call"),
])
async def test_whole_batch_diagnostics_and_terminal_errors(tmp_path, case, code):
    store, run = source(tmp_path, DOC)
    second = {
        "unknown": ("write", "PRIVATE tool", {}), "mixed": ("mixed", "GraderResponse", {}),
        "duplicate": ("list", "read_file", READ),
    }.get(case, INVALID)
    bad = file_calls(LIST, second)
    if case == "invalid_json":
        data = bad.json()
        data["choices"][0]["message"]["tool_calls"][1]["function"]["arguments"] = "{PRIVATE"
        bad = httpx.Response(200, json=data)
    sent, result = await evaluate(store, run, bad, omission(), grader())
    assert len(sent) == (2 if case == "arguments" else 1)
    assert result["status"] == "unverified" and not result["checked_references"]
    assert not any(result["evidence_tools"]["calls"].values())
    issues = issue_log(store, run)
    assert issues[0]["grader_issue"] == code
    assert issues[0]["grader_call_count"] == issues[0]["grader_call_index"] == 2
    assert "PRIVATE" not in json.dumps([issues, result, sent])
    if case == "arguments":
        assert issues[1]["grader_issue"] == "missing_call"


@pytest.mark.parametrize("missing", [True, False])
async def test_no_correction_when_invalid_call_has_no_completion_signal(tmp_path, missing):
    store, run = source(tmp_path, DOC)
    data = file_calls(INVALID).json()
    if missing:
        del data["choices"][0]["finish_reason"]
    else:
        data["choices"][0]["finish_reason"] = None
    sent, result = await evaluate(store, run, httpx.Response(200, json=data), grader())
    assert len(sent) == 1 and result["status"] == "unverified"
    [issue] = issue_log(store, run)
    assert issue["grader_issue"] == "invalid_arguments" and not issue["grader_can_retry"]
    assert not any(result["evidence_tools"]["calls"].values())


async def test_no_repair_on_last_slot_or_fabricated_support(tmp_path):
    store, run = source(tmp_path, DOC)
    sent, result = await evaluate(
        store, run, file_calls(READ_CALL), file_calls(LIST), omission(),
        file_calls(("blocked", "read_file", READ)), grader(),
    )
    assert len(sent) == 4 and result["status"] == "unverified"
    assert names(sent[-1]) == {"GraderResponse"}
    assert "Correction:" in sent[-1]["messages"][-1]["content"]
    assert "Final step" in sent[-1]["messages"][-1]["content"]
    assert [i["grader_issue"] for i in issue_log(store, run)] == ["missing_call", "verdict_only"]
    assert result["evidence_tools"]["calls"]["read_file"] == 1


async def test_retry_still_needs_current_evidence(tmp_path):
    store, run = source(tmp_path, DOC)
    sent, result = await evaluate(store, run, omission(), grader())
    assert len(sent) == 2 and result["status"] == "unverified"
    assert result["grade_detail"] == "search_incomplete" and not result["checked_references"]


@pytest.mark.parametrize("case", ["bad_tool", "duplicate", "mixed"])
async def test_terminal_action_dominates_correctable_argument(tmp_path, case):
    store, run = source(tmp_path, DOC)
    code, second = {
        "bad_tool": ("unknown_tool", ("x", "execute", {})),
        "duplicate": ("duplicate_id", ("bad", "ls", {})),
        "mixed": ("mixed_verdict", ("x", "GraderResponse", {})),
    }[case]
    sent, result = await evaluate(store, run, file_calls(INVALID, second), grader())
    assert len(sent) == 1 and result["status"] == "unverified"
    assert issue_log(store, run)[0]["grader_issue"] == code
    assert not any(result["evidence_tools"]["calls"].values())


async def test_no_untrusted_keys_or_values_in_feedback_or_diagnostics(tmp_path):
    store, run = source(tmp_path, DOC)
    bad = ("bad", "read_file", READ | {"PRIVATE unexpected field": "PRIVATE content"})
    sent, result = await evaluate(store, run, file_calls(bad), file_calls(READ_CALL), grader())
    assert result["status"] == "passed" and len(sent) == 3
    assert "PRIVATE" not in json.dumps([sent, issue_log(store, run)])
    assert "grader_field" not in issue_log(store, run)[0]


async def test_recovered_terminal_failure_does_not_reopen_inspection(tmp_path):
    store, run = source(tmp_path, DOC)
    assert freeze(store, run, {"state": "completed", "text": ANSWER})
    store.trace(run, "model_request", {
        "stage": "verification", "model": run["model"], "request_id": "first", "round": 1,
    })
    store.model_call(run, "first", run["model"], 123, 5, decision={
        "stage": "verification", "round": 1, "grader_issue": "unknown_tool",
        "grader_call_count": 1, "grader_can_retry": False,
    })
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until=0")
    handler, sent = scripted(file_calls(READ_CALL), grader())
    await execute(store, handler)
    [result] = decisions(store.thread(OWNER, run["thread_id"]))
    assert not sent and result["status"] == "unverified" and result["attempts"] == 1


async def test_native_coverage_retry_cannot_restore_a_used_correction(tmp_path):
    store, run = source(tmp_path, DOC)
    sent, result = await evaluate(store, run, omission(), grader(missing=True), omission(), grader())
    assert len(sent) == 3 and result["status"] == "unverified"
    assert len(issue_log(store, run)) == 2
    assert sum("Correction:" in str(r) for r in sent) == 1
    assert "previous attempt" in str(sent[-1]["messages"]).lower()


@pytest.mark.parametrize(("condition", "reason"), [
    ("access", "source_unavailable"), ("funds", "verification_budget"),
    ("shared", "verification_budget"), ("time", "verification_timeout"),
    ("cooldown", "verification_failed"),
])
async def test_every_correction_needs_fresh_admission(tmp_path, monkeypatch, condition, reason):
    store, run = source(tmp_path, DOC)
    if condition == "shared":
        run.update(budget_batch=run["id"], budget_child=False, budget_limit=100_000)

    def reject():
        if condition == "access":
            with store.connection(True) as db:
                db.execute("UPDATE mcp_tools SET active=0")
        elif condition == "cooldown":
            monkeypatch.setattr(model_recovery, "blocked", lambda *args: True)
        elif condition == "time":
            now = time.time()
            monkeypatch.setattr(time, "time", lambda: now + 11)
        raw = omission().json()
        if condition in ("funds", "shared"):
            raw["usage"]["prompt_tokens"] = 999_999
        return httpx.Response(200, json=raw)

    sent, result = await evaluate(store, run, reject, file_calls(READ_CALL), grader())
    assert result["status"] == "unverified" and result["reason"] == reason
    assert len(sent) == result["attempts"] == len(issue_log(store, run)) == 1
    assert "grader_retry_for" not in events(store, run, "model_request")[0]
    assert not result["checked_references"]


@pytest.mark.parametrize("reserved", [False, True])
async def test_worker_replacement_resumes_only_an_unspent_correction(tmp_path, reserved):
    store, run = source(tmp_path, DOC)
    assert freeze(store, run, {"state": "completed", "text": ANSWER})
    store.trace(run, "model_request", {
        "stage": "verification", "model": run["model"], "request_id": "first", "round": 1,
    })
    store.model_call(run, "first", run["model"], 123, 5, decision={
        "stage": "verification", "round": 1, "grader_issue": "missing_call",
        "grader_call_count": 0, "grader_can_retry": True,
    })
    if reserved:
        store.trace(run, "model_request", {
            "stage": "verification", "model": run["model"], "request_id": "reserved",
            "round": 1, "grader_retry_for": "first", "estimated_input": 1000,
        })
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until=0")
    handler, sent = scripted(omission(), file_calls(READ_CALL), grader())
    await execute(store, handler)
    [result] = decisions(store.thread(OWNER, run["thread_id"]))
    assert result["status"] == "unverified" and len(sent) == 1
    assert ("Correction:" in str(sent[0])) == (not reserved)
    assert result["attempts"] == 2 + reserved
    assert sum("grader_retry_for" in r for r in events(store, run, "model_request")) == 1


async def test_draft_revision_gets_a_fresh_correction_only_in_the_new_round(tmp_path):
    store, run = source(tmp_path, DOC)
    run.update(verification_trigger=None, verification_criteria="Check totals.")
    draft = "East total 8."
    assert freeze(store, run, {"state": "completed", "text": draft})
    handler, sent = scripted(
        omission(), file_calls(READ_CALL), task_grade(False), ANSWER,
        file_calls(INVALID), file_calls(READ_CALL), task_grade(),
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        final = await verify(store, run, ChatModel(client), draft, time.time() + 20, 999_999)
    assert final == ANSWER and len(sent) == 7
    assert "Correction:" not in str(sent[3]) and "West revised" not in str(sent[4])
    requests = events(store, run, "model_request")
    assert [r["round"] for r in requests if "grader_retry_for" in r] == [1, 2]
    assert [i["round"] for i in issue_log(store, run)] == [1, 2]
