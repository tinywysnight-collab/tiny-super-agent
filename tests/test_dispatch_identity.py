"""Idempotency at the actual MCP and installed-tool execution boundaries."""

import asyncio

import httpx
import pytest
from langgraph.errors import NodeCancelledError
from mcp.types import CallToolResult
from test_deep_worker import instruction, reply
from test_harness_review_followups import serve, tools_for, workspace  # noqa: F401
from test_workspace_delegation_graph import OWNER, define

from agentos import mcp_connections as mcp
from agentos.runtime import ChatModel
from agentos.store import Problem


def choose_run(store, entry, agent="Publisher"):
    version = define(store, agent, tools=[entry["id"]])
    store.enqueue(OWNER, "Publish", "start", agent=version["id"])
    return store.claim() | {"dispatch_step": "turn-1/0"}


async def test_cached_receipt_cannot_cross_grant_or_arguments(workspace, monkeypatch):  # noqa: F811
    entries = tools_for(workspace, False, ("write", False))
    entry = entries["write"]
    run = choose_run(workspace, entry)
    grant = "v1"

    async def execution_grant(*args):
        return "example", grant

    monkeypatch.setattr(mcp, "execution_grant", execution_grant)
    writes = []

    class Client:
        async def call_tool(self, name, args, *, meta):
            writes.append((args, meta))
            return CallToolResult(content=[], structuredContent={"receipt": "first"})

    serve(monkeypatch, Client())
    assert await mcp.invoke(workspace, run, entry, {"value": 1}) == {"receipt": "first"}
    with pytest.raises(Problem, match="tool_outcome_unknown"):
        await mcp.invoke(workspace, run, entry, {"value": 2})
    grant = "v2"
    with pytest.raises(Problem, match="tool_outcome_unknown"):
        await mcp.invoke(workspace, run, entry, {"value": 1})
    assert len(writes) == 1


@pytest.mark.parametrize("interrupt", ["normal", "lost", "commit_gap"])
async def test_legacy_wheel_mutation_survives_worker_replacement(tmp_path, monkeypatch, interrupt):
    from agentos import deep_execution, pending_writes
    from agentos.store import Settings, Store

    store = Store(Settings(tmp_path / "wheel.sqlite", password="pw"))
    store.initialize()
    definition = {
        "id": "send_note",
        "label": "Notes",
        "description": "Publish a note",
        "parameters": {
            "type": "object",
            "required": ["text", "idempotency_key"],
            "properties": {"text": {"type": "string"}, "idempotency_key": {"type": "string"}},
        },
    }
    from agentos.rollouts import Rollouts

    rollouts = Rollouts(store)
    worker = ("test-worker", "test-instance")
    rollouts.register(*worker)
    release = rollouts.upload("test", "1", "test-1-py3-none-any.whl", b"synthetic")
    rollouts.report(*worker, release["digest"], [definition], None)
    a = define(store, "WheelWriter", tools=["send_note"])
    thread = store.enqueue(OWNER, "Write the note", "start", agent=a["id"])["thread_id"]
    run = store.claim(worker)
    keys = []
    args = {"text": "hello", "idempotency_key": "model-chosen"}

    async def plugin(name, actual):
        keys.append(actual.get("idempotency_key"))
        if interrupt == "lost":
            raise httpx.ReadTimeout("lost acknowledgement")
        return {"note": 1}

    async def execute(current, tag):
        import json

        sent = iter([instruction("send_note", args, tag), {"content": "Done."}])

        def model(request):
            schema = next(
                t["function"]["parameters"]
                for t in json.loads(request.content)["tools"]
                if t["function"]["name"] == "send_note"
            )
            assert "idempotency_key" not in schema["properties"]
            assert schema["required"] == ["text"]
            return reply(next(sent))

        async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as http:
            await deep_execution.execute_graph(
                store, current, ChatModel(http, {"send_note": definition}), plugin, None
            )

    if interrupt == "commit_gap":
        write = store.tool_call

        def die_after_external_ack(*args, **kwargs):
            raise asyncio.CancelledError()

        monkeypatch.setattr(store, "tool_call", die_after_external_ack)
        with pytest.raises((asyncio.CancelledError, NodeCancelledError)):
            await execute(run, "first")
        monkeypatch.setattr(store, "tool_call", write)
        with store.connection(True) as db:
            db.execute("UPDATE runs SET lease_until=0 WHERE id=?", (run["id"],))
        await execute(store.claim(worker), "regenerated-id")
    else:
        await execute(run, "first")
        if interrupt == "lost":
            store.enqueue(OWNER, "Try the note again", "retry", thread=thread)
            await execute(store.claim(worker), "second")
    detail = store.thread(OWNER, thread)
    assert detail["status"] == ("failed" if interrupt == "lost" else "completed")
    assert len(keys) == 1 and keys[0] and keys[0] != "model-chosen"
    fields = [
        event["data"]
        for execution in detail["execution_log"]
        for event in execution["events"]
        if event["kind"] == "tool_result" and event["data"]["name"] == "send_note"
    ]
    assert fields[0]["dispatch_key"] == keys[0]
    assert keys[0] == pending_writes.dispatch_key(run["id"], "turn-1/0", "send_note")


async def test_publication_ack_and_marker_commit_together(workspace, monkeypatch):  # noqa: F811
    import sqlite3

    entries = tools_for(workspace, True, ("add_issue_comment", False), ("pull_request_read", True))
    writer = entries["add_issue_comment"]
    a = define(workspace, "Publisher", tools=[entry["id"] for entry in entries.values()])
    workspace.enqueue(OWNER, "Publish", "post", agent=a["id"])
    run = workspace.claim() | {"dispatch_step": "turn-1/0"}
    comments = []

    class Client:
        async def call_tool(self, name, args, *, meta=None):
            if name == "add_issue_comment":
                comments.append({"id": 23, "body": args["body"]})
                return CallToolResult(content=[], structuredContent={"id": 23})
            return CallToolResult(content=[], structuredContent={"comments": comments})

    serve(monkeypatch, Client())
    args = {"owner": "test", "repo": "demo", "number": 8, "body": "Note."}
    with workspace.connection(True) as db:
        db.execute("""CREATE TRIGGER abort_ack BEFORE INSERT ON tool_dispatch_results
           BEGIN SELECT RAISE(ABORT, 'simulate crash'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="simulate crash"):
        await mcp.invoke(workspace, run, writer, args)
    with workspace.connection(True) as db:
        assert db.execute("SELECT confirmed FROM pr_publication_attempts").fetchone()[0] == 0
        db.execute("DROP TRIGGER abort_ack")
    with pytest.raises(Problem, match="tool_outcome_unknown"):
        await mcp.invoke(workspace, run, writer, args | {"number": 99})
    recovered = await mcp.invoke(workspace, run, writer, args)
    assert recovered == {"status": "publication_confirmed", "comment_id": 23}
    assert await mcp.invoke(workspace, run, writer, args) == recovered
    assert len(comments) == 1
    await mcp.invoke(workspace, run | {"dispatch_step": "turn-2/0"}, writer, args)
    assert len(comments) == 2


async def test_wheel_host_transports_the_dispatch_key_without_changing_arguments(
    tmp_path, monkeypatch
):
    import hashlib

    from test_worker_plugins import FILENAME, wheel

    from agentos.pending_writes import plugin_dispatch
    from agentos.worker_plugins import WorkerPlugins

    monkeypatch.setenv("PIP_NO_INDEX", "1")
    monkeypatch.setenv("AGENTOS_TOOL_IDEMPOTENCY_KEY", "ambient")
    data = wheel(
        extra="""
import os
async def probe(args):
    return {"args": args, "key": os.getenv("AGENTOS_TOOL_IDEMPOTENCY_KEY")}
tool["call"] = probe
tool["read_only"] = False
"""
    )
    registry = WorkerPlugins(tmp_path)
    (definition,) = await registry.load(hashlib.sha256(data).hexdigest(), FILENAME, data)
    assert definition["read_only"] is False
    args = {"value": "demo"}
    assert await registry.call("convert_timezone", args) == {"args": args, "key": None}
    token = plugin_dispatch.set("worker-step")
    try:
        assert await registry.call("convert_timezone", args) == {"args": args, "key": "worker-step"}
    finally:
        plugin_dispatch.reset(token)
