import json

import httpx
import pytest
from fastapi.testclient import TestClient
from mcp_fixture import app, reset
from test_deep_worker import reply

from agentos import mcp_connections as mcp
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store

pytestmark = pytest.mark.usefixtures("demo_tools")


@pytest.mark.parametrize("graph", [False, True])
async def test_model_receives_tool_specific_guidance(tmp_path, graph):
    store = Store(Settings(tmp_path / "db", password="test"))
    store.initialize()
    user = {"ws": "workspace", "id": "owner"}
    agent = store.save_agent(
        user,
        {"name": "Guide", "model": "", "instructions": "Include a closing.", "tools": ["weather"]},
    )
    store.enqueue(user, "Say hello", "one", agent=agent["id"])
    payloads = []

    def provider(request):
        payloads.append(json.loads(request.content))
        return reply({"content": "Hello."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        model = ChatModel(http)
        if graph:
            assert await Worker(store, model, None).once()
        else:
            await model.decide("local", "Include a closing.", [], ["weather"])
    prompt = payloads[0]["messages"][0]["content"]
    assert "Include a closing." in prompt
    assert "Weather and GitHub tools are read-only" not in prompt
    assert "README-supported" not in prompt
    definitions = {t["function"]["name"]: t["function"] for t in payloads[0]["tools"]}
    assert "units" in definitions["weather"]["description"]
    assert "github_readme" not in definitions


def test_scoped_server_metadata_replaced_on_refresh(tmp_path):
    store = Store(Settings(tmp_path / "db", password="test"))
    store.initialize()
    with store.connection(True) as db:
        for name in ["East", "West"]:
            db.execute(
                "INSERT INTO mcp_servers VALUES(?,?,?,?,?,?,?,?,?)",
                (name, "workspace", name, "http://localhost/" + name, "anonymous", 0, "", None, ""),
            )
    definition = {"name": "stock", "inputSchema": {"type": "object"}, "description": "Stock lookup"}
    mcp.replace_catalog(store, "West", [definition])
    for hint in ["Use E-17", "Use NEW-17", None]:
        mcp.replace_catalog(store, "East", [definition], hint)
        east, west = mcp.catalog(store, "workspace")
        assert west["description"] == "Stock lookup"
        assert "Stock lookup" in east["description"]
        if hint:
            assert hint in east["description"] and "East" in east["description"]
        else:
            assert east["description"] == "Stock lookup"


def test_fixture_merge_authority_and_state():
    reset()
    with TestClient(app) as client:

        def merge(key):
            return client.post(
                "/bearer",
                headers={"Authorization": "Bearer " + key},
                json={
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": "merge_pull_request",
                        "arguments": {"repo": "demo/billing", "number": 17},
                    },
                },
            ).json()["result"]

        try:
            assert merge("alice-read")["isError"]
            client.post("/fixture/change", data={"op": "write", "number": 17, "who": "alice"})
            assert not merge("alice-write")["isError"]
            assert client.get(
                "/repos/demo/billing/pulls/17", headers={"Authorization": "Bearer alice-read"}
            ).json()["merged"]
        finally:
            reset()
