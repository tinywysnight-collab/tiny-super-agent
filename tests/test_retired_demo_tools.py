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
    import sqlite3
    from contextlib import closing

    from agentos.sqlite_import import import_sqlite_workspace
    from agentos.store import salted_password

    old_db = tmp_path / "old.db"
    with closing(sqlite3.connect(old_db)) as raw, raw:
        raw.executescript(
            """
            PRAGMA user_version=2;
            CREATE TABLE workspaces(id TEXT PRIMARY KEY);
            CREATE TABLE users(id TEXT PRIMARY KEY, ws TEXT NOT NULL, username TEXT UNIQUE NOT NULL, password TEXT NOT NULL, locale TEXT NOT NULL DEFAULT 'en');
            CREATE TABLE routers(id TEXT PRIMARY KEY, ws TEXT NOT NULL, owner TEXT NOT NULL);
            CREATE TABLE agents(id TEXT PRIMARY KEY, ws TEXT NOT NULL, owner TEXT NOT NULL, display_name TEXT NOT NULL);
            CREATE TABLE versions(agent TEXT NOT NULL, version INTEGER NOT NULL, name TEXT NOT NULL, instructions TEXT NOT NULL, tools TEXT NOT NULL, model TEXT NOT NULL, PRIMARY KEY(agent, version));
            CREATE TABLE tasks(id TEXT PRIMARY KEY, thread_id TEXT UNIQUE NOT NULL, router_id TEXT NOT NULL, ws TEXT NOT NULL, owner TEXT NOT NULL, agent_id TEXT NOT NULL, version INTEGER NOT NULL, model TEXT NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL, question_id TEXT, created REAL NOT NULL);
            CREATE TABLE task_members(member TEXT NOT NULL, task TEXT NOT NULL, PRIMARY KEY(member, task));
            CREATE TABLE runs(seq INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, task TEXT NOT NULL, ws TEXT NOT NULL, author TEXT NOT NULL, request_id TEXT NOT NULL, input TEXT NOT NULL, state TEXT NOT NULL, lease TEXT, lease_until REAL);
            CREATE TABLE messages(seq INTEGER PRIMARY KEY, task TEXT NOT NULL, run TEXT NOT NULL, role TEXT NOT NULL, text TEXT NOT NULL, created REAL, time_source TEXT NOT NULL DEFAULT 'sent');
            CREATE TABLE run_events(seq INTEGER PRIMARY KEY, run TEXT NOT NULL, created REAL NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL);
            INSERT INTO workspaces VALUES ('workspace');
            INSERT INTO routers VALUES ('main', 'workspace', 'owner');
            INSERT INTO agents VALUES ('general', 'workspace', 'owner', 'General Agent');
            INSERT INTO versions VALUES ('general', 1, 'General Agent', 'Custom instructions', '["github_readme","mcp_existing","weather"]', 'glm-5.4');
            INSERT INTO tasks VALUES ('task-1', 'thread-1', 'main', 'workspace', 'owner', 'general', 1, 'glm-5.4', 'Existing conversation', 'queued', NULL, 1700000000.0);
            INSERT INTO task_members VALUES ('owner', 'task-1');
            INSERT INTO runs VALUES (1, 'run-1', 'task-1', 'workspace', 'owner', 'original', 'Existing conversation', 'queued', NULL, NULL);
            INSERT INTO messages VALUES (1, 'task-1', 'run-1', 'user', 'Existing conversation', 1700000000.0, 'sent');
            INSERT INTO run_events VALUES (1, 'run-1', 1700000000.0, 'queued', '{"agent":"General Agent","agent_id":"general","version":1}');
            """
        )
        raw.execute(
            "INSERT INTO users VALUES ('owner', 'workspace', 'owner', ?, 'en')",
            (salted_password("testing-secret"),),
        )

    store = Store(Settings(pg_dsn, password="testing-secret"))
    import_sqlite_workspace(store, old_db)
    owner = {"ws": "workspace", "id": "owner"}
    agent, = store.agents(owner)
    assert agent["tools"] == ["mcp_existing"] and agent["instructions"] == "Custom instructions"
    assert store.thread(owner, "thread-1")["id"] == "task-1"
