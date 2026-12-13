"""Exercise the Conductor's named task entry point without live services."""

from concurrent.futures import ThreadPoolExecutor

import pytest
import test_workflow_definitions as definitions
from fastapi.testclient import TestClient

from agentos.api import create_app

catalog = definitions.catalog
TASKS = "/api/tasks"
PAYLOAD = "Check https://github.com/example/demo/pull/2\n  Keep @Reader and /workflow X intact."


def provision(api, definition):
    saved = api.post(definitions.URL, json=definition).raise_for_status().json()
    return {"id": saved["id"], "revision": 1}


@pytest.mark.parametrize("prefix,method", [
    ("", "picker"),
    ("/workflow code review ", "command"),
    ("/WORKFLOW code review ", "command"),
    ("/ workflow CODE   Ｒｅｖｉｅｗ\n", "command"),
    ('/workflow "code review" ', "command"),
    ("Use the code review workflow to ", "instruction"),
    ('Use workflow "code review" to ', "instruction"),
    ("使用 code review 工作流来", "instruction"),
    ("请使用 code review workflow ", "instruction"),
    ("用 code review workflow，", "instruction"),
])
def test_conductor_launch(catalog, prefix, method):
    store, api, definition = catalog
    selector = provision(api, definition)
    criteria = "Show an example."
    command = prefix + PAYLOAD
    body = {"text": f"/verify {criteria}\n{command}", "request_id": "one"}
    if not prefix:
        body["workflow"] = selector
    task = api.post(TASKS, json=body).raise_for_status().json()
    assert task["workflow_launch"] == selector | {"name": "code review", "method": method}
    assert api.get("/api/tools").json()["workflow_routing"]
    card, = api.get(TASKS).json()
    assert card["prompt"] == command
    assert not card["routing"]
    thread = api.get("/api/threads/" + task["thread_id"]).json()
    assert thread["messages"][0]["text"] == command
    assert card["workflow_launch"] == thread["workflow_launch"] == task["workflow_launch"]
    assert thread["verification_criteria"] == criteria
    assert api.get(f"{definitions.URL}/{selector['id']}").json()["configuration"] == definition["configuration"]
    for i, slot in enumerate(definition["configuration"]["parallel"]):
        run = store.claim()
        assert run["agent_id"] == slot["agent_id"] and run["review_instructions"] == slot["instructions"]
        assert run["history"] == [{"role": "user", "text": PAYLOAD}]
        assert run["verification_criteria"] == criteria
        store.finish(run, "completed", f"Report {i}")
    verifier = store.claim()
    assert verifier["thread_id"] == thread["thread_id"] and verifier["verification_criteria"] == criteria
    assert verifier["history"][0] == {"role": "user", "text": PAYLOAD}
    assert not store.claim()
    with store.connection() as db:
        assert not db.execute("SELECT 1 FROM model_calls").fetchone()
        assert not db.execute("SELECT 1 FROM pending_routes").fetchone()


def test_bad_workflow_does_not_fall_through(catalog):
    _, api, definition = catalog
    selector = provision(api, definition)
    provision(api, definition | {"name": "code"})
    request = {"workflow": selector, "text": PAYLOAD}
    retired = request | {"request_id": "bad", "verification_criteria": ""}
    assert api.post(TASKS, json=retired).status_code == 422
    for payload, error in [
        ({"text": "/workflow"}, "workflow_required"),
        ({"text": "/workflow missing x"}, "workflow_required"),
        ({"text": '/workflow "code review'}, "workflow_required"),
        ({"text": "/workflow code review x"}, "workflow_ambiguous"),
        ({"text": '/workflow "code review"'}, "workflow_input_required"),
        ({"text": "Use the code review workflow"}, "workflow_input_required"),
        (request | {"workflow": selector | {"revision": 2}}, "workflow_unavailable"),
        (request | {"workflow": selector | {"id": "missing"}}, "workflow_unavailable"),
        (request | {"agent_id": "general"}, "workflow_conflict"),
        (request | {"reasoning_effort": "low"}, "workflow_unsupported_options"),
        (request | {"text": PAYLOAD + "\n/verify Check totals", "reasoning_effort": "low"},
         "workflow_unsupported_options"),
    ]:
        assert api.post(TASKS, json=payload | {"request_id": "bad"}).json() == {"error": error}
    assert not api.get(TASKS).json()
    body = {"request_id": "good", "text": '/workflow "code review" input'}
    assert api.post(TASKS, json=body).json()["workflow_launch"]["id"] == selector["id"]


@pytest.mark.parametrize("picker", [True, False])
def test_duplicate_concurrent_and_revoked(catalog, picker):
    store, api, definition = catalog
    target = provision(api, definition)
    body = {"request_id": "x", "text": "/workflow code review this"}
    if picker:
        body |= {"workflow": target, "text": "this"}
    clean = body["text"]
    body["text"] = clean + "\n/verify Check totals"
    with ThreadPoolExecutor(max_workers=2) as pool:
        one, two = pool.map(lambda _: api.post(TASKS, json=body).raise_for_status().json(), range(2))
    assert one["id"] == two["id"]
    with store.connection(True) as db:
        assert db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 3
        db.execute("UPDATE workflow_definitions SET active=0")
    assert api.post(TASKS, json=body).json()["workflow_launch"] == one["workflow_launch"]
    for change in [{"text": clean}, {"text": clean + "\n/verify Check dates"},
                   {"text": "other"}, {"workflow": target | {"revision": 2}},
                   {"agent_id": "general"}, {"reasoning_effort": "low"}]:
        assert api.post(TASKS, json=body | change).status_code == 409
    manual = definition["configuration"] | {"text": "this", "request_id": "x"}
    assert api.post("/api/workflows/review", json=manual).status_code == 409
    with store.connection(True) as db:
        db.execute("DELETE FROM task_members WHERE task=?", (one["id"],))
    assert api.post(TASKS, json=body).status_code == 404


def test_ordinary_explicit_and_reply_bypass(catalog):
    _, api, definition = catalog
    provision(api, definition)
    for text in ["/workflows", "/workflow/data", "/code review x", "Explain /workflow code review"]:
        task = api.post(TASKS, json={"request_id": text, "text": text}).raise_for_status().json()
        assert not task.get("workflow_launch")
    direct = {"agent_id": "general", "text": "/workflow code review x", "request_id": "direct"}
    t = api.post(TASKS, json=direct).raise_for_status().json()
    assert not t.get("workflow_launch")
    replay = {"text": direct["text"], "request_id": "next"}
    api.post(f"/api/threads/{t['thread_id']}/messages", json=replay).raise_for_status()
    assert len(api.get(TASKS).json()) == 5


def test_member_and_outside_workspace(catalog):
    store, api, definition = catalog
    target = provision(api, definition)
    store.add_member("member", "test-only")
    with TestClient(create_app(store), headers=definitions.HEADER) as member:
        definitions.login(member, "member")
        request = {"text": "input", "workflow": target, "request_id": "one"}
        fresh = member.post(TASKS, json=request).raise_for_status().json()
        assert fresh["owner"] != "owner"
        assert not api.get(TASKS).json()
        with store.connection(True) as db:
            db.execute("INSERT INTO workspaces VALUES ('another')")
            db.execute("UPDATE users SET ws='another' WHERE username='member'")
        assert member.post(TASKS, json=request | {"request_id": "two"}).status_code == 409


def test_named_launch_precedes_reuse_of_a_tracked_source(catalog):
    store, api, definition = catalog
    provision(api, definition)
    link = "https://github.com/example/demo/pull/2"
    initial = {"request_id": "first", "text": link, "agent_id": "general"}
    original = api.post(TASKS, json=initial).raise_for_status().json()
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO pr_tracks
               (ws,router,task,source_run,publisher,sync_owner,repo,number,interval_minutes,next_due)
               SELECT ws,'main',task,id,author,author,'example/demo',2,1,1 FROM runs
               WHERE task=?""",
            (original["id"],),
        )
    command = {"request_id": "new", "text": "/workflow code review " + PAYLOAD}
    launch = api.post(TASKS, json=command).raise_for_status().json()
    assert launch["thread_id"] != original["thread_id"]
    follow = api.post(TASKS, json={"request_id": "follow", "text": link}).raise_for_status().json()
    assert follow["thread_id"] == original["thread_id"]
    assert len(api.get(TASKS).json()) == 2


def test_error_after_dispatch_rolls_back_every_assignment(catalog, monkeypatch):
    from agentos import review_workflow
    from agentos.store import Problem

    store, api, definition = catalog
    provision(api, definition)
    dispatch = review_workflow.dispatch

    def fail(*args):
        dispatch(*args)
        raise Problem(409, "conflict")

    monkeypatch.setattr(review_workflow, "dispatch", fail)
    command = {"request_id": "atomic", "text": "/workflow code review input"}
    assert api.post(TASKS, json=command).status_code == 409
    with store.connection() as db:
        for table in ("runs", "tasks", "messages", "run_events", "workflow_launches",
                      "delegated_tasks", "review_workflows", "review_node_instructions"):
            assert not db.execute("SELECT 1 FROM " + table).fetchone()
    monkeypatch.setattr(review_workflow, "dispatch", dispatch)
    api.post(TASKS, json=command).raise_for_status()


def test_registered_handler_without_stages_or_another_candidate(tmp_path, monkeypatch):
    from agentos.store import Problem, Settings, Store
    from agentos.workflow_routing import Assignment, Handler

    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    store = Store(Settings(tmp_path / "solo.db", password="test-only"))
    store.initialize()

    def prepare(config, text):
        if not all(word.split()[-1].isdigit() for word in text.split(",") if word.strip()):
            raise Problem(422, "invalid_counts")
        return Assignment(config["counter"])

    registry = {"count": Handler(lambda data: (data, {data["counter"]}), prepare)}
    definition = {"name": "Inventory Total", "description": "Count supplied items",
                  "type": "count", "configuration": {"counter": "general"}}
    with TestClient(create_app(store, workflow_handlers=registry), headers=definitions.HEADER) as api:
        definitions.login(api)
        provision(api, definition)
        command = {"request_id": "x", "text": "/workflow Inventory Total red many"}
        assert api.post(TASKS, json=command).json() == {"error": "invalid_counts"}
        assert store.claim() is None
        command["text"] = "/workflow Inventory Total red 3, blue 4"
        launch = api.post(TASKS, json=command).raise_for_status().json()
        run = store.claim()
        assert run["task"] == launch["id"] and run["agent_id"] == "general"
        assert run["history"] == [{"role": "user", "text": "red 3, blue 4"}]
        assert not run.get("route_prompt")
        assert store.claim() is None


def test_member_eligibility_rechecked_for_saved_and_typed_launches(catalog):
    from agentos.api import prepare_review, review_configuration
    from agentos.workflow_routing import Handler

    store, admin, definition = catalog
    store.add_member("member", "test-only")
    selector = provision(admin, definition)
    allowed = {"member"}

    def eligible(db, user, configuration):
        assert configuration["join"] == "all"
        return user["username"] in allowed

    handlers = {"review": Handler(review_configuration, prepare_review, eligible=eligible)}
    with TestClient(create_app(store, workflow_handlers=handlers), headers=definitions.HEADER) as api:
        definitions.login(api, "member")
        assert api.get(definitions.URL).json()[0]["id"] == selector["id"]
        allowed.clear()
        assert api.get(definitions.URL).json() == []
        body = {"text": "Run", "request_id": "scoped", "workflow": selector}
        assert api.post(TASKS, json=body).status_code == 409
        assert api.post(TASKS, json={"text": "/workflow code review Run", "request_id": "typed"}).status_code == 422
        assert not api.get(TASKS).json() and store.claim() is None
        allowed.add("member")
        handler = handlers.pop("review")
        assert api.get(definitions.URL).json() == []
        assert api.post(TASKS, json=body).status_code == 409
        handlers["review"] = handler
        accepted = api.post(TASKS, json=body).raise_for_status().json()
        allowed.clear()
        assert api.post(TASKS, json=body).json()["thread_id"] == accepted["thread_id"]
