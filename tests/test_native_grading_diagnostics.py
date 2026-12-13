"""Only accepted native evaluations may contribute public diagnostic fields."""

import json

import httpx
import pytest
from test_answer_verification import CHECKS, decisions, execute, setup
from test_deep_worker import reply
from test_evidence_handoff import REF, check, frozen
from test_native_revision import DRAFT, FIXED, grader, scripted, start
from test_streaming_verification import events
from test_workspace_delegation_graph import OWNER

pytestmark = pytest.mark.raw_requests


def failed(gap, **kwargs):
    payload = grader(False, **kwargs).json()
    function = payload["choices"][0]["message"]["tool_calls"][0]["function"]
    args = json.loads(function["arguments"])
    args["criteria"][2]["gap"] = gap
    function["arguments"] = json.dumps(args)
    return httpx.Response(200, json=payload)


@pytest.mark.parametrize("passed", [True, False])
async def test_revision_reason_precedes_rework_and_remains_after_recheck(tmp_path, passed):
    store = setup(tmp_path, designated=False)
    thread = start(store)
    names = [label + ": PRIVATE text" for label in [*CHECKS, "Task"]]
    model, calls = scripted(DRAFT, failed("[conflict] PRIVATE fix", names=names), FIXED,
                            grader(passed, names=names))
    await execute(store, model)
    detail = store.thread(OWNER, thread)
    assert "PRIVATE" not in json.dumps(detail)
    assert "PRIVATE fix" in str(calls[2]) and "conflict" in str(calls[1])
    log = detail["execution_log"][-1]["events"]
    first, second = [e for e in log if e["kind"] == "grader_evaluation"]
    _, initial, revision, recheck = [e for e in log if e["kind"] == "model_request"]
    assert log.index(initial) < log.index(first) < log.index(revision) < log.index(recheck) < log.index(second)
    criteria = [{"criterion": name, "passed": True} for name in [*CHECKS, "Task"]]
    criteria[2].update(passed=False, reason="conflict")
    assert first["data"] == {"round": 1, "request_id": initial["data"]["request_id"],
                             "result": "needs_revision", "criteria": criteria}
    criteria[2] = {"criterion": "Contradiction", "passed": passed}
    if not passed:
        criteria[2]["reason"] = "unspecified"
    assert second["data"] == {"round": 2, "request_id": recheck["data"]["request_id"],
                              "result": "satisfied" if passed else "max_iterations_reached", "criteria": criteria}
    assert detail["messages"][-1]["text"] == (FIXED if passed else DRAFT)
    assert (decisions(detail)[0]["status"] == "passed") == passed


@pytest.mark.parametrize("tag,expected", [
    ("[conflict S2 R1]", {"reason": "conflict", "section": 2, "receipt": 1}),
    ("[missing S16 R99]", {"reason": "missing"}),
    ("[format R1]", {"reason": "format", "receipt": 1}),
    ("[untrusted S1 R1]", {"reason": "unspecified"}),
    ("provider free text", {"reason": "unspecified"}),
])
async def test_reason_uses_only_numbered_answer_and_delivered_receipt(tmp_path, tag, expected):
    answer = "First claim.\n\nSecond claim."
    store, run = frozen(tmp_path, [REF], answer=answer)
    _, decision = await check(store, run, failed(tag + " PRIVATE fix"), FIXED, grader(), answer=answer)
    assert decision["status"] == "passed"
    initial, _ = events(store, run, "grader_evaluation")
    assert initial["criteria"][2] == {"criterion": "Contradiction", "passed": False, **expected}
    assert "PRIVATE" not in str(initial)


@pytest.mark.parametrize("mode", ["missing", "wrong", "stale", "transport"])
async def test_unusable_grades_cannot_publish(tmp_path, mode):
    store = setup(tmp_path, designated=False)
    thread = start(store)
    names = [*CHECKS, "PRIVATE" if mode == "wrong" else "Task"]
    response = grader(False, missing=mode == "missing", names=names)
    # Native coverage correction retries a completely empty assessment once.
    model, calls = scripted(DRAFT, httpx.Response(503) if mode == "transport" else response, response)

    def observe(request):
        result = model(request)
        if mode == "stale" and len(calls) == 2:
            with store.connection(True) as db:
                db.execute("UPDATE runs SET lease_until=0")
        return result

    await execute(store, observe)
    detail = store.thread(OWNER, thread)
    assert not any(e["kind"] == "grader_evaluation" for e in detail["execution_log"][-1]["events"])
    assert "PRIVATE" not in str(detail)
    assert len(calls) == (3 if mode == "missing" else 2)


async def test_plain_text_is_diagnosed_without_replacing_native_structured_output(tmp_path):
    store = setup(tmp_path, designated=False)
    thread = start(store)
    model, calls = scripted(DRAFT, reply({"role": "assistant", "content": "PRIVATE prose"}), grader())
    await execute(store, model)
    detail = store.thread(OWNER, thread)
    log = detail["execution_log"][-1]["events"]
    _, rejected, accepted = [e["data"] for e in log if e["kind"] == "model_response"]
    assert rejected["grader_issue"] == "missing_call" and rejected["grader_call_count"] == 0
    assert rejected["round"] == 1 and "PRIVATE" not in str(detail)
    [grade] = [e["data"] for e in log if e["kind"] == "grader_evaluation"]
    assert grade["request_id"] == accepted["call_id"] and grade["result"] == "satisfied"
    assert len(calls) == 3 and "Call the GraderResponse tool" in str(calls[1]["messages"])
