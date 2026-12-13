"""Provisioning a reusable configuration never launches the example request."""

import json

import pytest
from fastapi.testclient import TestClient

from agentos.api import create_app
from agentos.store import Settings, Store

URL = "/api/workflows/definitions"
HEADER = {"X-Workspace-Request": "1"}


def login(api, username="owner"):
    api.post("/api/login", json={"username": username, "password": "test-only"}).raise_for_status()


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    store = Store(Settings(tmp_path / "existing.sqlite3", password="test-only"))
    store.initialize()
    actor = {"id": "owner", "ws": "workspace"}
    reader = store.save_agent(
        actor, {"name": "Reader", "instructions": "Look for errors", "model": "", "tools": []}
    )["id"]
    definition = {
        "name": "code review",
        "description": "Check the supplied change.",
        "type": "review",
        "configuration": {
            "parallel": [
                {"agent_id": reader, "instructions": "Check the arithmetic"},
                {"agent_id": "general", "instructions": "Try zero"},
            ],
            "join": "all",
            "verify": {"agent_id": reader, "instructions": "Check both reports"},
        },
    }
    with TestClient(create_app(store), headers=HEADER) as client:
        login(client)
        yield store, client, definition


def test_import_once_reopen_and_run_only_on_explicit_submit(catalog):
    store, api, definition = catalog
    assert api.get(URL).json() == []
    saved = api.post(URL, json=definition)
    saved.raise_for_status()
    detail = saved.json()
    assert detail["configuration"] == definition["configuration"]
    assert detail["revision"] == 1
    assert api.post(URL, json=definition).json() == detail
    conflict = definition | {"name": "  ＣＯＤＥ   Review ", "description": "Different"}
    assert api.post(URL, json=conflict).status_code == 409
    store.initialize()
    with TestClient(create_app(Store(store.cfg)), headers=HEADER) as reopened:
        login(reopened)
        item, = reopened.get(URL).json()
        assert item == {k: v for k, v in detail.items() if k != "configuration"}
        assert item["name"] == "code review"
        assert item["required_inputs"] == ["text"]
        loaded = reopened.get(f"{URL}/{item['id']}").json()
        assert loaded == detail
        with store.connection() as db:
            for table in ("runs", "tasks", "messages", "model_calls"):
                assert not db.execute(f"SELECT 1 FROM {table}").fetchone()
        request = loaded["configuration"] | {"text": "Check 2 + 3", "request_id": "fresh"}
        reopened.post("/api/workflows/review", json=request).raise_for_status()
        runs = [store.claim(), store.claim()]
        assert [run["agent_id"] for run in runs] == [
            node["agent_id"] for node in definition["configuration"]["parallel"]
        ]
        assert store.claim() is None


def test_personal_requests_and_invalid_references_never_become_templates(catalog):
    store, api, definition = catalog
    with store.connection(True) as db:
        db.execute("INSERT INTO workspaces VALUES ('elsewhere')")
        db.execute("INSERT INTO agents VALUES ('outside','elsewhere','owner','Outside')")
        db.execute("INSERT INTO versions(agent,version,name,instructions,tools,model) "
                   "VALUES ('outside',1,'Outside','test','[]','')")
    for invalid in [
        {"text": "private example"}, {"request_id": "old"}, {"parallel": []},
        {"parallel": ["outside"]}, {"verify": "outside"}, {"verify": "missing"},
        {"verify": {"agent_id": "general", "token": "unexpected"}}, {"join": "any"},
        {"verification_criteria": "Show an example"}, {"verification_criteria": ""},
    ]:
        payload = definition | {"configuration": definition["configuration"] | invalid}
        assert api.post(URL, json=payload).status_code == 422
    for invalid in [{"name": "  "}, {"name": "/name"}, {"type": "missing"}, {"ws": "elsewhere"}]:
        assert api.post(URL, json=definition | invalid).status_code == 422
    assert api.get(URL).json() == []


def test_definition_visibility_and_repeated_slots(catalog):
    store, api, definition = catalog
    config = definition["configuration"] | {"parallel": ["general", "general"]}
    saved = api.post(URL, json=definition | {"configuration": config}).json()
    assert saved["configuration"]["parallel"] == [{"agent_id": "general", "instructions": ""}] * 2
    target = f"{URL}/{saved['id']}"
    assert api.get(URL + "?workspace_id=another").status_code == 403
    store.add_member("member", "test-only")
    with TestClient(create_app(store), headers=HEADER) as guest:
        assert guest.get(URL).status_code == 401
        login(guest, "member")
        summary, = guest.get(URL).json()
        assert set(summary) == {
            "id", "revision", "name", "description", "type", "active", "required_inputs"
        }
        assert guest.get(target).status_code == 403
        assert guest.post(URL, json=definition).status_code == 403
        with store.connection(True) as db:
            db.execute("INSERT INTO workspaces VALUES ('another')")
            db.execute("UPDATE users SET ws='another' WHERE username='member'")
        assert guest.get(URL).json() == []


def test_edit_rename_preserves_launch_and_resolves_new_assignment(catalog):
    store, api, definition = catalog
    saved = api.post(URL, json=definition).raise_for_status().json()
    key = saved["id"]
    path = f"{URL}/{key}"
    command = {"text": "/workflow code review original", "request_id": "original"}
    launch = api.post("/api/tasks", json=command).raise_for_status().json()
    changed = definition | {
        "name": "Release Check",
        "description": "Check the new request",
        "configuration": definition["configuration"] | {
            "parallel": [{"agent_id": "general", "instructions": "Check for errors"}],
            "verify": {"agent_id": "general", "instructions": "Confirm discrepancies"},
        },
        "revision": 1,
    }
    edit = api.put(path, json=changed).raise_for_status().json()
    assert edit == saved | changed | {"revision": 2}
    assert api.get(path).json() == edit
    assert api.put(path, json=changed).json() == {"error": "workflow_unavailable"}
    assert api.post(f"{path}/disable", json={"revision": 1}).status_code == 409
    assert api.post("/api/tasks", json=command).json()["workflow_launch"] == launch["workflow_launch"]
    stale = {"text": "next", "request_id": "next", "workflow": {"id": key, "revision": 1}}
    assert api.post("/api/tasks", json=stale).status_code == 409
    assert api.post("/api/tasks", json=command | {"request_id": "new"}).status_code == 422
    second = api.post("/api/tasks", json={
        "text": "/workflow Release Check next\n/verify Display the source", "request_id": "next",
    }).raise_for_status().json()
    assert second["workflow_launch"]["revision"] == 2
    assert second["workflow_launch"]["name"] == "Release Check"
    original = api.get("/api/threads/" + launch["thread_id"]).json()
    updated = api.get("/api/threads/" + second["thread_id"]).json()
    assert original["workflow_launch"] == launch["workflow_launch"]
    assert original["verification_criteria"] == ""
    assert api.get(path).json()["configuration"] == changed["configuration"]
    assert len(original["children"]) == 2
    assert len(updated["children"]) == 1
    assert updated["agent_id"] == "general"
    assert updated["workflow"]["instructions"] == {
        "parallel": ["Check for errors"], "verify": "Confirm discrepancies"
    }
    assert updated["verification_criteria"] == "Display the source"
    with store.connection() as db:
        assert [tuple(row) for row in db.execute(
            "SELECT revision,name,author FROM workflow_definition_revisions ORDER BY revision"
        )] == [(1, "code review", "owner"), (2, "Release Check", "owner")]


def test_replace_legacy_checks_without_rewriting_the_saved_revision(catalog):
    store, api, definition = catalog
    key = api.post(URL, json=definition).raise_for_status().json()["id"]
    path = f"{URL}/{key}"
    config = definition["configuration"]
    legacy = config | {"verification_criteria": "Historical checks"}
    encoded = json.dumps(legacy)
    with store.connection(True) as db:
        db.execute("UPDATE workflow_definition_revisions SET configuration=? WHERE definition=? AND revision=1",
                   (encoded, key))
    store.initialize()
    update = definition | {"revision": 1}
    assert api.put(path, json=update | {"configuration": legacy}).status_code == 422
    saved = api.put(path, json=update).raise_for_status().json()
    assert saved["revision"] == 2 and saved["configuration"] == config
    assert api.get(path).raise_for_status().json() == saved
    with store.connection() as db:
        old, new = db.execute("SELECT configuration FROM workflow_definition_revisions "
                              "WHERE definition=? ORDER BY revision", (key,)).fetchall()
        assert old[0] == encoded and json.loads(new[0]) == config
    request = {"text": "Check totals", "workflow": {"id": key, "revision": 2}, "request_id": "fresh"}
    task = api.post("/api/tasks", json=request).raise_for_status().json()
    assert api.get("/api/threads/" + task["thread_id"]).json()["verification_criteria"] == ""


def test_disable_reserves_name_and_retains_history_after_restart(catalog):
    store, api, definition = catalog
    saved = api.post(URL, json=definition).raise_for_status().json()
    key = saved["id"]
    path = f"{URL}/{key}"
    command = {"text": "inspect", "request_id": "one", "workflow": {"id": key, "revision": 1}}
    launch = api.post("/api/tasks", json=command).raise_for_status().json()
    result = api.post(path + "/disable", json={"revision": 1}).raise_for_status().json()
    assert result == {"id": key, "active": False, "revision": 2}
    store.initialize()
    with TestClient(create_app(Store(store.cfg)), headers=HEADER) as client:
        login(client)
        assert client.get(URL).json() == []
        assert client.get(path).status_code == 404
        assert client.post(path + "/disable", json={"revision": 2}).status_code == 409
        assert client.put(path, json=definition | {"revision": 2}).status_code == 409
        assert client.post(URL, json=definition).status_code == 409
        assert client.post("/api/tasks", json=command | {"request_id": "two"}).status_code == 409
        assert client.post("/api/tasks", json=command).json()["id"] == launch["id"]
        card, = client.get("/api/tasks").json()
        assert card["workflow_launch"] == launch["workflow_launch"]
    with store.connection() as db:
        assert db.execute("SELECT COUNT(*) FROM workflow_definition_revisions").fetchone()[0] == 2


def test_edit_validation_authority_and_name_conflicts(catalog):
    store, api, definition = catalog
    saved = api.post(URL, json=definition).raise_for_status().json()
    path = f"{URL}/{saved['id']}"
    other = api.post(URL, json=definition | {"name": "Other Task"}).raise_for_status().json()
    update = definition | {"revision": 1}
    for changes in [{"name": "  "}, {"name": "\u200b"}, {"name": "A/B"}, {"type": "missing"},
                    {"revision": True}, {"configuration": {"parallel": []}}, {"author": "member"},
                    {"configuration": definition["configuration"] | {"verification_criteria": "Check sums"}}]:
        assert api.put(path, json=update | changes).status_code == 422
    clash = update | {"name": "  Ｏｔｈｅｒ    TASK "}
    assert api.put(path, json=clash).json() == {"error": "workflow_name_taken"}
    api.post(f"{URL}/{other['id']}/disable", json={"revision": 1}).raise_for_status()
    assert api.put(path, json=clash).status_code == 409
    assert api.put(f"{URL}/unknown", json=update).status_code == 404
    assert api.post(f"{URL}/unknown/disable", json={"revision": 1}).status_code == 404
    store.add_member("member", "test-only")
    with TestClient(create_app(store), headers=HEADER) as guest:
        for status in [401, 403]:
            assert guest.put(path, json=update).status_code == status
            assert guest.post(path + "/disable", json={"revision": 1}).status_code == status
            if status == 401:
                login(guest, "member")
    assert api.get(path).json() == saved
    assert not api.get("/api/tasks").json()
