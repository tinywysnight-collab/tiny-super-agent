"""Exercise second grades with the installed rubric and a controlled provider."""

import json

import httpx
import pytest
from test_answer_verification import CHECKS, decisions, execute, setup
from test_deep_worker import instruction, reply
from test_native_revision import DRAFT, EXTRA, FIXED, grader, scripted, start
from test_verification_retry_stages import retry, retry_state
from test_workspace_delegation_graph import OWNER

from agentos.store import Store

pytestmark = pytest.mark.raw_requests
LABELS = [*CHECKS, "Task"]
LONG = [label + ": PRIVATE " + "Check the requested limit against every supplied value. " * 3
        for label in LABELS]
IDS = ["C1-Fulfillment", "C2-Evidence", "C3-Contradiction", "C4-Scope", "C5-Task"]


def name_schemas(call):
    tool = next(t["function"] for t in call["tools"] if t["function"]["name"] == "GraderResponse")
    items = tool["parameters"]["properties"]["criteria"]["items"]
    return [branch["properties"]["name"] for branch in items["oneOf"]]


@pytest.mark.parametrize("plan", [False, True])
async def test_native_recheck_uses_short_references_with_complete_definitions(tmp_path, plan):
    store = setup(tmp_path, designated=False)
    thread = start(store)
    first = LONG + (["Plan: Verify the limit"] if plan else [])
    references = IDS + (["C6-Plan"] if plan else [])
    todos = [{"content": "Verify the limit", "status": "in_progress"}]
    steps = [reply(instruction("write_todos", {"todos": todos}, "plan"))] if plan else []
    model, calls = scripted(*steps, DRAFT, grader(False, names=first), FIXED, grader(names=references))
    await execute(store, model)
    detail = store.thread(OWNER, thread)
    assert decisions(detail)[0]["status"] == "passed"
    assert detail["messages"][-1]["text"] == FIXED and len(calls) == len(steps) + 4
    assert "PRIVATE" not in json.dumps(detail)
    assert all("enum" not in field for field in name_schemas(calls[-3]))
    fields = name_schemas(calls[-1])
    assert len(fields) == 2 and all(field["enum"] == references for field in fields)
    payload = str(calls[-1]["messages"])
    assert "grader iteration 1" in payload and EXTRA in payload
    assert all(name in payload for name in first + references)
    evaluated = [e["data"] for e in detail["execution_log"][-1]["events"]
                 if e["kind"] == "grader_evaluation"]
    assert [event["round"] for event in evaluated] == [1, 2]
    assert evaluated[0]["criteria"][2]["passed"] is False
    assert [c["criterion"] for c in evaluated[1]["criteria"]] == LABELS + (["Plan"] if plan else [])


@pytest.mark.parametrize("bad,issue", [
    (IDS + ["Unknown"], "count"),
    ([IDS[1], IDS[0], *IDS[2:]], "order"),
    ([*IDS[:-1], IDS[0]], "duplicate"),
    ([*IDS[:-1], LONG[-1]], "mixed"),
    ([*IDS[:-1], "PRIVATE_OTHER"], "name"),
    (LABELS, "name"),
    ([*LONG[:-1], "Task: change the limit"], "name"),
])
async def test_mismatch_stays_private_and_preserves_original_recheck(tmp_path, bad, issue):
    store = setup(tmp_path, designated=False)
    thread = start(store)
    model, calls = scripted(DRAFT, grader(False, names=LONG), FIXED, grader(names=bad))
    await execute(store, model)
    detail = store.thread(OWNER, thread)
    result, = decisions(detail)
    assert result["grade_detail"] == "criteria_mismatch" and result["criteria_issue"] == issue
    assert len(calls) == 4 and detail["messages"][-1]["text"] == DRAFT
    assert "PRIVATE" not in json.dumps(detail) and FIXED not in str(detail)
    state = retry_state(store, {"id": detail["verification_retry"]["run_id"]})
    assert state["_rubric_criteria"] == LONG and state["correction"] == FIXED
    assert retry(store, thread) == "recheck"
    model, sent = scripted(grader(names=IDS))
    await execute(Store(store.cfg), model)
    detail = store.thread(OWNER, thread)
    assert len(sent) == 1 and all(name in str(sent[0]["messages"]) for name in LONG)
    assert decisions(detail)[0]["status"] == "passed" and detail["messages"][-1]["text"] == FIXED


@pytest.mark.parametrize("passed", [True, False])
async def test_restarted_worker_rechecks_saved_descriptions_only_once(tmp_path, passed):
    store = setup(tmp_path, designated=False)
    thread = start(store)
    model, _ = scripted(DRAFT, grader(False, names=LONG), FIXED, httpx.Response(503))
    await execute(store, model)
    assert retry(store, thread) == "recheck"
    model, calls = scripted(grader(passed, names=IDS))
    await execute(Store(store.cfg), model)
    detail = store.thread(OWNER, thread)
    result, = decisions(detail)
    assert len(calls) == 1 and FIXED in str(calls[0]) and "grader iteration 1" in str(calls[0])
    assert result["status"] == ("passed" if passed else "contradicted")
    assert detail["messages"][-1]["text"] == (FIXED if passed else DRAFT)
    assert not detail.get("verification_retry") and not result["revision_attempted"]


@pytest.mark.parametrize("stage", ["revision", "recheck"])
async def test_invalid_saved_checklist_cannot_send_or_publish(tmp_path, stage):
    store = setup(tmp_path, designated=False)
    thread = start(store)
    steps = [FIXED] if stage == "recheck" else []
    await execute(store, scripted(DRAFT, grader(False, names=LONG), *steps, httpx.Response(503))[0])
    assert retry(store, thread) == stage
    with store.connection(True) as db:
        db.execute("""UPDATE run_harness_policy
                      SET candidate=json_set(candidate,'$._resume._rubric_criteria[4]','Plan')
                      WHERE candidate IS NOT NULL""")
    model, calls = scripted(grader(names=IDS))
    await execute(Store(store.cfg), model)
    detail = store.thread(OWNER, thread)
    assert calls == [] and detail["messages"][-1]["text"] == DRAFT
    assert not detail.get("verification_retry")
    assert decisions(detail)[0]["criteria_issue"] == "saved"


async def test_native_undercoverage_retry_keeps_the_same_references(tmp_path):
    store = setup(tmp_path, designated=False)
    thread = start(store)
    model, calls = scripted(DRAFT, grader(False, names=LONG), FIXED,
                            grader(names=IDS[:-1]), grader(names=IDS[:-1]))
    await execute(store, model)
    detail = store.thread(OWNER, thread)
    assert len(calls) == 5 and decisions(detail)[0]["status"] == "unverified"
    assert detail["messages"][-1]["text"] == DRAFT
    for call in calls[-2:]:
        assert all(field["enum"] == IDS for field in name_schemas(call))
