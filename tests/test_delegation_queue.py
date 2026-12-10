from concurrent.futures import ThreadPoolExecutor

import pytest

from agentos.store import Problem, Settings, Store

pytestmark = pytest.mark.usefixtures("demo_tools")


@pytest.fixture
def queue(tmp_path):
    store = Store(Settings(tmp_path / "queue.db", password="test"))
    store.initialize()
    return store, {"id": "owner", "ws": "workspace"}


def project(queue):
    store, user = queue
    definition = {"name": "GitHub Agent", "instructions": "Read a README", "model": "", "tools": ["github_readme"]}
    github = store.save_agent(user, definition)["id"]
    parent = store.save_agent(user, {
        "name": "Project Agent", "instructions": "Organize the demo", "model": "",
        "tools": [], "delegate_ids": ["general", github],
    })["id"]
    task = store.enqueue(user, "README for pallets/flask and venue weather", "project", agent=parent)
    run = store.claim()
    assignments = [
        {"agent_id": "general", "brief": "Find the venue weather", "required_tools": []},
        {"agent_id": github, "brief": "Read the startup steps from pallets/flask", "required_tools": ["github_readme"]},
    ]
    return task, run, assignments


def dispatch(store, run, assignments):
    return store.delegate(
        run, assignments,
        checkpoint_ref={"checkpoint_id": "saved-graph", "lease": run["lease"]},
        interrupt_id="delegate-interrupt",
    )


def test_replayed_dispatch_and_interleaved_supplements(queue):
    store, user = queue
    task, run, assignments = project(queue)
    store.enqueue(user, "First supplement", "s1", thread=task["thread_id"])
    assert dispatch(store, run, assignments)
    assert not dispatch(store, run, assignments)
    store.enqueue(user, "Second supplement", "s2", thread=task["thread_id"])
    detail = store.thread(user, task["thread_id"])
    assert detail["status"] == "awaiting_children" and detail["question_id"] is None
    reopened = Store(store.cfg)
    reopened.initialize()
    weather = reopened.claim()
    assert weather["repository_history"] == [{"role": "user", "text": run["input"]}]
    reopened.finish(weather, "waiting", "Which city?")
    github = reopened.claim()
    assert github["agent_id"] == assignments[1]["agent_id"]
    reopened.tool_call(github, "github_readme", {"repo": "pallets/flask"},
                       {"source": "source-url", "text": "README excerpt"}, "completed", "model", "read")
    reopened.finish(github, "completed", "Verified README")
    assert reopened.claim() is None
    detail = reopened.thread(user, weather["thread_id"])
    reopened.enqueue(user, "上海", "answer", thread=weather["thread_id"], question=detail["question_id"])
    answer = reopened.claim()
    assert answer["agent_id"] == "general"
    assert answer["repository_history"][-1] == {"role": "user", "text": "上海"}
    reopened.finish(answer, "completed", "Weather result")
    synthesis = reopened.claim()
    assert synthesis["task"] == task["id"] and synthesis["interrupt_id"] == "delegate-interrupt"
    assert synthesis["engine_inputs"] == [] and synthesis["input"] == run["input"]
    assert [row["answer"] for row in synthesis["delegation_results"]] == ["Weather result", "Verified README"]
    assert synthesis["delegation_results"][1]["evidence"][0]["result"]["source"] == "source-url"
    reopened.finish(synthesis, "completed", "One summary", checkpoint_ref={"checkpoint_id": "summary"})
    first = reopened.claim()
    assert first["input"] == "First supplement" and first["delegation_results"] is None
    assert first["engine_inputs"][0]["text"] == "First supplement"
    reopened.finish(first, "completed", "First response", checkpoint_ref={"checkpoint_id": "first"})
    second = reopened.claim()
    assert second["input"] == "Second supplement"
    assert [i["text"] for i in second["engine_inputs"]] == ["Second supplement"]
    reopened.finish(second, "completed", "Second response")
    assert reopened.claim() is None


def test_atomic_validation_and_last_child_wakes_parent_once(queue):
    store, user = queue
    task, run, assignments = project(queue)
    bad = assignments + [{"agent_id": "not-permitted", "brief": "Invalid", "required_tools": []}]
    with pytest.raises(Problem, match="invalid_delegation"):
        dispatch(store, run, bad)
    with store.connection() as db:
        assert db.execute("SELECT count(*) FROM tasks").fetchone()[0] == 1
    assert dispatch(store, run, assignments)
    children = [store.claim(), store.claim()]
    assert not store.claim()
    with ThreadPoolExecutor() as pool:
        futures = [pool.submit(store.finish, children[0], "failed", "tool_failed", partial_text="Verified part"),
                   pool.submit(store.finish, children[1], "completed", "Other result")]
        for future in futures:
            future.result()
    store.finish(children[0], "completed", "Late result")
    synthesis = store.claim()
    assert synthesis["task"] == task["id"] and store.claim() is None
    outcomes = synthesis["delegation_results"]
    assert outcomes[0]["status"] == "failed" and outcomes[0]["error"] == "tool_failed"
    assert outcomes[0]["answer"] == "Verified part" and outcomes[1]["answer"] == "Other result"
    with pytest.raises(Problem, match="invalid_delegation"):
        dispatch(store, synthesis, assignments)
    store.finish(synthesis, "failed", "incomplete_tool_result", partial_text="One summary")
    assert store.claim() is None
    with store.connection() as db:
        assert db.execute("SELECT COUNT(*) FROM runs WHERE task=?", (task["id"],)).fetchone()[0] == 2
    store.enqueue(user, "Continue the conversation", "again", thread=task["thread_id"])
    next_run = store.claim()
    assert next_run["interrupt_id"] is None and next_run["checkpoint_ref"] is not None


def test_expired_child_exhaustion_wakes_parent(queue):
    store, _ = queue
    _, run, assignments = project(queue)
    assert dispatch(store, run, assignments[:1])
    for _ in range(3):
        child = store.claim()
        with store.connection(True) as db:
            db.execute("UPDATE runs SET lease_until=0 WHERE id=?", (child["id"],))
    synthesis = store.claim()
    assert synthesis["delegation_results"][0]["error"] == "run_attempts_exhausted"
    assert store.claim() is None


def test_upgrade_keeps_existing_standalone_task(queue):
    store, user = queue
    standalone = store.enqueue(user, "An existing turn", "old", agent="general")
    run = store.claim()
    store.finish(run, "completed", "Earlier answer")
    with store.connection(True) as db:
        db.executescript("""
            DROP VIEW effective_task_members;
            DROP VIEW delegation_links;
            DROP TABLE delegated_tasks;
            DROP TABLE delegation_batches;
            DROP TABLE version_delegates;""")
    store.initialize()
    restored = store.thread(user, standalone["thread_id"])
    assert [m["text"] for m in restored["messages"]] == ["An existing turn", "Earlier answer"]
    assert [t["id"] for t in store.tasks(user)] == [standalone["id"]]


def test_child_assignment_author_and_terminal_detail(queue):
    store, user = queue
    parent, run, assignments = project(queue)
    assert dispatch(store, run, assignments)
    weather = store.claim()
    detail = store.thread(user, weather["thread_id"])
    first = detail["messages"][0]
    assert first["author_name"] == "Project Agent" and first["author_agent_id"] == parent["agent_id"]
    assert first["author_id"] is None and not detail["assignment_closed"]
    store.finish(weather, "waiting", "Which city?")
    readme = store.claim()
    waiting = store.thread(user, weather["thread_id"])
    args = {"thread": weather["thread_id"], "question": waiting["question_id"]}
    sent = store.enqueue(user, "上海", "answer", **args)
    resumed = store.claim()
    store.finish(resumed, "completed", "Verified weather")
    closed = store.thread(user, weather["thread_id"])
    assert closed["assignment_closed"] and closed["parent_thread_id"] == parent["thread_id"]
    assert closed["messages"][-2]["author_id"] == "owner"
    assert store.enqueue(user, "上海", "answer", **args)["id"] == sent["id"]
    with pytest.raises(Problem, match="child_completed"):
        store.enqueue(user, "An unrelated question", "late", thread=weather["thread_id"])
    assert store.claim() is None
    # New work belongs to the root. A completed child keeps the result its
    # parent is about to summarize even while another assignment is running.
    store.enqueue(user, "An unrelated question", "late", thread=parent["thread_id"])
    store.finish(readme, "completed", "Verified README")
    synthesis = store.claim()
    assert [item["answer"] for item in synthesis["delegation_results"]] == [
        "Verified weather", "Verified README",
    ]
