import httpx
import pytest
from fastapi.testclient import TestClient
from test_workspace import login

from agentos.api import create_app
from agentos.runtime import Adapter
from agentos.store import Settings, Store


async def test_clean_workspace_has_no_demo_tools(pg_dsn):
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as client:
        login(client)
        catalog = client.get("/api/tools").json()
        assert catalog["tools"] == []
        assert "web_search" in catalog["system_tools"]
        assert "weather" not in catalog["system_tools"]
        assert "github_readme" not in catalog["system_tools"]
        general, = client.get("/api/agents").json()
        assert general["name"] == "General Agent" and general["tools"] == []
        async with httpx.AsyncClient() as http:
            for name in ("weather", "github_readme"):
                assert client.post("/api/agents", json={
                    "name": "Test", "instructions": "Help", "tools": [name],
                }).status_code == 422
                with pytest.raises(ValueError, match="invalid_tool"):
                    await Adapter(http).call(name, {})


def test_upgrade_preserves_other_grants_and_existing_thread(tmp_path, pg_dsn):
    del tmp_path
    from agentos.execution_log import record
    from agentos.store import salted_password

    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize_schema()
    with store.connection(True) as db:
        db.execute("INSERT INTO workspaces (id) VALUES ('workspace')")
        db.execute(
            """INSERT INTO users (id, ws, username, password, locale)
               VALUES ('owner', 'workspace', 'owner', %s, 'en')""",
            (salted_password("testing-secret"),),
        )
        db.execute("INSERT INTO routers (id, ws, owner) VALUES ('main', 'workspace', 'owner')")
        db.execute(
            """INSERT INTO agents (id, ws, owner, display_name)
               VALUES ('general', 'workspace', 'owner', 'General Agent')"""
        )
        db.execute(
            """INSERT INTO versions (agent, version, name, instructions, tools, system_tools, model)
               VALUES ('general', 1, 'General Agent', 'Custom instructions',
                       '["mcp_existing"]'::jsonb, NULL, 'glm-5.4')"""
        )
        db.execute(
            """INSERT INTO tasks (id, thread_id, router_id, ws, owner, agent_id, version, model, title, status, question_id, created)
               VALUES ('task-1', 'thread-1', 'main', 'workspace', 'owner', 'general', 1, 'glm-5.4', 'Existing conversation', 'queued', NULL, 1700000000.0)"""
        )
        db.execute("INSERT INTO task_members (member, task) VALUES ('owner', 'task-1')")
        db.execute(
            """INSERT INTO runs (id, task, ws, author, request_id, input, state, agent_id, version)
               VALUES ('run-1', 'task-1', 'workspace', 'owner', 'original', 'Existing conversation', 'queued', 'general', 1)"""
        )
        db.execute(
            """INSERT INTO messages (task, run, role, text, created, time_source)
               VALUES ('task-1', 'run-1', 'user', 'Existing conversation', 1700000000.0, 'sent')"""
        )
        record(
            db,
            "run-1",
            "queued",
            {"agent": "General Agent", "agent_id": "general", "version": 1},
            created=1700000000.0,
        )
    store.initialize()
    owner = {"ws": "workspace", "id": "owner"}
    agent, = store.agents(owner)
    assert agent["tools"] == ["mcp_existing"] and agent["instructions"] == "Custom instructions"
    assert store.thread(owner, "thread-1")["id"] == "task-1"
