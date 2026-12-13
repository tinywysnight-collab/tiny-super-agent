"""EV-01 and EV-02. Incomplete requests are local diagnostics, never observations."""

import json

import pytest
from mcp.types import CallToolResult
from test_answer_verification import CHECKS, decisions, execute, grader
from test_deep_worker import instruction, reply
from test_harness_review_followups import serve, tools_for
from test_workspace_delegation_graph import OWNER, define

from agentos import mcp_connections as mcp
from agentos.store import Problem, Settings, Store

pytestmark = pytest.mark.raw_requests


def catalogue(tmp_path, monkeypatch, required, *, native=True, write=False, deferred=False):
    store = Store(Settings(tmp_path / "inputs.db", password="test", native_harness=native))
    store.initialize()
    tools_for(store, False)
    definitions = [
        {
            "name": "update" if write else "lookup",
            "inputSchema": {
                "type": "object",
                "properties": {k: {} for k in required},
                "required": required,
            },
            "annotations": {"readOnlyHint": not write},
        }
    ]
    definitions += [
        {"name": f"other_{i}", "inputSchema": {"type": "object"}}
        for i in range(7 if deferred else 0)
    ]
    mcp.replace_catalog(store, "test", definitions)
    entries = {row["name"]: row for row in mcp.catalog(store, OWNER["ws"])}
    agent = define(store, "Clerk", tools=[row["id"] for row in entries.values()])
    received = []

    class Client:
        async def call_tool(self, name, args, *, meta=None):
            received.append((args, meta))
            return CallToolResult(
                content=[], structuredContent={"total": 3 if args.get("region") == "East" else 5}
            )

    serve(monkeypatch, Client())
    return store, agent["id"], entries[definitions[0]["name"]], received


def scripted(steps, requests):
    responses = iter(steps)

    def provider(request):
        if b"GraderResponse" in request.content:
            return grader(names=[*CHECKS, "Task"])
        requests.append(json.loads(request.content))
        return reply(next(responses))

    return provider


def feedback(requests, call):
    result = next(
        msg for req in requests for msg in req["messages"] if msg.get("tool_call_id") == call
    )
    return json.loads(json.loads(result["content"])["data"])


@pytest.mark.parametrize("mode", ["native", "legacy", "deferred", "child"])
async def test_correct_incomplete_read_after_valid_sibling(tmp_path, monkeypatch, mode):
    deferred = mode in {"deferred", "child"}
    store, agent, entry, received = catalogue(
        tmp_path,
        monkeypatch,
        ["region", "period"],
        native=mode != "legacy",
        deferred=deferred,
    )
    tid = store.enqueue(
        OWNER,
        "Compare May totals",
        "compare",
        agent=agent,
        verification_criteria="Compare both totals" if mode == "native" else "",
    )["thread_id"]
    tool = entry["id"]
    east = {"region": "East", "period": "May"}
    west = {"region": "West", "period": "May"}
    steps = []
    if mode == "child":
        steps.append(
            instruction(
                "task",
                {"description": "Compare regions", "subagent_type": "general-purpose"},
                "child",
            )
        )
    if deferred:
        path = "/mcp-tools/" + tool.replace("_", "-") + "/SKILL.md"
        steps.append(instruction("read_file", {"file_path": path}, "discover"))
    steps += [
        {
            "tool_calls": [
                *instruction(tool, east, "east")["tool_calls"],
                *instruction(tool, {"region": "West"}, "incomplete")["tool_calls"],
            ]
        },
        instruction(tool, west, "corrected"),
        {"content": "East 3, West 5."},
    ]
    if mode == "child":
        steps.append({"content": "East 3, West 5."})
    requests = []
    await execute(store, scripted(steps, requests))
    detail = store.thread(OWNER, tid)
    assert detail["status"] == "completed"
    assert received == [(east, None), (west, None)]
    assert [(r["args"], r["status"]) for r in detail["calls"] if r["name"] == tool] == [
        (east, "completed"),
        (west, "completed"),
    ]
    issue = feedback(requests, "incomplete")
    assert issue["error"] == "mcp_missing_required" and issue["missing"] == ["period"]
    assert "West" not in str(issue) and "schema" in issue["instruction"]
    events = detail["execution_log"][0]["events"]
    [event] = [e["data"] for e in events if e["kind"] == "mcp_input_rejected"]
    assert event == {
        "name": tool,
        "id": "incomplete",
        "model_turn": next(r["model_turn"] for r in detail["calls"] if r["call_id"] == "east"),
        "error": "mcp_missing_required",
        "missing_count": 1,
    }
    assert not any(e["kind"] == "tool_request" and e["data"]["id"] == "incomplete" for e in events)
    if mode == "native":
        assert decisions(detail)[0]["status"] == "passed"


@pytest.mark.parametrize("key", ["idempotency_key", "idempotencyKey"])
async def test_missing_write_input_cannot_create_an_effect(tmp_path, monkeypatch, key):
    store, agent, entry, received = catalogue(
        tmp_path,
        monkeypatch,
        ["record", "enabled", key],
        write=True,
    )
    tool = entry["id"]
    tid = store.enqueue(OWNER, "Disable record zero", "missing", agent=agent)["thread_id"]
    requests = []
    await execute(
        store,
        scripted(
            [
                instruction(tool, {"enabled": False}, "missing"),
                {"content": "The update has not been sent."},
            ],
            requests,
        ),
    )
    detail = store.thread(OWNER, tid)
    assert not received and not detail["calls"]
    assert feedback(requests, "missing")["missing"] == ["record"]
    assert key not in str(requests)
    assert not any(
        e["kind"] in {"tool_request", "mcp_initialize", "mcp_operation", "answer_verification"}
        for e in detail["execution_log"][0]["events"]
    )
    with store.connection() as db:
        assert not db.execute("SELECT 1 FROM pending_tool_writes").fetchone()
        assert not db.execute("SELECT 1 FROM tool_dispatch_results").fetchone()

    valid = {"record": 0, "enabled": False}
    store.enqueue(
        OWNER,
        "Disable record zero",
        "complete",
        agent=agent,
        verification_criteria="Report the outcome",
    )
    await execute(store, scripted([instruction(tool, valid, "valid"), {"content": "Done."}], []))
    [(args, meta)] = received
    assert args == valid | {key: meta["io.superagent/idempotency-key"]}


async def test_untrusted_or_sensitive_names_do_not_enter_feedback(tmp_path, monkeypatch):
    hidden = [
        "accessToken",
        "api_key",
        "password",
        "secret",
        "cookie",
        "pwd",
        "passcode",
        "ssh_key",
        "a" * 100,
        "read\nprivate",
    ]
    store, agent, entry, received = catalogue(tmp_path, monkeypatch, ["author", *hidden])
    tid = store.enqueue(OWNER, "Read catalog", "first", agent=agent)["thread_id"]
    call = "unexpected\nprivate"
    requests = []
    await execute(
        store,
        scripted(
            [
                instruction(entry["id"], {}, call),
                {"content": "Missing inputs."},
            ],
            requests,
        ),
    )
    assert not received
    issue = feedback(requests, call)
    assert issue["error"] == "mcp_missing_required"
    assert issue["missing_count"] == len(hidden) + 1
    assert issue["missing"] == ["author"]
    events = store.thread(OWNER, tid)["execution_log"][0]["events"]
    [event] = [e["data"] for e in events if e["kind"] == "mcp_input_rejected"]
    assert event["missing_count"] == len(hidden) + 1
    assert "id" not in event
    assert all(field not in str((event, issue)) for field in hidden[:-1] + ["private"])


async def test_preflight_cannot_disclose_an_unloaded_schema(tmp_path, monkeypatch):
    store, agent, entry, received = catalogue(
        tmp_path, monkeypatch, ["hidden_inputs"], deferred=True
    )
    tid = store.enqueue(OWNER, "Read the catalog", "denied", agent=agent)["thread_id"]
    requests = []
    await execute(store, scripted([instruction(entry["id"], {}, "unloaded")], requests))
    detail = store.thread(OWNER, tid)
    assert detail["status"] == "failed" and not received and not detail["calls"]
    assert "tool_not_enabled" in str(detail["execution_log"])
    assert "mcp_input_rejected" not in str(detail["execution_log"])
    assert "hidden_inputs" not in str(requests)


async def test_direct_dispatch_keeps_permission_and_injection_boundaries(tmp_path, monkeypatch):
    store, agent, entry, received = catalogue(tmp_path, monkeypatch, ["region"])
    store.enqueue(OWNER, "Read catalog", "start", agent=agent)
    run = store.claim()
    with pytest.raises(Problem, match="invalid_tool"):
        await mcp.invoke(store, run | {"tools": []}, entry, {})
    with pytest.raises(Problem, match="action_outside_approval"):
        denied = run | {"approval_scope": {"repo": "no-access", "approver": "owner"}}
        await mcp.invoke(store, denied, entry, {})
    with pytest.raises(Problem, match="mcp_missing_required"):
        await mcp.invoke(store, run, entry, {})
    assert not received
    args = {"region": None, "extra": "untouched"}
    await mcp.invoke(store, run, entry, args)
    assert received == [(args, None)]
