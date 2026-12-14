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


async def test_scoped_server_metadata_replaced_on_refresh(tmp_path):
    from agentos.deep_graph import _business_tool
    from agentos.deep_model import MeteredChatModel

    store = Store(Settings(tmp_path / "db", password="test"))
    store.initialize()
    user = {"ws": "workspace", "id": "owner"}
    store.enqueue(user, "Check stock", "refresh-1", agent="general")
    run = store.claim()
    with store.connection(True) as db:
        for name in ["East", "West"]:
            db.execute(
                "INSERT INTO mcp_servers(id,ws,name,url,auth,github,client_id,client_secret,callback) VALUES(?,?,?,?,?,?,?,?,?)",
                (name, "workspace", name, "http://localhost/" + name, "anonymous", 0, "", None, ""),
            )
    definition = {"name": "stock", "inputSchema": {"type": "object"}, "description": "Stock lookup"}
    definition_b = {"name": "quote", "inputSchema": {"type": "object"}, "description": "Quote lookup"}
    mcp.replace_catalog(store, "West", [definition])

    async def noop(*_args):
        return {}

    for hint in ["Use E-17", "Use NEW-17", None]:
        mcp.replace_catalog(store, "East", [definition, definition_b], hint)
        entries = mcp.catalog(store, "workspace")
        east_tools = [e for e in entries if e["server"] == "East"]
        (west,) = [e for e in entries if e["server"] == "West"]
        assert west["description"] == "Stock lookup" and west["mcp_usage"] is None
        assert all(e["description"] == "Stock lookup" or e["description"] == "Quote lookup" for e in east_tools)
        assert all(e["mcp_usage"] == hint for e in east_tools)
        async with httpx.AsyncClient() as http:
            model = MeteredChatModel(
                http=http,
                base_url="http://localhost/v1",
                api_key=None,
                model_name="glm-5.4",
                store=store,
                run=run,
            )
            bound = model.bind_tools([_business_tool(e["id"], e, noop) for e in entries])
        bound_descs = [t["function"]["description"] for t in bound.kwargs["tools"]]
        if hint:
            assert sum(f"Usage for all tools on East: {hint}" in d for d in bound_descs) == 1
        else:
            assert all("Usage for all tools on East:" not in d for d in bound_descs)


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
