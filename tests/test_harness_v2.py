"""Tests for upgrade-agent-harness-v2 (HV2-01 through HV2-07)."""

import json
from itertools import pairwise
from pathlib import Path

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from agentos import deep_graph
from agentos import mcp_connections as mcp
from agentos.model_history import clear_old_tool_outputs, needs_semantic_compaction
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store

OWNER = {"id": "owner", "ws": "workspace"}


@pytest.fixture
def workspace(tmp_path: Path) -> Store:
    store = Store(Settings(tmp_path / "hv2.sqlite3", password="test"))
    store.initialize()
    return store


def _instruction(name: str, args: dict[str, object], call_id: str) -> dict[str, object]:
    return {
        "content": "",
        "tool_calls": [
            {
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }
        ],
    }


def _reply(msg: dict[str, object], prompt_tokens: int = 100) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"message": msg}],
            "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": 25},
        },
    )


def _setup_mcp_tool(workspace: Store, tool_name: str = "fetch_items") -> str:
    with workspace.connection(True) as db:
        db.execute(
            "INSERT INTO mcp_servers(id,ws,name,url,auth,github) VALUES('srv','workspace','Srv','http://localhost/mcp','anonymous',0)"
        )
    mcp.replace_catalog(
        workspace,
        "srv",
        [
            {
                "name": tool_name,
                "inputSchema": {"type": "object", "properties": {}},
                "annotations": {"readOnlyHint": True},
            }
        ],
    )
    return mcp.catalog(workspace, "workspace")[0]["id"]


def test_hv2_01_virtual_evidence_files_manifest_and_query_saved_evidence() -> None:
    records = [
        {
            "filename": f"src/mod_{i}.py",
            "status": "modified" if i % 2 == 0 else "added",
            "patch": "\n".join(f"+line {j} in mod_{i} " + ("x" * 60) for j in range(15)),
        }
        for i in range(10)
    ]
    raw = json.dumps(records)
    files_map = deep_graph.evidence_files("/large_tool_results/call1", raw)
    assert "/large_tool_results/manifest/call1.json" in files_map
    assert "/large_tool_results/raw/call1" in files_map
    assert "/large_tool_results/items/call1/001_src_mod_0.py.txt" in files_map
    manifest = json.loads(files_map["/large_tool_results/manifest/call1.json"])
    assert manifest["count"] == 10
    assert manifest["items"][0]["path"] == "/large_tool_results/items/call1/001_src_mod_0.py.txt"

    state_files = {k: {"content": v} for k, v in files_map.items()}
    # Empty key/filter returns manifest listing
    listed = deep_graph.query_saved_evidence(state_files, "/large_tool_results/call1", limit=3)
    assert "Manifest (10 items):" in listed
    assert "/large_tool_results/items/call1/001_src_mod_0.py.txt" in listed
    # Filter expression extracts only matching records
    filtered = deep_graph.query_saved_evidence(
        state_files, "/large_tool_results/call1", filter_expr="status=added,filename~mod_3"
    )
    assert "src/mod_3.py" in filtered
    assert "src/mod_0.py" not in filtered
    # Dot-path key lookup extracts a single field directly
    patch = deep_graph.query_saved_evidence(
        state_files, "/large_tool_results/call1", key="2.filename"
    )
    assert patch == "src/mod_2.py"


@pytest.mark.asyncio
async def test_hv2_01_query_saved_result_tool_end_to_end(workspace: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    tool_id = _setup_mcp_tool(workspace, "list_records")
    agent = workspace.save_agent(
        OWNER,
        {"name": "ManifestAgent", "instructions": "Inspect records.", "tools": [tool_id], "model": ""},
    )
    thread = workspace.enqueue(OWNER, "Find mod_7", "req-hv2-01", agent=agent["id"])["thread_id"]
    records = [
        {"name": f"mod_{i}", "state": "open" if i == 7 else "closed", "body": ("data_" * 120) + f"\nend_{i}"}
        for i in range(10)
    ]

    async def remote(store: Store, run: dict[str, object], entry: dict[str, object], args: dict[str, object]) -> object:
        return json.dumps(records)

    monkeypatch.setattr(mcp, "invoke", remote)
    calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        payload = json.loads(request.content)
        if calls == 1:
            return _reply(_instruction(tool_id, {}, "rec1"))
        if calls == 2:
            tool_msg = next(m for m in reversed(payload["messages"]) if m["role"] == "tool")
            assert "Manifest: /large_tool_results/manifest/rec1.json" in tool_msg["content"]
            assert "query_saved_result" in tool_msg["content"]
            return _reply(
                _instruction(
                    "query_saved_result",
                    {"path": "/large_tool_results/rec1", "filter_expr": "state=open"},
                    "q1",
                )
            )
        tool_msg = next(m for m in reversed(payload["messages"]) if m["role"] == "tool")
        assert "mod_7" in tool_msg["content"]
        return _reply({"content": "Found mod_7 via query_saved_result."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()

    detail = workspace.thread(OWNER, thread)
    assert detail["status"] == "completed"
    assert detail["messages"][-1]["text"] == "Found mod_7 via query_saved_result."


@pytest.mark.asyncio
@pytest.mark.raw_requests
async def test_hv2_02_visible_budget_every_turn_and_unverified_synthesis_clause(workspace: Store) -> None:
    agent = workspace.save_agent(
        OWNER,
        {"name": "BudgetVis", "instructions": "Be thorough.", "tools": [], "model": ""},
    )
    thread = workspace.enqueue(OWNER, "Check system", "req-hv2-02", agent=agent["id"])["thread_id"]
    seen_sys: list[str] = []
    first_text = ""
    closing_seen = ""

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal closing_seen, first_text
        payload = json.loads(request.content)
        seen_sys.append(payload["messages"][0]["content"])
        if len(seen_sys) == 1:
            first_text = payload["messages"][-1]["content"]
            return _reply(_instruction("ls", {}, "ls1"), prompt_tokens=1_500_000)
        closing_seen = payload["messages"][-1]["content"]
        return _reply({"content": "Done with explicit Unverified section."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()

    assert workspace.thread(OWNER, thread)["status"] == "completed"
    assert "[Budget: turn 0/64 (64 left) | input 0/1,500,000 (0%)]" in first_text
    assert first_text.startswith("Check system")
    assert "[Budget:" not in seen_sys[0]
    assert "Unverified / Low Confidence" in closing_seen
    assert "Do NOT present unverified" in closing_seen


def test_hv2_03_tier1_early_clearing_and_tier2_trigger() -> None:
    msgs: list[HumanMessage | AIMessage | ToolMessage] = [HumanMessage(content="Audit repo")]
    for i in range(6):
        msgs.append(
            AIMessage(
                id=f"turn-{i}",
                content="",
                tool_calls=[{"id": f"c{i}", "name": "read_file", "args": {"file_path": f"f{i}.py"}}],
            )
        )
        msgs.append(ToolMessage(content=("code_line\n" * 400), tool_call_id=f"c{i}", name="read_file"))
    # Window=2000 tokens -> 55% early budget ~3300 bytes -> clears oldest tool outputs while keeping last 2 intact
    cleared_msgs, cleared = clear_old_tool_outputs(list(msgs), window=2000, early_fraction=0.55)
    assert cleared >= 1
    assert "[Cleared old tool output" in cleared_msgs[2].text
    # Last two tool rounds stay untouched
    assert "code_line" in cleared_msgs[-1].text
    assert "code_line" in cleared_msgs[-3].text
    # When window is very small, Tier 2 semantic compaction trigger reports needed=True
    needed, evicted = needs_semantic_compaction(cleared_msgs, window=200, fraction=0.8)
    assert needed and evicted >= 2


@pytest.mark.asyncio
async def test_hv2_03_semantic_compaction_degraded_is_logged_and_falls_back(
    workspace: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agentos import deep_model

    # Force Tier 2 semantic compaction trigger with a failing 429 summary endpoint
    monkeypatch.setattr(deep_model, "needs_semantic_compaction", lambda msgs, w, f: (len(msgs) >= 3, 2))
    agent = workspace.save_agent(
        OWNER,
        {"name": "CompactDegrade", "instructions": "Check.", "tools": [], "model": ""},
    )
    thread = workspace.enqueue(OWNER, "Run deep check", "req-hv2-03", agent=agent["id"])["thread_id"]
    calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        payload = json.loads(request.content)
        # Semantic compaction request has stream=False and max_tokens=1536
        if payload.get("max_tokens") == 1536 and payload.get("stream") is False:
            return httpx.Response(429, text="rate limited", request=request)
        calls += 1
        if calls <= 4:
            return _reply(_instruction("ls", {}, f"ls{calls}"))
        return _reply({"content": "Completed after observable compaction degradation."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()

    detail = workspace.thread(OWNER, thread)
    assert detail["status"] == "completed"
    events = detail["execution_log"][0]["events"]
    degraded = [e["data"] for e in events if e["kind"] == "compaction_degraded"]
    assert len(degraded) >= 1
    assert degraded[0]["fallback"] == "tier1_deterministic"
    assert degraded[0]["error"] == "model_http_429"


@pytest.mark.asyncio
async def test_hv2_04_default_child_limit_four_and_structured_guidance(workspace: Store) -> None:
    agent = workspace.save_agent(
        OWNER,
        {"name": "ParallelLead", "instructions": "Split work.", "tools": [], "model": ""},
    )
    thread = workspace.enqueue(OWNER, "Split into 4", "req-hv2-04", agent=agent["id"])["thread_id"]

    def respond(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        tool_descs = json.dumps(payload.get("tools") or [])
        assert "Confirmed Findings" in tool_descs
        return _reply(
            _instruction(
                "delegate_contexts",
                {"briefs": ["Slice A", "Slice B", "Slice C", "Slice D"]},
                "del4",
            )
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()

    detail = workspace.thread(OWNER, thread)
    assert detail["status"] == "awaiting_children"
    events = detail["execution_log"][0]["events"]
    delegated = next(e["data"] for e in events if e["kind"] == "delegated")
    assert delegated["child_limit"] == 4
    assert delegated["count"] == 4
    assert delegated["pending"] == []


@pytest.mark.asyncio
@pytest.mark.raw_requests
async def test_hv2_05_changing_status_keeps_the_request_prefix(
    workspace: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool_id = _setup_mcp_tool(workspace)
    agent = workspace.save_agent(
        OWNER, {"name": "Cache", "instructions": "Read.", "tools": [tool_id], "model": ""}
    )
    thread = workspace.enqueue(OWNER, "Compare the items", "req-hv2-05", agent=agent["id"])["thread_id"]

    async def remote(store: Store, run: dict[str, object], entry: dict[str, object], args: dict[str, object]) -> object:
        return "short document"

    monkeypatch.setattr(mcp, "invoke", remote)
    bodies: list[dict[str, list[dict[str, str]]]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        if len(bodies) < 5:
            return _reply(_instruction(tool_id, {"n": len(bodies)}, f"c{len(bodies)}"))
        return _reply({"content": "Is the comparison complete?"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()

    # The trailing status must not turn an answer after tool results into an interrupt.
    detail = workspace.thread(OWNER, thread)
    assert detail["status"] == "completed"
    assert "[Budget:" not in str(detail["messages"])
    assert len({body["messages"][0]["content"] for body in bodies}) == 1
    assert len({json.dumps(body["tools"]) for body in bodies}) == 1
    for turn, body in enumerate(bodies):
        status = body["messages"][-1]
        assert status["role"] == "user" and f"[Budget: turn {turn}/64" in status["content"]
        assert not any("[Budget:" in m["content"] for m in body["messages"] if m["role"] == "tool")
    histories = [body["messages"][:-1] for body in bodies[1:]]
    for before, after in pairwise(histories):
        assert after[: len(before)] == before


def test_hv2_06_clearing_boundary_stays_fixed_between_batches() -> None:
    msgs: list[HumanMessage | AIMessage | ToolMessage] = [HumanMessage(content="Audit")]
    requests = []
    for i in range(40):
        msgs.append(
            AIMessage(id=f"t{i}", content="", tool_calls=[{"id": f"c{i}", "name": "read_file", "args": {}}])
        )
        msgs.append(ToolMessage(content="x" * 3000, tool_call_id=f"c{i}", name="read_file"))
        projected, _ = clear_old_tool_outputs(list(msgs), window=20_000)
        assert [m.text for m in projected[-4:]] == [m.text for m in msgs[-4:]]
        requests.append([m.text for m in projected])
    sizes = [sum(map(len, texts)) for texts in requests]
    rewrites = [
        i for i in range(1, len(requests))
        if requests[i][: len(requests[i - 1])] != requests[i - 1]
    ]
    # Each batch frees 15% of a 60,000-byte window, room for at least two further turns.
    assert len(rewrites) >= 2
    assert all(later - earlier >= 3 for earlier, later in pairwise(rewrites))
    assert all(sizes[i] <= 20_000 * 3 * 0.41 for i in rewrites)


@pytest.mark.asyncio
@pytest.mark.parametrize("large", [False, True])
async def test_hv2_07_parent_synthesis_has_no_second_review_tools(workspace: Store, large: bool) -> None:
    agent = workspace.save_agent(
        OWNER, {"name": "Merge", "instructions": "Review.", "tools": [], "model": ""}
    )
    thread = workspace.enqueue(OWNER, "Review two slices", "req-hv2-07", agent=agent["id"])["thread_id"]
    bodies: list[dict[str, list[dict[str, object]]]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        if len(bodies) == 1:
            return _reply(_instruction("delegate_contexts", {"briefs": ["A", "B"]}, "split"))
        if large and len(bodies) == 2 and "Saved evidence:" in str(bodies[1]["messages"]):
            return _reply({"content": "", "tool_calls": [
                _instruction("query_saved_result", {
                    "path": "/large_tool_results/split", "key": f"{i}.answer",
                }, f"answer{i}")["tool_calls"][0] for i in range(2)
            ]})
        return _reply({"content": "Merged."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        worker = Worker(workspace, ChatModel(http), None)
        assert await worker.once()
        for i in range(2):
            child = workspace.claim()
            assert child is not None
            workspace.finish(child, "completed", f"Finding-{i} " + ("a" * 4000 if large else ""))
        assert await Worker(workspace, ChatModel(http), None).once()

    assert workspace.thread(OWNER, thread)["status"] == "completed"

    def names(body: dict[str, list[dict[str, object]]]) -> set[str]:
        return {str(item["function"]["name"]) for item in body["tools"]}  # type: ignore[index]

    assert {"task", "delegate_contexts"} <= names(bodies[0])
    assert "read_child_evidence" in names(bodies[1])
    assert not {"task", "delegate_contexts"} & names(bodies[1])
    assert "Merge and deduplicate" in str(bodies[1]["messages"][0]["content"])


    assert "not a valid tool" not in str(bodies[1]["messages"])
    for i in range(2):
        assert f"Finding-{i}" in str(bodies[-1]["messages"])
    for body in bodies[1:]:
        assert not {"task", "delegate_contexts"} & names(body)


@pytest.mark.raw_requests
@pytest.mark.asyncio
@pytest.mark.parametrize("lookup", ["mixed", "missing", "overlap"])
async def test_saved_collection_receipts_and_progress(workspace, monkeypatch, lookup):
    tool_id = _setup_mcp_tool(workspace)
    agent = workspace.save_agent(OWNER, {
        "name": "Sampler", "instructions": "Sample records.", "tools": [tool_id], "model": "",
    })
    thread = workspace.enqueue(OWNER, "Read records", "sample", agent=agent["id"])["thread_id"]

    async def remote(*args):
        return json.dumps([{"name": str(i), "body": "test " * 400} for i in range(10)])

    monkeypatch.setattr(mcp, "invoke", remote)
    history = []
    path = "/large_tool_results/first"

    def respond(request):
        payload = json.loads(request.content)
        history.append(payload["messages"])
        turn = len(history)
        if turn == 1:
            return _reply(_instruction(tool_id, {}, "first"))
        if lookup == "missing" and payload.get("tools") and turn <= 6:
            return _reply(_instruction("query_saved_result", {
                "path": path, "key": f"0.unknown{turn}",
            }, f"missing{turn}"))
        if lookup == "overlap" and turn <= 3:
            item = "/large_tool_results/items/first/002_1.txt"
            return _reply(_instruction("read_file", {
                "file_path": item if turn == 2 else path,
                "offset": 0 if turn == 2 else 3, "limit": 2,
            }, f"read{turn}"))
        if lookup == "mixed" and turn == 2:
            batch = [
                _instruction("read_file", {"file_path": path, "limit": 2}, "read1"),
                _instruction("query_saved_result", {"path": path, "key": "0.name"}, "lookup"),
                _instruction("read_file", {"file_path": path, "offset": 2, "limit": 2}, "read2"),
            ]
            return _reply({"content": "", "tool_calls": [c["tool_calls"][0] for c in batch]})
        return _reply({"content": "Summary"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()
    assert workspace.thread(OWNER, thread)["status"] == "completed"
    with workspace.connection() as db:
        calls = [r[0] for r in db.execute("select call_id from tool_calls order by seq")]
        progress = [json.loads(r[0]) for r in db.execute(
            "select data from run_events where kind='review_coverage' order by seq"
        )]
    if lookup == "mixed":
        assert calls == ["first", "read1", "lookup", "read2"]
        assert history[1][:-1] == history[2][:len(history[1]) - 1]
        assert progress[0]["ranges"] == {}
        assert progress[1]["ranges"][path] == [[1, 5]]
    elif lookup == "overlap":
        assert progress[1]["ranges"] == {path: [[4, 6]]}
        assert progress[2]["ranges"] == {}
        assert progress[2]["streak"] == 1
    else:
        assert [p["streak"] for p in progress] == [0, 1, 2, 3]
        with workspace.connection() as db:
            assert db.execute("select count(*) from tool_calls where status='failed'").fetchone()[0] == 3


def test_manifest_overflow_has_a_readable_window():
    path = "/large_tool_results/list"
    files = deep_graph.evidence_files(path, json.dumps([{"name": str(i), "body": "x" * 100} for i in range(201)]))
    last = json.loads(files["/large_tool_results/manifest/list.json"])["items"][-1]
    assert last["path"] in files
    assert "[201/201]" in files[last["path"]].splitlines()[last["offset"]]


@pytest.mark.asyncio
async def test_semantic_compaction_keeps_exchanges_and_meters_usage(workspace):
    from unittest.mock import Mock

    from langchain_core.messages import SystemMessage

    from agentos.deep_model import MeteredChatModel

    store = Mock(connection=workspace.connection)
    turns = [SystemMessage(content="S"), HumanMessage(content="Keep this instruction")]
    for i in range(4):
        ids = [f"{i}call{n}" for n in range(4)]
        turns.append(AIMessage(id=str(i), content="", tool_calls=[
            {"name": "read_file", "args": {}, "id": cid} for cid in ids
        ], additional_kwargs={"reasoning_content": "x" * 46000}))
        turns.extend(ToolMessage(content="e" * 13000, tool_call_id=cid) for cid in ids)
    assert needs_semantic_compaction(turns, 128000, 0.8) == (True, 2)
    async with httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: _reply({"content": "Summary"})
    )) as client:
        model = MeteredChatModel.model_construct(
            http=client, run={"tools": []}, store=store, model_name="sample", api_key=None,
        )

        async def compact():
            return await model._try_semantic_compaction(turns, 2, {"model": "sample", "ws": "workspace"}, "https://test", {})

        out = await compact()
        assert out[:2] == turns[:2] and out[3:] == turns[-10:]
        assert await compact() == out
        assert store.model_call.call_count == 1
        assert store.model_call.call_args.args[3:5] == (100, 25)
        turns[3] = ToolMessage(content="different", tool_call_id="0call0")
        await compact()
        assert store.model_call.call_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("partial_call", [False, True])
async def test_length_never_completes_a_partial_answer(workspace, stream, partial_call):
    agent = workspace.save_agent(OWNER, {
        "name": "Sampler", "instructions": "Answer.", "tools": [], "model": "",
    })
    thread = workspace.enqueue(OWNER, "Read records", "sample", agent=agent["id"])["thread_id"]

    def respond(request):
        fragment = {"content": "Partial"}
        if partial_call:
            fragment["tool_calls"] = [{"id": "partial", "index": 0, "type": "function",
                                       "function": {"name": "read_file", "arguments": "{"}}]
        choice = {"finish_reason": "length", "delta" if stream else "message": fragment}
        data = {"choices": [choice], "usage": {"prompt_tokens": 99, "completion_tokens": 33}}
        if stream:
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  text=f"data: {json.dumps(data)}\n\ndata: [DONE]\n\n")
        return httpx.Response(200, json=data)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()
    detail = workspace.thread(OWNER, thread)
    assert detail["status"] == "failed"
    assert "model_output_truncated" in str(detail) and "Partial" in str(detail)
    with workspace.connection() as db:
        assert db.execute("select count(*) from model_calls").fetchone()[0] == 1
        assert db.execute("select count(*) from tool_calls").fetchone()[0] == 0


@pytest.mark.asyncio
async def test_changing_inline_results_keep_collecting(workspace, monkeypatch):
    _setup_mcp_tool(workspace)
    mcp.replace_catalog(workspace, "srv", [{
        "name": n, "inputSchema": {"type": "object", "properties": {"page": {"type": "integer"}}},
        "annotations": {"readOnlyHint": True},
    } for n in ["first", "second"]])
    ids = [i["id"] for i in mcp.catalog(workspace, "workspace")]
    agent = workspace.save_agent(OWNER, {
        "name": "Sample", "instructions": "Answer.", "tools": ids, "model": "",
    })
    workspace.enqueue(OWNER, "list findings", "abc", agent=agent["id"])

    async def remote(*args):
        return {"result": str(args[-1]), "tool": args[-2]["id"]}

    monkeypatch.setattr(mcp, "invoke", remote)
    turn = 0

    def respond(request):
        nonlocal turn
        turn += 1
        if turn <= 5 and json.loads(request.content).get("tools"):
            return _reply({"content": "", "tool_calls": [
                _instruction(i, {"page": turn}, i + str(turn))["tool_calls"][0] for i in ids
            ]})
        return _reply({"content": "summary"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()
    assert turn == 6


@pytest.mark.asyncio
async def test_declined_delegation_replays_only_interrupted_sibling(workspace):
    import asyncio

    agent = workspace.save_agent(OWNER, {
        "name": "Reader", "instructions": "Compare", "tools": [], "model": "",
    })
    task = workspace.enqueue(OWNER, "Compare samples", "declined", agent=agent["id"])
    batch = [
        _instruction("write_file", {"file_path": "/working_notes.md", "content": "Checked A"}, "notes"),
        _instruction("delegate_contexts", {"briefs": ["Read /large_tool_results/a", "Read B"]}, "split"),
        _instruction("ls", {"path": "/"}, "listing"),
    ]
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            return _reply({"content": "", "tool_calls": [c["tool_calls"][0] for c in batch]})
        return _reply({"content": "Completed by parent"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        await asyncio.wait_for(Worker(workspace, ChatModel(http), None).once(), timeout=4)
    assert workspace.thread(OWNER, task["thread_id"])["status"] == "completed"
    assert [m["tool_call_id"] for m in requests[1]["messages"] if m["role"] == "tool"] == [
        "notes", "split", "listing",
    ]
    with workspace.connection() as db:
        assert db.execute("select count(*) from run_events where kind='delegation_declined'").fetchone()[0] == 1
        assert [r[0] for r in db.execute("select call_id from tool_calls order by seq")] == [
            "notes", "listing",
        ]
