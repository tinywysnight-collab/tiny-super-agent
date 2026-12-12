import json

import httpx
import pytest
from test_deep_worker import instruction
from test_workspace_delegation_graph import OWNER, define, delivery, no_tool

from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store


@pytest.mark.parametrize(("brief", "required", "reason"), [
    ("Review /large_tool_results/fetched-diff", [], "delegation_parent_file"),
    ("Fetch the diff.", ["read_diff"], "delegation_tool_unavailable"),
    ("Fetch the diff.", None, "delegation_requirements_missing"),
])
async def test_parent_continues_after_invalid_batch(tmp_path, brief, required, reason):
    store = Store(Settings(tmp_path / "review.sqlite", password="test"))
    store.initialize()
    helper = define(store, "General")
    parent = define(store, "Reviewer", delegates=[helper["id"]])
    task = store.enqueue(OWNER, "Review this PR.", "start", agent=parent["id"])
    bad = {"agent_id": helper["id"], "brief": brief}
    if required is not None:
        bad["required_tools"] = required
    responses = []

    def provider(request):
        payload = json.loads(request.content)
        responses.append(payload)
        if len(responses) == 1:
            return delivery(instruction("delegate_to_agents", {"assignments": [
                {"agent_id": helper["id"], "brief": "Summarize: hello.", "required_tools": []}, bad,
            ]}, "dispatch"))
        return delivery({"content": "Parent finished."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        assert await Worker(store, ChatModel(http), no_tool).once()
    detail = store.thread(OWNER, task["thread_id"])
    assert detail["status"] == "completed" and detail["children"] == []
    assert reason in responses[1]["messages"][-1]["content"]
    assert {"grep", "read_file"} <= {t["function"]["name"] for t in responses[1]["tools"]}
    assert "delegate_to_agents" not in {t["function"]["name"] for t in responses[1]["tools"]}
    assert any(e["data"].get("reason") == reason for e in detail["execution_log"][0]["events"])


async def test_selected_mcp_grant_belongs_to_execution_member(tmp_path, monkeypatch):
    from cryptography.fernet import Fernet

    from agentos import mcp_connections as mcp
    from agentos.delegation import AssignmentUnavailable, prepare_assignment

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store = Store(Settings(tmp_path / "grants.db", password="test"))
    store.initialize()
    store.add_member("peer", "test")
    _, peer = store.login("peer", "test", None)
    with store.connection(True) as db:
        db.execute("""INSERT INTO mcp_servers(id,ws,name,url,auth,github)
                      VALUES('test','workspace','Fixture','http://localhost/mcp','bearer',1)""")
    mcp.replace_catalog(store, "test", [{"name": "read_pr", "inputSchema": {"type": "object"}}])
    tool = mcp.catalog(store, "workspace")[0]["id"]
    helper = define(store, "Reviewer", [tool])
    parent = define(store, "Parent", delegates=[helper["id"]])
    store.enqueue(OWNER, "Review.", "start", agent=parent["id"])
    run = store.claim()
    jobs = [{"agent_id": helper["id"], "brief": "Review the change.", "required_tools": [tool]}]
    mcp.set_credential(store, "test", peer["id"], {"access_token": "peer-test"})
    with pytest.raises(AssignmentUnavailable, match="connection_required"):
        await prepare_assignment(store, run, jobs)
    approved = run | {"approval_scope": {"approver": peer["id"], "repo": "example/test", "number": 1,
                                         "destination": "thread"}}
    await prepare_assignment(store, approved, jobs)
    mcp.set_credential(store, "test", "owner", {"access_token": "owner-test", "expires_at": 1})
    with pytest.raises(AssignmentUnavailable, match="connection_required"):
        await prepare_assignment(store, run, jobs)
    mcp.forget(store, "test", peer["id"])
    with pytest.raises(AssignmentUnavailable, match="connection_required"):
        store.delegate(approved, jobs, checkpoint_ref={}, interrupt_id="id")
    with store.connection() as db:
        assert db.execute("SELECT count(*) FROM delegated_tasks").fetchone()[0] == 0
    mcp.replace_catalog(store, "test", [])
    with pytest.raises(AssignmentUnavailable, match="tool_unavailable"):
        await prepare_assignment(store, approved, jobs)


async def test_rejected_assignment_reuses_parent_file(tmp_path, monkeypatch):
    from agentos import mcp_connections as mcp

    store = Store(Settings(tmp_path / "retained.db", password="test"))
    store.initialize()
    helper = define(store, "General")
    with store.connection(True) as db:
        db.execute("""INSERT INTO mcp_servers(id,ws,name,url,auth,github)
                      VALUES('docs','workspace','Documents','http://localhost/mcp','anonymous',0)""")
    mcp.replace_catalog(store, "docs", [{"name": "excerpt", "inputSchema": {"type": "object"}}])
    tool = mcp.catalog(store, "workspace")[0]["id"]

    async def fetch(*args):
        return "cost = 9257\n" + "next line\n" * 800

    monkeypatch.setattr(mcp, "invoke", fetch)
    parent = define(store, "Reviewer", tools=[tool], delegates=[helper["id"]])
    task = store.enqueue(OWNER, "Review the change.", "start", agent=parent["id"])
    replies = iter([
        instruction(tool, {}, "diff"),
        instruction("delegate_to_agents", {"assignments": [
            {"agent_id": helper["id"], "brief": "Read /large_tool_results/diff.", "required_tools": []},
        ]}, "child"),
        instruction("read_file", {"file_path": "/large_tool_results/diff"}, "read"),
        {"content": "The diff sets cost to 9257."},
    ])
    payloads = []

    def provider(request):
        payloads.append(json.loads(request.content))
        return delivery(next(replies))

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        worker = Worker(store, ChatModel(http), no_tool)
        assert await worker.once()
        assert not await worker.once()
    detail = store.thread(OWNER, task["thread_id"])
    assert detail["status"] == "completed" and "9257" in payloads[-1]["messages"][-1]["content"]
    assert "delegate_to_agents" not in {item["function"]["name"] for item in payloads[-2]["tools"]}
