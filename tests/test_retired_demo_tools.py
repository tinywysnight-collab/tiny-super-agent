import httpx
import pytest
from fastapi.testclient import TestClient
from test_workspace import login

from agentos.api import create_app
from agentos.runtime import Adapter
from agentos.store import Settings, Store


async def test_clean_workspace_has_no_demo_tools(tmp_path):
    store = Store(Settings(tmp_path / "db", password="testing-secret"))
    store.initialize()
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as client:
        login(client)
        assert client.get("/api/tools").json()["tools"] == []
        general, = client.get("/api/agents").json()
        assert general["name"] == "General Agent" and general["tools"] == []
        async with httpx.AsyncClient() as http:
            for name in ("weather", "github_readme"):
                assert client.post("/api/agents", json={
                    "name": "Test", "instructions": "Help", "tools": [name],
                }).status_code == 422
                with pytest.raises(ValueError, match="invalid_tool"):
                    await Adapter(http).call(name, {})


def test_upgrade_preserves_other_grants_and_existing_thread(tmp_path):
    store = Store(Settings(tmp_path / "old.db", password="testing-secret"))
    store.initialize()
    owner = {"ws": "workspace", "id": "owner"}
    original = store.enqueue(owner, "Existing conversation", "original", agent="general")
    with store.connection(True) as db:
        db.execute("PRAGMA user_version=2")
        db.execute("""UPDATE versions SET tools='["github_readme","mcp_existing","weather"]',
                   instructions='Custom instructions' WHERE agent='general'""")
    store.initialize()
    agent, = store.agents(owner)
    assert agent["tools"] == ["mcp_existing"] and agent["instructions"] == "Custom instructions"
    assert store.thread(owner, original["thread_id"])["id"] == original["id"]
