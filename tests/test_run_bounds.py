"""Exercise the generic evidence and budget middleware through a real Worker graph."""

import asyncio
import json

import httpx
import pytest
from langchain_core.messages import AIMessage, ToolMessage
from test_deep_worker import instruction, reply

from agentos import mcp_connections as mcp
from agentos.deep_graph import evidence_files, evidence_preview
from agentos.evidence_harness import EvidenceHarness
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store

USER = {"id": "owner", "ws": "workspace"}


@pytest.fixture
def workspace(tmp_path):
    store = Store(Settings(tmp_path / "bounds.db", password="pw"))
    store.initialize()
    with store.connection(True) as db:
        db.execute("""INSERT INTO mcp_servers(id,ws,name,url,auth,github)
                      VALUES('docs','workspace','Library','http://localhost/mcp','anonymous',0)""")
    mcp.replace_catalog(
        store,
        "docs",
        [
            {"name": name, "annotations": {"readOnlyHint": True}, "inputSchema": {"type": "object"}}
            for name in ["fetch", "poll", "check"]
        ],
    )
    tools = {entry["name"]: entry["id"] for entry in mcp.catalog(store, "workspace")}
    agent = store.save_agent(
        USER, {"name": "Runner", "instructions": "", "model": "", "tools": list(tools.values())}
    )
    thread = store.enqueue(USER, "Use the tools as needed.", "start", agent=agent["id"])[
        "thread_id"
    ]
    return store, tools, thread


def test_trusted_resource_coverage_and_scoped_reclaim(workspace):
    store, tools, _ = workspace
    run = store.claim()
    harness = EvidenceHarness(store, run, {"docs"})
    files = {}
    document = "\n".join(f"line {n}: " + "x" * 90 for n in range(100))

    def deliver(key, name, args, text, path=None):
        store.model_call(run, key, "test", 10, 1)
        ai = AIMessage(content="", id=key, tool_calls=[{"name": name, "args": args, "id": key}])
        msg = ToolMessage(
            content=text,
            tool_call_id=key,
            additional_kwargs={"evidence_path": path} if path else {},
        )
        harness.observe(ai, [msg], files)
        with store.connection() as db:
            return json.loads(
                db.execute(
                    "SELECT data FROM run_events WHERE run=? AND kind='review_coverage' ORDER BY seq DESC LIMIT 1",
                    (run["id"],),
                ).fetchone()[0]
            )

    def fetch(key, uri, text):
        data = [
            {"type": "resource", "resource": {"uri": uri, "text": text, "mimeType": "text/plain"}}
        ]
        path = f"/large_tool_results/{key}"
        store.tool_call(run, tools["fetch"], {}, data, "completed", key, key)
        views = evidence_files(path, json.dumps(data))
        files.update({k: {"content": v} for k, v in views.items()})
        return deliver(key, tools["fetch"], {}, evidence_preview(path, views[path]), path)

    first = fetch("a", "doc://A", document)
    assert first["new_lines"] > 0
    a, b = "/large_tool_results/a", "/large_tool_results/b"
    # The view has two generated header lines preceding the 100 source lines.
    deliver("r1", "read_file", {"file_path": a}, "lines 3-42 of 102:\nwindow")
    second = fetch("b", "doc://A", document)
    assert second["new_lines"] == 0 and second["aliases"][b] == first["aliases"][a]
    result = deliver("r2", "read_file", {"file_path": b}, "lines 33-62 of 102:\nwindow")
    assert result["new_lines"] == 20
    # Recovery and a search on the second handle use the merged coordinates.
    harness = EvidenceHarness(store, run, {"docs"})
    result = deliver("g", "grep", {"path": b, "output_mode": "content"}, b + ":\n  39: line 37")
    assert result["new_lines"] == 0
    assert fetch("other", "doc://B", document)["new_lines"] > 0
    assert fetch("revised", "doc://A", document + "!")["new_lines"] > 0


@pytest.mark.parametrize(
    "scenario",
    [
        pytest.param("warning", marks=pytest.mark.raw_requests),
        "per_tool",
        "cycle",
        "productive",
        "deadline",
        "slow_read",
        "summary_deadline",
        "poll",
        "ladder",
    ],
)
async def test_run_guards_through_worker(workspace, monkeypatch, scenario):
    from agentos import evidence_harness as eh

    store, tools, thread = workspace
    remote_calls = []
    requests = []
    if scenario in {"warning", "poll"}:
        monkeypatch.setattr(eh, "TURN_LIMIT", 9 if scenario == "poll" else 3)
    if scenario == "per_tool":
        monkeypatch.setattr(eh, "TOOL_LIMIT", 2, raising=False)
    if scenario in {"deadline", "slow_read", "summary_deadline"}:
        monkeypatch.setattr(eh, "COLLECTION_SECONDS", 0.15, raising=False)
    if scenario == "summary_deadline":
        monkeypatch.setattr(eh, "FINALIZATION_SECONDS", 0.1)
    doc = "\n".join(f"line {n}: " + "x" * 100 for n in range(300))

    async def remote(store, run, entry, args):
        remote_calls.append(entry["name"])
        if scenario == "slow_read":
            await asyncio.sleep(0.6)
        if entry["name"] == "fetch":
            return doc
        if scenario == "poll" and len(remote_calls) >= 7:
            return "done"
        return "running"

    monkeypatch.setattr(mcp, "invoke", remote)

    async def provider(request):
        payload = json.loads(request.content)
        requests.append(payload)
        i = len(requests)
        if not payload.get("tools"):
            if scenario == "summary_deadline":
                await asyncio.sleep(0.5)
            return reply({"content": "Finished within bounds."})
        if scenario in {"deadline", "summary_deadline"} and i == 1:
            await asyncio.sleep(0.25)
        if scenario == "warning" and i == 3:
            assert "remaining" in str(payload["messages"]).lower()
            return reply({"content": "Enough."})
        if scenario == "per_tool":
            if i == 5:
                return reply({"content": "Fallback result."})
            key = "poll" if i <= 3 else "check"
            return reply(instruction(tools[key], {}, str(i)))
        if scenario == "poll" and i == 8:
            assert "done" in str(payload["messages"][-1])
            return reply({"content": "Done."})
        if scenario in {"cycle", "productive", "ladder"}:
            if i == 1:
                return reply(instruction(tools["fetch"], {}, "saved"))
            if i > 10 or (scenario == "productive" and i == 7):
                return reply({"content": "Done."})
            if scenario == "cycle":
                batch = instruction(tools["poll"], {}, f"a{i}")
                batch["tool_calls"] += instruction(tools["check"], {}, f"b{i}")["tool_calls"]
            else:
                args = {"file_path": "/large_tool_results/saved", "offset": 0, "limit": 1}
                # Mix repeated reads with a useful window, avoiding the general stale-turn stop.
                batch = instruction("read_file", args, f"a{i}")
                batch["tool_calls"] += instruction("read_file", args | {"offset": i + 50}, f"b{i}")[
                    "tool_calls"
                ]
                if i == 2 and scenario == "ladder":
                    for j in range(4):
                        batch["tool_calls"] += instruction("read_file", args, f"other{j}")[
                            "tool_calls"
                        ]
            return reply(batch)
        if i > 12:
            return reply({"content": "Unbounded."})
        return reply(instruction(tools["poll"], {}, str(i)))

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        assert await Worker(store, ChatModel(http), None).once()
    detail = store.thread(USER, thread)
    if scenario == "summary_deadline":
        assert detail["messages"][-1]["text"] == "run_deadline" and detail["status"] == "failed"
        return
    assert detail["status"] == "completed"
    events = detail["execution_log"][0]["events"]
    stops = [event["data"]["reason"] for event in events if event["kind"] == "review_synthesis"]
    if scenario == "warning":
        assert stops == [] and any(e["kind"] == "budget_warning" for e in events)
    if scenario == "per_tool":
        assert remote_calls == ["poll", "poll", "check"]
        assert any(e["kind"] == "tool_limit" for e in events)
    if scenario == "deadline":
        assert stops == ["collection_deadline"] and len(requests) == 2 and remote_calls == []
    if scenario == "slow_read":
        assert stops == ["collection_deadline"]
        assert any(e["kind"] == "tool_deadline" for e in events)
    if scenario == "cycle":
        assert stops == ["tool_cycle"] and remote_calls.count("poll") == 3
    if scenario == "productive":
        assert stops == []
    if scenario == "ladder":
        assert stops == ["repeated_signature"]
        assert any("repeating" in str(r["messages"][-2:]).lower() for r in requests)
        assert any(e["kind"] == "tool_repeat" and e["data"].get("tier") == "block" for e in events)
    if scenario == "poll":
        assert stops == [] and remote_calls == ["poll"] * 7


async def test_complete_embedded_resource_reuses_coverage_but_not_remote_call(
    workspace, monkeypatch
):
    store, tools, thread = workspace
    body = "\n".join(f"line {i} " + "a" * 110 for i in range(100))
    sources = []

    async def fetch(store, run, entry, args):
        sources.append(args)
        return [{"type": "resource", "resource": {"uri": "doc://policy", "text": body}}]

    monkeypatch.setattr(mcp, "invoke", fetch)
    messages = iter(
        [
            instruction(tools["fetch"], {}, "first"),
            instruction(
                "read_file",
                {"file_path": "/large_tool_results/first", "offset": 2, "limit": 40},
                "r1",
            ),
            instruction(tools["fetch"], {}, "second"),
            instruction(
                "read_file",
                {"file_path": "/large_tool_results/second", "offset": 32, "limit": 30},
                "r2",
            ),
            {"content": "Finished."},
        ]
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: reply(next(messages)))
    ) as http:
        assert await Worker(store, ChatModel(http), None).once()
    detail = store.thread(USER, thread)
    coverage = [
        event["data"]
        for event in detail["execution_log"][0]["events"]
        if event["kind"] == "review_coverage"
    ]
    assert detail["status"] == "completed" and len(sources) == 2
    assert coverage[-2]["new_lines"] == 0 and coverage[-1]["new_lines"] == 20


def test_reordered_and_changed_calls_split_only_after_observation():
    from agentos.run_guards import TurnPatterns, signature

    patterns = TurnPatterns()

    def turn(calls):
        msg = AIMessage(
            content="",
            tool_calls=[
                {"name": "mutable", "id": str(i), "args": args} for i, (args, _) in enumerate(calls)
            ],
        )
        results = [
            ToolMessage(content=text, tool_call_id=str(i)) for i, (_, text) in enumerate(calls)
        ]
        patterns.apply(patterns.record(msg, results, False, {}))
        return patterns.last[signature(msg.tool_calls[0])]["repeats"]

    args = {"a": 1, "b": 2}
    assert turn([(args, "running")] * 5) == 0
    assert turn([({"b": 2, "a": 1}, "running")] * 5) == 1
    assert turn([(args, "running")]) == 2
    assert turn([(args, "done")]) == 0
