import pytest
from fastapi.testclient import TestClient

from agentos.api import create_app
from agentos.store import Problem, Settings, Store


@pytest.fixture
def workspace(pg_dsn):
    store = Store(Settings(pg_dsn, password="test"))
    store.initialize()
    return store, {"id": "owner", "ws": "workspace"}


def test_partial_evidence_and_failure_are_published_once_by_the_current_lease(workspace):
    store, owner = workspace
    task = store.enqueue(owner, "Check the README and the weather", "mixed", agent="general")
    old = store.claim()
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until=0 WHERE id=%s", (old["id"],))
    current = store.claim()
    store.finish(old, "failed", "tool_failed", partial_text="stale evidence")
    partial = "Run make serve.\nhttps://github.com/example/service/blob/main/README.md"
    for _ in range(2):
        store.finish(current, "failed", "incomplete_tool_result", partial_text=partial)
    detail = Store(store.cfg).thread(owner, task["thread_id"])
    assert detail["status"] == "failed"
    assert [m["text"] for m in detail["messages"] if m["role"] == "assistant"] == [
        partial, "incomplete_tool_result"
    ]
    assert detail["execution_log"][-1]["error"] == "incomplete_tool_result"
    assert store.tasks(owner)[0]["preview"] == "incomplete_tool_result"


def test_accepted_interrupt_survives_restart_and_includes_only_new_inputs(workspace):
    store, owner = workspace
    task = store.enqueue(owner, "Weather?", "initial", agent="general")
    thread = task["thread_id"]
    first = store.claim()
    assert first["checkpoint_ref"] is None and first["interrupt_id"] is None
    assert [item["text"] for item in first["engine_inputs"]] == ["Weather?"]
    store.enqueue(owner, "Use Celsius", "during", thread=thread)
    checkpoint = {"lease": first["lease"], "checkpoint_id": "asked"}
    choices = ["Shanghai", "New York"]
    store.finish(first, "waiting", "Which city?", checkpoint_ref=checkpoint, interrupt_id="city",
                 question_options=choices)
    other = store.enqueue(owner, "Another task", "other", agent="general")
    independent = store.claim()
    assert independent["thread_id"] == other["thread_id"] and independent["checkpoint_ref"] is None
    store.finish(independent, "waiting", "When?", checkpoint_ref={"lease": independent["lease"]},
                 interrupt_id="date")

    restarted = Store(store.cfg)
    restarted.initialize()
    reopened = restarted.thread(owner, thread)
    question = reopened["question_id"]
    assert reopened["question_options"] == choices
    assert restarted.thread(owner, other["thread_id"])["question_options"] == []
    restarted.add_member("guest", "test")
    guest = restarted.login("guest", "test", None)[1]
    assert restarted.claim() is None
    with pytest.raises(Problem, match="not_found"):
        restarted.thread(guest, thread)
    with pytest.raises(Problem, match="not_found"):
        restarted.enqueue(guest, "Shanghai", "answer", thread=thread, question=question)
    restarted.invite(owner, thread, "guest")
    assert restarted.thread(guest, thread)["question_options"] == choices
    for _ in range(2):
        restarted.enqueue(guest, "Shanghai", "answer", thread=thread, question=question)
    assert restarted.thread(owner, thread)["question_options"] == []
    answer = restarted.claim()
    assert (answer["task"], answer["thread_id"], answer["agent_id"], answer["version"]) == (
        task["id"], thread, "general", 1,
    )
    assert answer["checkpoint_ref"] == checkpoint and answer["interrupt_id"] == "city"
    # Cross-author supplement ("Use Celsius" by owner) stays queued rather than merging into guest's answer run
    assert [(row["text"], row["question_id"]) for row in answer["engine_inputs"]] == [
        ("Shanghai", question)
    ]
    assert first["engine_inputs"][-1]["seq"] < answer["engine_inputs"][0]["seq"]
    restarted.enqueue(owner, "Give me tomorrow too", "more", thread=thread)
    completed = {"lease": answer["lease"], "checkpoint_id": "delivered"}
    restarted.finish(answer, "completed", "Shanghai weather", checkpoint_ref=completed)
    # Owner's deferred "Use Celsius" and "Give me tomorrow too" execute in FIFO order under owner's authority
    deferred = restarted.claim()
    assert deferred["author"] == "owner"
    assert deferred["checkpoint_ref"] == completed and deferred["interrupt_id"] is None
    assert [row["text"] for row in deferred["engine_inputs"]] == ["Use Celsius"]
    completed_2 = {"lease": deferred["lease"], "checkpoint_id": "delivered-2"}
    restarted.finish(deferred, "completed", "Using Celsius", checkpoint_ref=completed_2)
    followup = restarted.claim()
    assert followup["checkpoint_ref"] == completed_2 and followup["interrupt_id"] is None
    assert [row["text"] for row in followup["engine_inputs"]] == ["Give me tomorrow too"]
    restarted.finish(followup, "completed", "Tomorrow forecast", checkpoint_ref={"lease": followup["lease"], "checkpoint_id": "delivered-3"})

    # Same-author queued supplement DOES merge into same-author answer run
    same_task = restarted.enqueue(owner, "Book meeting", "same-init", agent="general")
    same_first = restarted.claim()
    restarted.enqueue(owner, "Morning preferred", "same-supp", thread=same_task["thread_id"])
    restarted.finish(
        same_first,
        "waiting",
        "Which day?",
        checkpoint_ref={"lease": same_first["lease"], "checkpoint_id": "same-cp"},
        interrupt_id="same-day",
    )
    same_qid = restarted.thread(owner, same_task["thread_id"])["question_id"]
    restarted.enqueue(owner, "Friday", "same-ans", thread=same_task["thread_id"], question=same_qid)
    same_ans = restarted.claim()
    assert [(row["text"], row["question_id"]) for row in same_ans["engine_inputs"]] == [
        ("Morning preferred", None), ("Friday", same_qid)
    ]
    assert restarted.thread(owner, other["thread_id"])["status"] == "waiting"
    messages = restarted.thread(owner, thread)["messages"]
    assert [m["text"] for m in messages].count("Shanghai") == 1
    assert [m["text"] for m in messages].count("Which city?") == 1


def test_only_winning_lease_publishes_checkpoint_and_completion(workspace):
    store, owner = workspace
    thread = store.enqueue(owner, "Weather", "first", agent="general")["thread_id"]
    stale = store.claim()
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until=0 WHERE id=%s", (stale["id"],))
    fresh = store.claim()
    store.finish(stale, "waiting", "Stale?", checkpoint_ref={"lease": stale["lease"]},
                 interrupt_id="stale", question_options=["stale choice"])
    assert store.thread(owner, thread)["question_id"] is None
    assert store.thread(owner, thread)["question_options"] == []
    accepted = {"lease": fresh["lease"]}
    store.finish(fresh, "waiting", "City?", checkpoint_ref=accepted, interrupt_id="valid")
    store.finish(stale, "completed", "Stale again", checkpoint_ref={"lease": stale["lease"]})
    store.finish(stale, "failed", "checkpoint_answer_missing")
    waiting = store.thread(owner, thread)
    assert [msg["text"] for msg in waiting["messages"]] == ["Weather", "City?"]
    store.enqueue(owner, "Shanghai", "answer", thread=thread, question=waiting["question_id"])
    answer = store.claim()
    assert answer["checkpoint_ref"] == accepted and answer["interrupt_id"] == "valid"
    store.finish(answer, "failed", "model_error")
    store.enqueue(owner, "Retry", "retry", thread=thread)
    retry = store.claim()
    assert retry["checkpoint_ref"] == accepted and retry["interrupt_id"] == "valid"
    assert [(i["text"], i["question_id"]) for i in retry["engine_inputs"]] == [
        ("Shanghai", waiting["question_id"]), ("Retry", None)
    ]


def test_question_options_are_suggestions_and_free_text_consumes_the_question(workspace):
    store, owner = workspace
    thread = store.enqueue(owner, "Where shall we meet?", "start", agent="general")["thread_id"]
    store.finish(store.claim(), "waiting", "Which city?", question_options=["Shanghai", "New York"])
    url = "/api/threads/" + thread
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as client:
        assert client.post("/api/login", json={"username": "owner", "password": "test"}).is_success
        before = client.get(url).json()
        assert before["question_options"] == ["Shanghai", "New York"]
        answer = {"text": "Paris", "question_id": before["question_id"], "request_id": "typed"}
        assert client.post(url + "/messages", json=answer).is_success
        assert client.post(url + "/messages", json=answer | {"request_id": "late"}).status_code == 409
        detail = client.get(url).json()
        assert detail["question_id"] is None and detail["question_options"] == []
        assert [msg["text"] for msg in detail["messages"]].count("Paris") == 1
