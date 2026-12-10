import pytest
from fastapi.testclient import TestClient

from agentos.api import create_app
from agentos.store import Settings, Store

pytestmark = pytest.mark.usefixtures("demo_tools")


def test_versioned_delegate_configuration_through_api(tmp_path):
    store = Store(Settings(tmp_path / "workspace.db", password="testing"))
    store.initialize()
    user = {"ws": "workspace", "id": "owner"}
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        assert api.post("/api/login", json={"username": "owner", "password": "testing"}).is_success
        definition = {"name": "Project", "instructions": "Coordinate.", "model": "", "tools": []}
        assert api.get("/api/agents").json()[0]["delegate_ids"] == []
        parent = api.post("/api/agents", json=definition).json()
        old = store.enqueue(user, "old", "old", agent=parent["id"])
        path = "/api/agents/" + parent["id"]
        selected = definition | {"delegate_ids": ["general"]}
        updated = api.put(path, json=selected).json()
        assert updated["version"] == 2 and updated["delegate_ids"] == ["general"]
        assert api.put(path, json=definition).json()["version"] == 2
        assert api.post("/api/agents", json=selected | {"name": "Project Two"}).is_success
        for invalid in ([parent["id"]], ["unknown"]):
            response = api.put(path, json=definition | {"delegate_ids": invalid})
            assert response.status_code == 422
        new = store.enqueue(user, "new", "new", agent=parent["id"])
        first = store.claim()
        assert first["task"] == old["id"] and store.delegate_candidates(first) == []
        store.finish(first, "completed", "ok")
        second = store.claim()
        assert second["task"] == new["id"]
        api.patch("/api/agents/general", json={"name": "Weather"})
        assert [(a["id"], a["name"]) for a in store.delegate_candidates(second)] == [
            ("general", "Weather")
        ]
        assert api.put(path, json=definition | {"delegate_ids": []}).json()["version"] == 3
        assert [a["id"] for a in store.delegate_candidates(second)] == ["general"]


@pytest.mark.parametrize("selection", [["external"], ["general", "external"]])
def test_disallow_cross_workspace_selection(tmp_path, selection):
    store = Store(Settings(tmp_path / "workspace.db", password="testing"))
    store.initialize()
    with store.connection(True) as db:
        db.execute("INSERT INTO workspaces VALUES ('elsewhere')")
        db.execute("INSERT INTO agents VALUES ('external','elsewhere','owner','External')")
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        api.post("/api/login", json={"username": "owner", "password": "testing"})
        res = api.post("/api/agents", json={
            "name": "Project", "instructions": "Help", "tools": [], "delegate_ids": selection
        })
        assert res.status_code == 422 and res.json()["error"] == "invalid_delegate"
