import json

import pytest
from fastapi.testclient import TestClient
from test_answer_verification import decisions, execute
from test_native_revision import DRAFT, grader, scripted

from agentos.api import create_app
from agentos.pr_tracking import track
from agentos.store import Problem, Settings, Store

OWNER = {"id": "owner", "ws": "workspace"}
REQUEST = {"text": "Check the supplied patch.", "request_id": "launch"}
TASK = "/api/tasks"
REVIEW = "/api/workflows/review"
PLAN = {"parallel": ["general", "general"], "verify": "general", "join": "all"}
CRITERIA = "Cite a counterexample for each disputed claim."


@pytest.fixture
def setup(tmp_path):
    store = Store(Settings(tmp_path / "test.db", password="testing", native_harness=True))
    store.initialize()
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        api.post("/api/login", json={"username": "owner", "password": "testing"}).raise_for_status()
        yield store, api


@pytest.mark.parametrize(("url", "fields"), [(TASK, {"agent_id": "general"}), (REVIEW, PLAN)])
def test_validation_normalization_and_request_replay(setup, url, fields):
    store, api = setup
    body = REQUEST | fields
    for invalid in (None, 12, "", CRITERIA, "x" * 1001):
        assert api.post(url, json=body | {"verification_criteria": invalid}).status_code == 422
    assert not store.tasks(OWNER)

    criteria = "验" * 1000
    created = api.post(url, json=body | {"text": body["text"] + "\n/verify   " + criteria + "\n"})
    created.raise_for_status()
    thread = created.json()["thread_id"]
    replay = api.post(url, json=body | {"text": "/verify " + criteria + "\n" + body["text"]})
    assert replay.json()["thread_id"] == thread
    for changed in ({}, {"text": body["text"] + "\n/verify " + CRITERIA}):
        assert api.post(url, json=body | changed).status_code == 409
    assert api.get("/api/threads/" + thread).json()["verification_criteria"] == criteria
    assert len(store.tasks(OWNER)) == 1


@pytest.mark.parametrize(("url", "fields"), [(TASK, {"agent_id": "general"}), (REVIEW, PLAN)])
def test_plain_launch_replays_and_stores_no_criteria(setup, url, fields):
    store, api = setup
    body = REQUEST | fields
    thread = api.post(url, json=body).json()["thread_id"]
    assert api.post(url, json=body).json()["thread_id"] == thread
    changed = body | {"text": body["text"] + "\n/verify " + CRITERIA}
    assert api.post(url, json=changed).status_code == 409
    assert api.get("/api/threads/" + thread).json()["verification_criteria"] == ""
    with store.connection() as db:
        assert not db.execute("SELECT 1 FROM task_verification_criteria").fetchone()


@pytest.mark.parametrize("invalid", [None, "x" * 1001])
def test_invalid_direct_submission_rolls_back(setup, invalid):
    store, _ = setup
    with pytest.raises(Problem) as error:
        store.enqueue(OWNER, "Check", "direct", agent="general", verification_criteria=invalid)
    assert error.value.status == 422
    assert not store.tasks(OWNER)


@pytest.mark.parametrize(("text", "error"), [
    ("Check\n/verify\t", "invalid_verification_criteria"),
    ("/verify first\nCheck\n/verify second", "invalid_verification_criteria"),
    ("/verify Check only", "verification_task_required"),
    ("Check\n/verify " + "X" * 1001, "invalid_verification_criteria"),
    ("Q" * 10001 + "\n/verify valid", "task_text_too_long"),
])
def test_invalid_command_never_enqueues(setup, text, error):
    store, api = setup
    for endpoint, fields in [(TASK, {"agent_id": "general"}), (REVIEW, PLAN)]:
        response = api.post(endpoint, json=REQUEST | fields | {"text": text})
        assert response.status_code == 422 and response.json() == {"error": error}
    assert not store.tasks(OWNER)


def test_separate_maximum_lengths(setup):
    store, api = setup
    body, criteria = "Q" * 10000, "验" * 1000
    text = body + "\r\n/verify " + criteria
    api.post(TASK, json=REQUEST | {"text": text, "agent_id": "general"}).raise_for_status()
    run = store.claim()
    assert run["history"][0]["text"] == body and run["verification_criteria"] == criteria


def test_examples_quotes_paths_and_inline_mentions_remain_literal(setup):
    store, api = setup
    literal = (
        "Show /verify help.\n/verify/data\n> /verify quoted\n    /verify indented\n"
        "````example\n```\n/verify code\n````\n~~~\n/verify example\n~~~~~\n"
        "\\/verify escaped"
    )
    api.post(TASK, json=REQUEST | {"text": literal, "agent_id": "general"}).raise_for_status()
    run = store.claim()
    assert run["history"][0]["text"] == literal and not run.get("verification_criteria")


@pytest.mark.raw_requests
async def test_command_is_metadata_only_and_activates_native_grading(setup):
    store, api = setup
    text = "Give a number.\r\n  /VERIFY\t" + CRITERIA + "   \r\nUse JSON."
    result = api.post(TASK, json=REQUEST | {"text": text, "agent_id": "general"})
    thread = result.raise_for_status().json()["thread_id"]
    model, calls = scripted(DRAFT, grader())
    await execute(store, model)
    detail = api.get("/api/threads/" + thread).json()
    assert detail["messages"][0]["text"] == "Give a number.\r\nUse JSON."
    assert detail["verification_criteria"] == CRITERIA
    assert len(calls) == 2 and CRITERIA not in json.dumps(calls[0])
    assert CRITERIA in json.dumps(calls[1])
    [decision] = decisions(detail)
    assert decision["trigger"] == "criteria" and decision["status"] == "passed"
    store.add_member("outside", "testing")
    api.post("/api/login", json={"username": "outside", "password": "testing"}).raise_for_status()
    assert api.get("/api/threads/" + thread).status_code == 404


def resume(store, run, request_id):
    store.finish(
        run, "waiting", "Which revision?", checkpoint_ref={"id": run["id"]}, interrupt_id="clarify"
    )
    thread = run["thread_id"]
    question = store.thread(OWNER, thread)["question_id"]
    assert question
    for _ in range(2):
        store.enqueue(OWNER, "Revision B", request_id, thread=thread, question=question)
    return store.claim()


def test_ordinary_criteria_survive_reclaim_question_and_later_turns(setup):
    store, api = setup
    body = REQUEST | {"agent_id": "general", "text": REQUEST["text"] + "\n/verify " + CRITERIA}
    task = api.post(TASK, json=body).raise_for_status().json()
    run = store.claim()
    assert run["verification_criteria"] == CRITERIA
    assert run["history"] == [{"role": "user", "text": REQUEST["text"]}]
    assert CRITERIA not in run["instructions"]
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until=0 WHERE id=?", (run["id"],))
    reopened = Store(store.cfg)
    reclaimed = reopened.claim()
    assert reclaimed["id"] == run["id"] and reclaimed["verification_criteria"] == CRITERIA
    answer = resume(reopened, reclaimed, "answer")
    assert answer["verification_criteria"] == CRITERIA
    reopened.finish(answer, "completed", "Reviewed.")

    thread = task["thread_id"]
    reply = {"request_id": "later", "text": "Explain the result.\n/verify Do not replace."}
    endpoint = "/api/threads/" + thread + "/messages"
    assert api.post(endpoint, json=reply | {"verification_criteria": "replace"}).status_code == 422
    api.post(endpoint, json=reply).raise_for_status()
    later = reopened.claim()
    assert later["verification_criteria"] == CRITERIA
    assert later["history"][-1]["text"] == reply["text"]


def test_workflow_criteria_are_shared_by_review_stages_only(setup):
    store, api = setup
    body = REQUEST | PLAN | {"text": REQUEST["text"] + "\n/verify " + CRITERIA}
    response = api.post(REVIEW, json=body)
    response.raise_for_status()
    thread = response.json()["thread_id"]
    first, second = store.claim(), store.claim()
    for reviewer in (first, second):
        assert (
            reviewer["review_stage"] == "review" and reviewer["verification_criteria"] == CRITERIA
        )
        assert reviewer["history"] == [{"role": "user", "text": REQUEST["text"]}]
        assert CRITERIA not in reviewer["instructions"]
        assert store.thread(OWNER, reviewer["thread_id"])["verification_criteria"] == CRITERIA
    store.finish(first, "completed", "First report.")
    answer = resume(store, second, "reviewer-answer")
    assert answer["review_stage"] == "review" and answer["verification_criteria"] == CRITERIA
    store.finish(answer, "completed", "Second report.")
    verifier = store.claim()
    assert verifier["review_stage"] == "verify" and verifier["verification_criteria"] == CRITERIA
    assert CRITERIA not in verifier["instructions"]
    verified = resume(store, verifier, "verifier-answer")
    assert verified["review_stage"] == "verify" and verified["verification_criteria"] == CRITERIA
    store.finish(verified, "completed", "Verified.")
    store.enqueue(OWNER, "An unrelated question", "later", thread=thread)
    later = store.claim()
    assert not later.get("review_stage") and not later.get("verification_criteria")
    assert store.thread(OWNER, thread)["verification_criteria"] == CRITERIA
    store.add_member("outside", "testing")
    api.post("/api/login", json={"username": "outside", "password": "testing"}).raise_for_status()
    for key in (thread, first["thread_id"]):
        assert api.get("/api/threads/" + key).status_code == 404


def test_tracked_pr_reuse_cannot_replace_task_criteria(setup):
    store, api = setup
    url = "https://github.com/example/project/pull/17"
    body = {"agent_id": "general", "text": "Track " + url, "request_id": "track"}
    original = api.post(TASK, json=body | {"text": body["text"] + "\n/verify " + CRITERIA}).json()
    run = store.claim()
    track(store, run, url)
    store.finish(run, "completed", "Tracking.")
    reply = body | {"request_id": "follow-up", "text": "Check " + url}
    assert api.post(TASK, json=reply | {"text": reply["text"] + "\n/verify new"}).status_code == 409
    assert store.claim() is None
    assert api.post(TASK, json=reply).json()["thread_id"] == original["thread_id"]
    assert store.claim()["verification_criteria"] == CRITERIA


def test_ordinary_delegation_keeps_criteria_on_parent_only(setup):
    store, _ = setup
    parent = store.save_agent(
        OWNER,
        {
            "name": "Coordinator",
            "instructions": "Combine results.",
            "model": "",
            "tools": [],
            "delegate_ids": ["general"],
        },
    )
    store.enqueue(OWNER, "Summarize", "start", agent=parent["id"], verification_criteria=CRITERIA)
    assignments = [
        {"agent_id": "general", "brief": text, "required_tools": []}
        for text in ("Read part A.", "Read part B.")
    ]
    assert store.delegate(
        store.claim(), assignments, checkpoint_ref={"id": "dispatch"}, interrupt_id="delegate"
    )
    for _ in assignments:
        child = store.claim()
        assert not child.get("verification_criteria")
        assert store.thread(OWNER, child["thread_id"])["verification_criteria"] == ""
        store.finish(child, "completed", "Summary.")
    assert store.claim()["verification_criteria"] == CRITERIA
