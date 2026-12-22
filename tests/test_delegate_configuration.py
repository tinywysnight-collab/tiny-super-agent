"""Complete retirement of workspace specialist runtime while keeping historical schema non-destructive."""

import pytest
from fastapi.testclient import TestClient

from agentos import deep_graph
from agentos.api import create_app
from agentos.store import Settings, Store

pytestmark = pytest.mark.usefixtures("demo_tools")


def test_retired_delegate_configuration_and_runtime_specialist_removal(pg_dsn):
    assert not hasattr(deep_graph, "SpecialistDefinition")
    assert not hasattr(deep_graph, "specialist_subagent_names")
    assert not hasattr(Store, "delegate_candidates")

    store = Store(Settings(pg_dsn, password="testing"))
    store.initialize()
    store.add_member("reader", "testing")
    user = {"ws": "workspace", "id": "owner"}
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
        assert api.post("/api/login", json={"username": "owner", "password": "testing"}).is_success
        definition = {"name": "Project", "instructions": "Coordinate.", "model": "", "tools": []}
        parent = api.post("/api/agents", json=definition).json()
        assert "delegate_ids" not in parent
        path = "/api/agents/" + parent["id"]
        old = store.enqueue(user, "old", "old", agent=parent["id"])
        with store.connection(True) as db:
            db.execute("INSERT INTO version_delegates VALUES (%s,1,'general')", (parent["id"],))
            db.execute(
                """INSERT INTO task_delegate_versions(task,parent_agent,delegate,version,subagent_name)
                   VALUES (%s,%s,'general',1,'general')""",
                (old["id"], parent["id"]),
            )
        store.initialize()
        before = api.get("/api/agents").json()
        assert all("delegate_ids" not in row for row in before)
        for invalid in (["general"], ["external"], [None], None, {}, "", 0):
            for submit, url, name in (
                (api.post, "/api/agents", "Other"),
                (api.put, path, "Edited"),
            ):
                response = submit(url, json=definition | {"name": name, "delegate_ids": invalid})
                assert response.status_code == 422
                if isinstance(invalid, list):
                    assert response.json()["error"] == "specialist_configuration_removed"
        assert api.get("/api/agents").json() == before
        new = store.enqueue(user, "new", "new", agent=parent["id"])
        updated = api.put(
            path, json=definition | {"instructions": "Edit.", "delegate_ids": []}
        ).json()
        assert "delegate_ids" not in updated and updated["version"] == 2
        created = api.post("/api/agents", json=definition | {"name": "Other", "delegate_ids": []})
        assert created.is_success and "delegate_ids" not in created.json()
        # Historical tables remain non-destructively readable in PostgreSQL
        with store.connection() as db:
            assert len(db.execute("SELECT * FROM version_delegates").fetchall()) == 1
            assert len(db.execute("SELECT * FROM task_delegate_versions").fetchall()) == 1
        first = store.claim()
        assert first["task"] == old["id"]
        store.finish(first, "completed", "ok")
        second = store.claim()
        assert second["task"] == new["id"]
        store.finish(second, "completed", "ok")
        assert api.post("/api/login", json={"username": "reader", "password": "testing"}).is_success
        for submit, url in ((api.post, "/api/agents"), (api.put, path)):
            assert submit(url, json=definition | {"delegate_ids": ["general"]}).status_code == 403
