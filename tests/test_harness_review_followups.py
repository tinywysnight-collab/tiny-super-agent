import asyncio
import json
from contextlib import asynccontextmanager

import httpx
import pytest
from langchain_core.messages import AIMessage
from mcp.types import CallToolResult, TextContent
from test_deep_worker import instruction, reply
from test_workspace_delegation_graph import OWNER, define

from agentos import deep_graph, model_recovery, model_stream, pending_writes
from agentos import mcp_connections as mcp
from agentos.evidence_harness import EvidenceHarness
from agentos.runtime import ChatModel, Worker
from agentos.store import Problem, Settings, Store
from agentos.tool_batch import ToolBatch, before_receipt


@pytest.fixture
def workspace(tmp_path):
    store = Store(Settings(tmp_path / "followups.sqlite", password="test"))
    store.initialize()
    return store


def tools_for(store, github, *tools):
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO mcp_servers(id,ws,name,url,auth,github)
                    VALUES('test','workspace','Test','http://localhost/mcp','anonymous',?)""",
            (github,),
        )
    mcp.replace_catalog(
        store,
        "test",
        [
            {
                "name": name,
                "inputSchema": {"type": "object"},
                "annotations": {"readOnlyHint": readonly},
            }
            for name, readonly in tools
        ],
    )
    return {row["name"]: row for row in mcp.catalog(store, "workspace")}


def serve(monkeypatch, client):
    @asynccontextmanager
    async def session(url, token):
        yield client, None

    monkeypatch.setattr(mcp, "session", session)


async def test_ticket_acknowledgement_lost_and_worker_replaced(workspace, monkeypatch):
    store = workspace
    entries = tools_for(store, False, ("ticket", False), ("status", True))
    tid = entries["ticket"]["id"]
    agent = define(store, "Desk", tools=[e["id"] for e in entries.values()])
    thread = store.enqueue(OWNER, "Open Cedar", "create", agent=agent["id"])["thread_id"]
    calls = []

    class Client:
        async def call_tool(self, name, args, *, meta=None):
            calls.append((name, args))
            raise httpx.ReadTimeout("response lost")

    serve(monkeypatch, Client())

    async def run(args):
        messages = iter([instruction(tid, args, "submit"), {"content": "No receipt."}])
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda req: reply(next(messages)))
        ) as http:
            assert await Worker(Store(store.cfg), ChatModel(http), None).once()
        detail = store.thread(OWNER, thread)
        assert detail["status"] == "failed"
        assert detail["messages"][-1]["text"] == "tool_outcome_unknown"
        assert detail["calls"][-1]["result"]["error"] == "tool_outcome_unknown"

    await run({"name": "Cedar", "priority": 2})
    store.enqueue(OWNER, "Try again", "again", thread=thread)
    await run({"priority": 2, "name": "Cedar"})
    assert len(calls) == 1


async def test_read_and_refused_write_can_be_retried(workspace, monkeypatch):
    entries = tools_for(workspace, False, ("ticket", False), ("status", True))
    agent = define(workspace, "Desk", tools=[entry["id"] for entry in entries.values()])
    workspace.enqueue(OWNER, "Check ticket", "start", agent=agent["id"])
    run = workspace.claim()
    attempts = []

    class Client:
        async def call_tool(self, name, args, *, meta=None):
            attempts.append(name)
            if attempts.count(name) == 1:
                if name == "status":
                    raise Problem(502, "mcp_request_failed")
                raise Problem(403, "mcp_access_denied")
            return CallToolResult(content=[], structuredContent={"ok": True})

    serve(monkeypatch, Client())
    for name, error in [("status", "mcp_request_failed"), ("ticket", "mcp_access_denied")]:
        with pytest.raises(Problem, match=error):
            await mcp.invoke(workspace, run, entries[name], {})
        assert await mcp.invoke(workspace, run, entries[name], {}) == {"ok": True}
    assert attempts == ["status", "status", "ticket", "ticket"]


@pytest.mark.parametrize("repeated", [True, False])
async def test_comment_lookup_cannot_loop(workspace, monkeypatch, repeated):
    store = workspace
    entries = tools_for(store, True, ("add_issue_comment", False), ("pull_request_read", True))
    agent = define(store, "Publisher", tools=[e["id"] for e in entries.values()])
    store.enqueue(OWNER, "Submit", "create", agent=agent["id"])
    run = store.claim()
    posts, pages = [], []
    visible = False

    class Client:
        async def call_tool(self, name, args, *, meta=None):
            if name == "add_issue_comment":
                posts.append(args["body"])
                raise Problem(502, "mcp_request_failed")
            pages.append(args["page"])
            assert len(pages) <= 11, "unbounded reconciliation"
            start = 0 if repeated else args["page"] * 100
            comments = [{"id": start + i, "body": "old"} for i in range(100)]
            if visible:
                comments[0] = {"id": 25, "body": posts[0]}
            return CallToolResult(content=[], structuredContent={"comments": comments})

    serve(monkeypatch, Client())
    args = {"owner": "demo", "repo": "docs", "number": 1, "body": "Checked"}

    async def submit():
        return await mcp.invoke(store, run, entries["add_issue_comment"], args)

    with pytest.raises(Problem, match="publication_unconfirmed"):
        await submit()
    assert pages == list(range(1, 3 if repeated else 11))
    visible = True
    assert (await submit())["comment_id"] == 25 and len(posts) == 1


async def test_parent_delivers_inventory_sentence(workspace, monkeypatch):
    store = workspace
    entries = tools_for(store, False, ("inventory", True), ("shipping", True))
    children = [define(store, name, tools=[row["id"]]) for name, row in entries.items()]
    parent = define(store, "Coordinator", delegates=[c["id"] for c in children])
    thread = store.enqueue(
        OWNER, "Give me stock and delivery in one sentence.", "start", agent=parent["id"]
    )["thread_id"]
    facts = {"inventory": "12 units", "shipping": "Monday"}
    sentence = "The 12 units arrive on Monday."
    prompts = []

    async def invoke(store, run, entry, args):
        return facts[entry["name"]]

    monkeypatch.setattr(mcp, "invoke", invoke)

    def respond(request):
        data = json.loads(request.content)
        model = data["model"]
        if model in facts:
            if data["messages"][-1]["role"] == "tool":
                return reply({"content": facts[model]})
            return reply(instruction(entries[model]["id"], {}, model))
        if data["messages"][-1]["role"] == "tool":
            prompts.append(data["messages"])
            return reply({"content": sentence})
        jobs = [
            {
                "agent_id": c["id"],
                "brief": "Get " + c["name"],
                "required_tools": [entries[c["name"]]["id"]],
            }
            for c in children
        ]
        return reply(instruction("delegate_to_agents", {"assignments": jobs}, "dispatch"))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        worker = Worker(store, ChatModel(http), None)
        for _ in range(4):
            assert await worker.once()
    assert len(prompts) == 1
    assert "each direct README" not in prompts[0][0]["content"]
    assert all(fact in str(prompts[0][-1]) for fact in facts.values())
    assert store.thread(OWNER, thread)["messages"][-1]["text"] == sentence


async def test_forced_translation_keeps_json(workspace):
    thread = workspace.enqueue(
        OWNER, "Translate hello to French as JSON.", "start", agent="general"
    )["thread_id"]
    requests = []

    def respond(request):
        data = json.loads(request.content)
        requests.append(data)
        if len(requests) == 1:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": instruction("ls", {}, "unused")}],
                    "usage": {"prompt_tokens": 1_500_000},
                },
            )
        return reply({"content": '{"translation":"bonjour"}'})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()
    detail = workspace.thread(OWNER, thread)
    assert len(requests) == 2 and not requests[-1].get("tools") and not detail["calls"]
    assert "scope actually assessed" not in requests[-1]["messages"][0]["content"]
    assert json.loads(detail["messages"][-1]["text"]) == {"translation": "bonjour"}
    assert any("1,500,000" in m["text"] for m in detail["messages"][:-1])


@pytest.mark.asyncio
async def test_har40_retried_generation_not_truncated_by_retry_budget(workspace, monkeypatch):
    monkeypatch.setattr(model_recovery, "RETRY_SECONDS", 0.05)
    monkeypatch.setattr(model_recovery, "retry_delay", lambda *_: 0.01)
    agent = define(workspace, "Reviewer", [])
    thread = workspace.enqueue(OWNER, "review this", "req-har40", agent=agent["id"])["thread_id"]
    attempts = 0

    async def respond(request):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, text="rate limited", request=request)
        await asyncio.sleep(0.08)
        return reply({"content": "completed after retry"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()
    detail = workspace.thread(OWNER, thread)
    assert detail["status"] == "completed"
    assert detail["messages"][-1]["text"] == "completed after retry"
    assert attempts == 2


@pytest.mark.asyncio
async def test_har40_sse_eof_flush_and_missing_tool_index():
    sse = (
        'data: {"id":"c1","model":"m1","choices":[{"index":0,"delta":'
        '{"tool_calls":[{"id":"tc1","function":{"name":"read_file","arguments":"{\\"a\\":1}"}}]}}]}\n\n'
        'data: {"id":"c1","model":"m1","choices":[{"index":0,"delta":{},"finish_reason":"tool_calls"}],'
        '"usage":{"prompt_tokens":10,"completion_tokens":5}}'
    )

    async def respond(request):
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=sse.encode(),
            request=request,
        )

    timing: dict[str, object] = {}
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        data = await model_stream.completion(http, "http://test/chat/completions", {}, {}, timing)
    assert data["choices"][0]["finish_reason"] == "tool_calls"
    assert data["choices"][0]["message"]["tool_calls"][0]["function"]["name"] == "read_file"
    assert data["usage"] == {"prompt_tokens": 10, "completion_tokens": 5}


@pytest.mark.asyncio
async def test_har41_concurrent_mcp_session_teardown_and_batch_cancellation(workspace, monkeypatch):
    opened = 0
    closed = 0
    sibling_entered = asyncio.Event()
    allow_sibling = asyncio.Event()

    @asynccontextmanager
    async def fake_session(url, token):
        nonlocal opened, closed
        opened += 1
        session_num = opened
        try:
            yield session_num, None
        finally:
            closed += 1
            if session_num == 1:
                raise RuntimeError("teardown failure")

    monkeypatch.setattr(mcp, "session", fake_session)
    agent = define(workspace, "Concurrent", [])
    workspace.enqueue(OWNER, "check", "req-har41", agent=agent["id"])
    run = workspace.claim()
    assert run is not None
    srv = {"id": "srv1", "url": "http://localhost/mcp"}

    async def call_one():
        async with mcp.execution_client(workspace, run, srv, OWNER["id"], "rev1", None):
            await sibling_entered.wait()
            req = httpx.Request("POST", srv["url"])
            raise httpx.HTTPStatusError("unauth", request=req, response=httpx.Response(401, request=req))

    async def call_two():
        async with mcp.execution_client(workspace, run, srv, OWNER["id"], "rev1", None) as client:
            sibling_entered.set()
            await allow_sibling.wait()
            assert closed == 0
            return client

    async with mcp.run_sessions():
        t2 = asyncio.create_task(call_two())
        await sibling_entered.wait()
        with pytest.raises(Problem) as exc_info:
            await call_one()
        assert exc_info.value.code == "mcp_connection_required"
        assert closed == 0
        allow_sibling.set()
        assert await t2 == 1
        assert closed == 1
        async with mcp.execution_client(workspace, run, srv, OWNER["id"], "rev1", None) as client:
            assert client == 2
    assert closed == 2

    # ToolBatch cancellation must still unblock later slots.
    batch = ToolBatch({"read_file"}, serial=False)
    msg = AIMessage(
        content="",
        id="turn-1",
        tool_calls=[
            {"id": "c0", "name": "read_file", "args": {}},
            {"id": "c1", "name": "read_file", "args": {}},
            {"id": "c2", "name": "read_file", "args": {}},
        ],
    )
    hold0 = asyncio.Event()
    slot1_waiting = asyncio.Event()

    async def slot0():
        async with batch.slot(msg, "c0", 1):
            await hold0.wait()

    async def slot1():
        async with batch.slot(msg, "c1", 1):
            slot1_waiting.set()

    async def slot2():
        async with batch.slot(msg, "c2", 1):
            await before_receipt()
            return "ok"

    task0 = asyncio.create_task(slot0())
    task1 = asyncio.create_task(slot1())
    task2 = asyncio.create_task(slot2())
    await slot1_waiting.wait()
    await asyncio.sleep(0)
    task1.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task1
    hold0.set()
    await task0
    assert await asyncio.wait_for(task2, timeout=1.0) == "ok"


@pytest.mark.asyncio
async def test_har42_rejected_publication_releases_marker_and_gateway_5xx_fences_plugin(
    workspace, monkeypatch
):
    tools = tools_for(workspace, 1, ("add_issue_comment", False))
    comment_tool = tools["add_issue_comment"]
    agent = define(workspace, "Publisher", [comment_tool["id"]])
    workspace.enqueue(OWNER, "comment", "req-har42", agent=agent["id"])
    run = workspace.claim()
    assert run is not None
    calls = 0

    class Client:
        async def call_tool(self, name, args, meta=None):
            nonlocal calls
            calls += 1
            if calls == 1:
                return CallToolResult(
                    content=[TextContent(type="text", text="Validation failed: body too long")],
                    isError=True,
                )
            return CallToolResult(content=[TextContent(type="text", text='{"id":99}')], isError=False)

    serve(monkeypatch, Client())
    args = {"owner": "acme", "repo": "app", "issue_number": 7, "body": "LGTM"}
    with pytest.raises(Problem) as exc_info:
        await mcp.invoke(workspace, run, comment_tool, args)
    assert exc_info.value.code == "mcp_tool_failed"
    result = await mcp.invoke(workspace, run, comment_tool, args)
    assert result == [{"type": "text", "text": '{"id":99}'}]
    assert calls == 2

    # Plugin 502/504 keeps fence as tool_outcome_unknown; 422 releases fence.
    for code in (502, 504):
        dispatch, norm = pending_writes.Dispatch.prepare(
            run, {"id": f"plugin_{code}", "read_only": False}, {"x": code}, "rev"
        )

        async def fail_gateway(name, payload, status=code):
            req = httpx.Request("POST", "http://plugin.local")
            raise httpx.HTTPStatusError("gw", request=req, response=httpx.Response(status, request=req))

        with pytest.raises(Problem) as gw_exc:
            await pending_writes.call_plugin(workspace, run, f"plugin_{code}", dispatch, norm, fail_gateway)
        assert gw_exc.value.code == "tool_outcome_unknown"
        with workspace.connection() as db:
            assert db.execute(
                "SELECT COUNT(*) FROM pending_tool_writes WHERE task=? AND tool=?",
                (run["task"], f"plugin_{code}"),
            ).fetchone()[0] == 1

    dispatch422, norm422 = pending_writes.Dispatch.prepare(
        run, {"id": "plugin_422", "read_only": False}, {"x": 422}, "rev"
    )

    async def fail_422(name, payload):
        req = httpx.Request("POST", "http://plugin.local")
        raise httpx.HTTPStatusError("bad", request=req, response=httpx.Response(422, request=req))

    with pytest.raises(httpx.HTTPStatusError):
        await pending_writes.call_plugin(workspace, run, "plugin_422", dispatch422, norm422, fail_422)
    with workspace.connection() as db:
        assert db.execute(
            "SELECT COUNT(*) FROM pending_tool_writes WHERE task=? AND tool=?",
            (run["task"], "plugin_422"),
        ).fetchone()[0] == 0


def test_har43_evidence_preview_guidance_and_builtin_readonly(workspace):
    preview = deep_graph.evidence_preview("/large_tool_results/doc1", "line\n" * 2000, has_raw=True)
    assert preview.startswith("Saved evidence: /large_tool_results/doc1 (2001 lines).")
    assert "offset=" in preview
    assert "limit=300" in preview
    assert "Raw JSON (only if needed): /large_tool_results/raw/doc1." in preview

    agent = define(workspace, "Reader", [])
    workspace.enqueue(OWNER, "read", "req-har43", agent=agent["id"])
    run = workspace.claim()
    assert run is not None
    harness = EvidenceHarness(workspace, run, set(), {"weather", "github_readme"})

    class FakeReq:
        def __init__(self, name):
            self.tool_call = {"name": name, "args": {}, "id": f"id-{name}"}
            self.state = {"messages": [AIMessage(content="", id="m1")]}

    for tool_name in ("weather", "github_readme", "read_child_evidence"):
        assert harness.dispatch_decision(FakeReq(tool_name)) == "dispatch_read"


@pytest.mark.asyncio
async def test_har44_no_github_literals_in_harness_and_no_framework_summarization_call(
    workspace, monkeypatch
):
    from pathlib import Path

    root = Path(deep_graph.__file__).resolve().parent
    banned = ("github", "pull_request", "issue_comment", "head_sha", "pullnumber")
    for module_name in ("evidence_harness.py", "model_history.py", "run_guards.py"):
        source = (root / module_name).read_text().lower()
        for word in banned:
            assert word not in source, f"Found {word!r} in {module_name}"

    tools = tools_for(workspace, 0, ("fetch_chunk", True))
    fetch = tools["fetch_chunk"]
    agent = define(workspace, "Analyst", [fetch["id"]])
    thread = workspace.enqueue(OWNER, "Analyze all chunks", "req-har44", agent=agent["id"])[
        "thread_id"
    ]
    big_page = "\n".join(f"row {i}: " + ("value_" * 20) for i in range(4500))

    async def remote(store, run, entry, args):
        return big_page

    monkeypatch.setattr(mcp, "invoke", remote)
    requests = []

    def respond(request):
        payload = json.loads(request.content)
        requests.append(payload)
        turn = len(requests)
        # Read 29 large 180-line windows (~24KB each -> >700KB uncompacted state["messages"])
        if turn == 1:
            return reply(instruction(fetch["id"], {}, "chunk0"))
        if turn <= 30:
            offset = ((turn - 2) * 120) % 4200
            return reply(
                instruction(
                    "read_file",
                    {"file_path": "/large_tool_results/chunk0", "offset": offset, "limit": 180},
                    f"rd_{turn}",
                )
            )
        return reply({"content": "Analysis complete."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()
    detail = workspace.thread(OWNER, thread)
    assert detail["status"] == "completed"
    # Framework SummarizationMiddleware sends a hidden tools=[] request; none may occur.
    assert all(req.get("tools") for req in requests)


def test_har45_provider_neutral_multi_record_unpacking_and_line_offset_index():
    import re

    records = [
        {
            "record_id": f"REC-{i:03d}",
            "severity": "high" if i % 10 == 0 else "low",
            "details": f"section {i}\nalpha_{i}\nbeta_{i}",
        }
        for i in range(250)
    ]
    raw_json = json.dumps(records, ensure_ascii=False)
    files = deep_graph.evidence_files("/large_tool_results/batch1", raw_json)
    assert files["/large_tool_results/raw/batch1"] == raw_json
    index_path = "/large_tool_results/index/batch1"
    assert index_path in files
    index_lines = files[index_path].splitlines()
    assert len(index_lines) == 250
    entry_143 = index_lines[142]
    assert "REC-142" in entry_143
    m = re.search(r"offset=(\d+)\s+lines=(\d+)", entry_143)
    assert m is not None
    offset, count = int(m.group(1)), int(m.group(2))
    rendered_lines = files["/large_tool_results/batch1"].splitlines()
    window = "\n".join(rendered_lines[offset : offset + count])
    assert "REC-142" in window and "\nalpha_142\nbeta_142" in window

    preview = deep_graph.evidence_preview(
        "/large_tool_results/batch1",
        files["/large_tool_results/batch1"],
        has_raw=True,
        index_path=index_path,
        item_count=250,
    )
    assert index_path in preview and "250" in preview and len(preview) < 900

    # Wrapper dict with metadata + records list (>6KB), and single multi-field dict with multiline text
    wrapped = json.dumps({"cursor": "c2", "total": 100, "entries": records[:100]})
    wfiles = deep_graph.evidence_files("/large_tool_results/wrapped", wrapped)
    assert "/large_tool_results/index/wrapped" in wfiles
    assert "cursor" in wfiles["/large_tool_results/wrapped"]

    single = json.dumps({"doc_id": "D9", "owner": "team", "body": "\n".join(f"L{i}" for i in range(1500))})
    sfiles = deep_graph.evidence_files("/large_tool_results/single", single)
    assert len(sfiles["/large_tool_results/single"].splitlines()) >= 1500


def test_har46_local_readers_exempt_from_default_limit_two_tier_compaction_and_bounded_gaps(
    workspace,
):
    from langchain_core.messages import HumanMessage, ToolMessage

    from agentos.model_history import compact_history

    agent = define(workspace, "BatchReader", [])
    workspace.enqueue(OWNER, "read many", "req-har46a", agent=agent["id"])
    run = workspace.claim()
    assert run is not None
    harness = EvidenceHarness(workspace, run, set())

    class FakeReq:
        def __init__(self, name, idx):
            self.tool_call = {"name": name, "args": {"i": idx}, "id": f"c-{idx}"}
            self.state = {"messages": [AIMessage(content="", id=f"m-{idx}")]}

    for idx in range(72):
        assert harness.dispatch_decision(FakeReq("read_file", idx)) == "dispatch_read"

    # Explicit per-tool limit on read_file is still honored
    capped_run = dict(run, id=run["id"], harness_limits={"tool_call_limits": {"read_file": 3}})
    capped = EvidenceHarness(workspace, capped_run, set())
    assert "Dispatch limit reached" in capped.dispatch_decision(FakeReq("read_file", 99))

    # Two-tier compaction for 45 turns x 8 parallel tool calls (360 ToolMessages)
    messages = [HumanMessage("Audit all 360 modules.")]
    for turn in range(45):
        tcs = [
            {"name": "read_file", "args": {"file_path": f"/large_tool_results/f{turn}_{k}"}, "id": f"tc_{turn}_{k}"}
            for k in range(8)
        ]
        messages.append(AIMessage(content="", id=f"turn_{turn}", tool_calls=tcs))
        for k in range(8):
            messages.append(
                ToolMessage(
                    content=f"Module {turn}_{k}\n" + ("code line\n" * 350),
                    tool_call_id=f"tc_{turn}_{k}",
                    name="read_file",
                    additional_kwargs={"evidence_path": f"/large_tool_results/f{turn}_{k}"},
                )
            )
    projected, compacted = compact_history(messages, 16_000, 0.5)
    assert compacted >= 40
    # Latest turn (8 messages, ~28KB) stays intact; all 352 older tool messages shrink from >1.2MB to <30KB.
    older_bytes = sum(len(m.text.encode()) for m in projected[:-9])
    assert older_bytes <= 36_000
    assert projected[-9:] == messages[-9:]
    assert "Full turn: read_file /run_history/turn_0" in projected[2].text
    # Tool-call / tool-result pairing remains valid
    ai_ids = [c["id"] for m in projected if isinstance(m, AIMessage) for c in m.tool_calls]
    tm_ids = [m.tool_call_id for m in projected if isinstance(m, ToolMessage)]
    assert ai_ids == tm_ids

    # Bounded unread gaps disclosure when 40 handles are partially read
    harness.observe(None, [], {})
    files = {}
    for i in range(40):
        handle = f"/large_tool_results/h{i:02d}"
        files[handle] = {"content": "line1\nline2\nline3\n"}
        harness.aliases[handle] = handle
        harness.coverage[handle] = {1}
    overview, _ = harness.observe(None, [], files)
    assert len(harness.gaps) == 40
    assert "Earlier saved results with unread lines: 28" in overview
    note = harness.format_gaps()
    assert "+28" in note and note.count("/large_tool_results/") == 12


@pytest.mark.asyncio
async def test_har47_isolated_context_decline_recovers_without_workspace_specialists(workspace):
    agent = define(workspace, "Solo", [])
    thread = workspace.enqueue(OWNER, "Split work", "req-har47", agent=agent["id"])["thread_id"]
    requests = []

    def respond(request):
        payload = json.loads(request.content)
        requests.append(payload)
        if len(requests) == 1:
            return reply(
                instruction(
                    "delegate_contexts",
                    {"briefs": ["Read /large_tool_results/parent_only and summarize"]},
                    "ctx1",
                )
            )
        offered = {t["function"]["name"] for t in payload.get("tools", [])}
        assert "delegate_contexts" not in offered
        return reply({"content": "Completed directly in parent."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()
    detail = workspace.thread(OWNER, thread)
    assert detail["status"] == "completed"
    assert detail["messages"][-1]["text"] == "Completed directly in parent."
    events = detail["execution_log"][0]["events"]
    assert any(e["kind"] == "delegation_declined" for e in events)


@pytest.mark.asyncio
async def test_har48_in_process_task_subagent_isolates_dispatch_steps(workspace, monkeypatch):
    from mcp.types import ListToolsResult, Tool, ToolAnnotations

    tools = tools_for(workspace, 0, ("inspect_change", False), ("mutate_item", False))
    inspect_tool = tools["inspect_change"]
    mutate_tool = tools["mutate_item"]
    # Simulate an upgraded workspace whose catalog predates mcp_readonly_tools / annotation sync.
    with workspace.connection(True) as db:
        db.execute("DELETE FROM mcp_readonly_tools")
        db.execute("DELETE FROM mcp_annotation_sync")
    agent = define(workspace, "SubRunner", [inspect_tool["id"], mutate_tool["id"]])
    thread = workspace.enqueue(OWNER, "Inspect and update", "req-har48", agent=agent["id"])[
        "thread_id"
    ]
    seen_calls = []

    class Client:
        async def list_tools(self, cursor=None):
            return ListToolsResult(
                tools=[
                    Tool(
                        name="inspect_change",
                        inputSchema={"type": "object"},
                        annotations=ToolAnnotations(readOnlyHint=True),
                    ),
                    Tool(
                        name="mutate_item",
                        inputSchema={"type": "object"},
                        annotations=ToolAnnotations(readOnlyHint=False),
                    ),
                ]
            )

        async def call_tool(self, name, args, meta=None):
            await asyncio.sleep(0.02)
            seen_calls.append((name, args, meta))
            return CallToolResult(
                content=[TextContent(type="text", text=json.dumps({"ok": args}))],
                isError=False,
            )

    serve(monkeypatch, Client())
    requests = []

    def respond(request):
        payload = json.loads(request.content)
        requests.append(payload)
        n = len(requests)
        if n == 1:
            return reply(
                instruction(
                    "task",
                    {"description": "Read files and diff, then update A and B", "subagent_type": "general-purpose"},
                    "parent_task_1",
                )
            )
        if n == 2:
            # Backfilled read-only tool called twice concurrently (get_files + get_diff): no idempotency key!
            batch = instruction(inspect_tool["id"], {"method": "get_files"}, "rd_1")
            batch["tool_calls"] += instruction(inspect_tool["id"], {"method": "get_diff"}, "rd_2")[
                "tool_calls"
            ]
            return reply(batch)
        if n == 3:
            # True write tool called twice in one subagent batch: distinct idempotency keys!
            batch = instruction(mutate_tool["id"], {"part": "A"}, "wr_1")
            batch["tool_calls"] += instruction(mutate_tool["id"], {"part": "B"}, "wr_2")[
                "tool_calls"
            ]
            return reply(batch)
        if n == 4:
            return reply({"content": "Subagent finished."})
        return reply({"content": "Parent finished."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()
    detail = workspace.thread(OWNER, thread)
    assert detail["status"] == "completed"
    read_metas = [meta for name, _, meta in seen_calls if name == "inspect_change"]
    write_metas = [meta for name, _, meta in seen_calls if name == "mutate_item"]
    assert read_metas == [None, None]
    assert len(write_metas) == 2 and all(m and m.get("io.superagent/idempotency-key") for m in write_metas)
    assert write_metas[0]["io.superagent/idempotency-key"] != write_metas[1]["io.superagent/idempotency-key"]
    with workspace.connection() as db:
        assert db.execute(
            "SELECT 1 FROM mcp_readonly_tools WHERE tool=?", (inspect_tool["id"],)
        ).fetchone() is not None


@pytest.mark.asyncio
async def test_har49_forced_synthesis_closing_user_turn_and_trailing_newline_coverage(workspace):
    agent = define(workspace, "Closer", [])
    thread = workspace.enqueue(OWNER, "Summarize findings", "req-har49", agent=agent["id"])[
        "thread_id"
    ]
    requests = []

    def respond(request):
        payload = json.loads(request.content)
        requests.append(payload)
        if len(requests) == 1:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": instruction("ls", {}, "unused")}],
                    "usage": {"prompt_tokens": 1_500_000},
                },
            )
        return reply({"content": "Complete final conclusion."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()
    detail = workspace.thread(OWNER, thread)
    assert detail["status"] == "completed"
    assert detail["messages"][-1]["text"] == "Complete final conclusion."
    final_msg = requests[-1]["messages"][-1]
    assert final_msg["role"] == "user"
    assert "Tool execution is closed" in final_msg["content"]

    # Trailing newline must not produce a phantom unread offset.
    workspace.enqueue(OWNER, "check lines", "req-har49b", agent=agent["id"])
    run = workspace.claim()
    assert run is not None
    harness = EvidenceHarness(workspace, run, set())
    harness.observe(None, [], {})
    handle = "/large_tool_results/trailing_nl"
    harness.aliases[handle] = handle
    harness.coverage[handle] = {1, 2, 3}
    overview, _ = harness.observe(None, [], {handle: {"content": "line1\nline2\nline3\n"}})
    assert "complete" in overview and harness.gaps == []


def test_har50_compaction_preserves_findings_and_transcript_recovery(workspace):
    from langchain_core.messages import HumanMessage, ToolMessage

    from agentos.model_history import compact_history

    # 1. Second-tier compaction preserves assistant findings and Unverified/error notices.
    messages = [HumanMessage("Audit modules")]
    for turn in range(25):
        finding = f"Finding #{turn}: auth bypass in module_{turn}" if turn == 0 else ""
        tcs = [
            {"name": "read_file", "args": {"file_path": f"/large_tool_results/m{turn}_{k}"}, "id": f"c_{turn}_{k}"}
            for k in range(6)
        ]
        messages.append(AIMessage(content=finding, id=f"t_{turn}", tool_calls=tcs))
        for k in range(6):
            body = (
                "Unverified source: billing_api denied\n" + ("detail line\n" * 300)
                if (turn == 0 and k == 0)
                else ("detail line\n" * 300)
            )
            messages.append(
                ToolMessage(
                    content=body,
                    tool_call_id=f"c_{turn}_{k}",
                    name="read_file",
                    additional_kwargs={"evidence_path": f"/large_tool_results/m{turn}_{k}"},
                )
            )
    projected, _ = compact_history(messages, 8_000, 0.5)
    assert "Finding #0: auth bypass in module_0" in projected[1].text
    assert "Unverified source: billing_api denied" in projected[2].text
    assert "Full turn: read_file /run_history/t_0" in projected[2].text

    # 2. Valid /run_history/ recovery resets no-progress streak even alongside an already-covered reread.
    agent = define(workspace, "Recoverer", [])
    workspace.enqueue(OWNER, "audit", "req-har50", agent=agent["id"])
    run = workspace.claim()
    assert run is not None
    harness = EvidenceHarness(workspace, run, set())
    harness.observe(None, [], {})
    handle = "/large_tool_results/doc_x"
    files = {handle: {"content": "a\nb\nc\n"}}
    harness.aliases[handle] = handle
    harness.coverage[handle] = {1, 2, 3}
    harness.streak = 2
    workspace.model_call(run, "turn_rec", "test", 10, 1)
    ai = AIMessage(
        content="",
        id="turn_rec",
        tool_calls=[
            {"name": "read_file", "args": {"file_path": handle, "offset": 0, "limit": 3}, "id": "r1"},
            {"name": "read_file", "args": {"file_path": "/run_history/t_0", "offset": 0, "limit": 50}, "id": "r2"},
        ],
    )
    res = [
        ToolMessage(content="lines 1-3 of 3:\na\nb\nc", tool_call_id="r1", name="read_file"),
        ToolMessage(content="Finding #0: auth bypass in module_0", tool_call_id="r2", name="read_file"),
    ]
    _, finish = harness.observe(ai, res, files)
    assert not finish and harness.streak == 0

    # 3. Empty /run_history/ page (past EOF) or repeated identical page must NOT reset streak.
    harness.streak = 2
    workspace.model_call(run, "turn_empty_hist", "test", 10, 1)
    ai_empty = AIMessage(
        content="",
        id="turn_empty_hist",
        tool_calls=[
            {"name": "read_file", "args": {"file_path": handle, "offset": 0, "limit": 3}, "id": "re1"},
            {"name": "read_file", "args": {"file_path": "/run_history/t_0", "offset": 9999, "limit": 50}, "id": "re2"},
        ],
    )
    res_empty = [
        ToolMessage(content="lines 1-3 of 3:\na\nb\nc", tool_call_id="re1", name="read_file"),
        ToolMessage(content="", tool_call_id="re2", name="read_file"),
    ]
    _, finish_empty = harness.observe(ai_empty, res_empty, files)
    assert finish_empty and harness.streak == 3

    # Repeating the same 1-line /run_history/ slice with changing limit (60, 70, 80) must NOT reset streak.
    harness.streak = 0
    for turn_idx, lim in enumerate((60, 70, 80), 1):
        tid = f"turn_lim_{lim}"
        workspace.model_call(run, tid, "test", 10, 1)
        ai_lim = AIMessage(
            content="",
            id=tid,
            tool_calls=[
                {"name": "read_file", "args": {"file_path": handle, "offset": 0, "limit": 3}, "id": f"rl1_{lim}"},
                {"name": "read_file", "args": {"file_path": "/run_history/t_0", "offset": 0, "limit": lim}, "id": f"rl2_{lim}"},
            ],
        )
        res_lim = [
            ToolMessage(content="lines 1-3 of 3:\na\nb\nc", tool_call_id=f"rl1_{lim}", name="read_file"),
            ToolMessage(content="Finding #0: auth bypass in module_0", tool_call_id=f"rl2_{lim}", name="read_file"),
        ]
        _, finish_lim = harness.observe(ai_lim, res_lim, files)
        assert harness.streak == turn_idx
        assert finish_lim == (turn_idx >= 3)

    # Reading ONLY /run_history/ on turn 1 still records its delivered interval so subsequent mixed turns count 1, 2, 3.
    harness.streak = 0
    workspace.model_call(run, "turn_hist_only", "test", 10, 1)
    ai_only = AIMessage(
        content="",
        id="turn_hist_only",
        tool_calls=[
            {"name": "read_file", "args": {"file_path": "/run_history/t_1", "offset": 0, "limit": 50}, "id": "ho1"},
        ],
    )
    res_only = [ToolMessage(content="Finding #1: solo line", tool_call_id="ho1", name="read_file")]
    _, finish_only = harness.observe(ai_only, res_only, files)
    assert not finish_only and harness.streak == 0
    for turn_idx, lim in enumerate((60, 70, 80), 1):
        tid = f"turn_solo_followup_{lim}"
        workspace.model_call(run, tid, "test", 10, 1)
        ai_f = AIMessage(
            content="",
            id=tid,
            tool_calls=[
                {"name": "read_file", "args": {"file_path": handle, "offset": 0, "limit": 3}, "id": f"sf1_{lim}"},
                {"name": "read_file", "args": {"file_path": "/run_history/t_1", "offset": 0, "limit": lim}, "id": f"sf2_{lim}"},
            ],
        )
        res_f = [
            ToolMessage(content="lines 1-3 of 3:\na\nb\nc", tool_call_id=f"sf1_{lim}", name="read_file"),
            ToolMessage(content="Finding #1: solo line", tool_call_id=f"sf2_{lim}", name="read_file"),
        ]
        _, finish_f = harness.observe(ai_f, res_f, files)
        assert harness.streak == turn_idx
        assert finish_f == (turn_idx >= 3)


@pytest.mark.asyncio
async def test_har50_empty_forced_summary_is_recorded_as_failed(workspace):
    agent = define(workspace, "EmptySynth", [])
    thread = workspace.enqueue(OWNER, "Summarize", "req-har50-empty", agent=agent["id"])["thread_id"]
    calls = 0

    def respond(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": instruction("ls", {}, "unused")}],
                    "usage": {"prompt_tokens": 1_500_000},
                },
            )
        return reply({"content": "   "})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()
    detail = workspace.thread(OWNER, thread)
    assert detail["status"] == "failed"
    events = detail["execution_log"][0]["events"]
    assert any(
        e["kind"] == "review_summary_failed" and e["data"].get("error") == "empty_summary"
        for e in events
    )


@pytest.mark.asyncio
async def test_har50_reserved_synthesis_keeps_consistent_history_budget(workspace, monkeypatch):
    from agentos import deep_model

    seen_fractions = []
    original = deep_model.compact_history

    def spy_compact(messages, window, fraction):
        seen_fractions.append(fraction)
        return original(messages, window, fraction)

    monkeypatch.setattr(deep_model, "compact_history", spy_compact)
    agent = define(workspace, "SynthConsistent", [])
    thread = workspace.enqueue(OWNER, "Summarize", "req-har50-synth", agent=agent["id"])["thread_id"]
    calls = 0

    def respond(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": instruction("ls", {}, "unused")}],
                    "usage": {"prompt_tokens": 1_500_000},
                },
            )
        return reply({"content": "Consistent-budget synthesis conclusion."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()
    assert workspace.thread(OWNER, thread)["status"] == "completed"
    assert len(seen_fractions) == 2
    assert seen_fractions[0] == pytest.approx(0.8)
    assert seen_fractions[1] == pytest.approx(0.8)


@pytest.mark.asyncio
async def test_har51_in_process_task_subagent_enforces_evidence_harness_guards(
    workspace, monkeypatch
):
    tools = tools_for(workspace, 0, ("fetch_doc", True))
    fetch = tools["fetch_doc"]
    agent = define(workspace, "TaskGuarded", [fetch["id"]])
    thread = workspace.enqueue(OWNER, "Inspect doc via task", "req-har51", agent=agent["id"])[
        "thread_id"
    ]
    doc = "\n".join(f"line {i}: " + ("content_" * 15) for i in range(250))

    async def remote(store, run, entry, args):
        return doc

    monkeypatch.setattr(mcp, "invoke", remote)
    requests = []

    def respond(request):
        payload = json.loads(request.content)
        requests.append(payload)
        n = len(requests)
        if n == 1:
            return reply(
                instruction(
                    "task",
                    {"description": "Inspect the full document", "subagent_type": "general-purpose"},
                    "parent_task",
                )
            )
        if n == 2:
            return reply(instruction(fetch["id"], {}, "sub_doc"))
        if any("Subagent summary delivered." in str(m) for m in payload["messages"]):
            return reply({"content": "Parent final answer."})
        # Subagent keeps re-reading lines 1-3 (already in preview) — must stop on streak=3!
        if payload.get("tools"):
            if n <= 10:
                return reply(
                    instruction(
                        "read_file",
                        {"file_path": "/large_tool_results/sub_doc", "offset": 0, "limit": 3},
                        f"sub_reread_{n}",
                    )
                )
            return reply({"content": "Unbounded subagent loop!"})
        # Tool-free subagent summary returns to parent, then parent completes!
        return reply({"content": "Subagent summary delivered."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()
    detail = workspace.thread(OWNER, thread)
    assert detail["status"] == "completed"
    # Subagent must have been stopped by streak=3 (turn 2 fetch + turns 3,4,5 stale -> turn 6 tool-free summary -> turn 7 parent finish)
    assert len(requests) <= 8
    events = detail["execution_log"][0]["events"]
    assert any(e["kind"] == "subagent_synthesis" for e in events)
    assert not any(e["kind"] == "review_synthesis" for e in events)

    # Replacement parent harness restoring from SQLite must NOT inherit the subagent's streak=3!
    run_id = detail["execution_log"][0]["run"]
    with workspace.connection() as db:
        row = dict(db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone())
        row["locale"] = "en"
        row["owner"] = OWNER["id"]
    parent_recovered = EvidenceHarness(workspace, row, {"test"})
    with workspace.connection(True) as db:
        db.execute("UPDATE runs SET state='running', lease='reclaim', lease_until=9999999999 WHERE id=?", (run_id,))
    row["lease"] = "reclaim"
    _, should_stop = parent_recovered.observe(None, [], {})
    assert not should_stop and parent_recovered.streak == 0


@pytest.mark.asyncio
async def test_har51_subagent_final_summary_is_single_attempt_and_isolated(workspace, monkeypatch):
    from agentos import deep_model, model_recovery

    monkeypatch.setattr(model_recovery, "retry_delay", lambda *_: 0.01)
    seen_fractions = []
    orig_compact = deep_model.compact_history

    def spy_compact(messages, window, fraction):
        seen_fractions.append((len(messages), fraction))
        return orig_compact(messages, window, fraction)

    monkeypatch.setattr(deep_model, "compact_history", spy_compact)
    tools = tools_for(workspace, 0, ("fetch_doc", True))
    fetch = tools["fetch_doc"]
    agent = define(workspace, "TaskSynthPolicy", [fetch["id"]])
    thread = workspace.enqueue(OWNER, "Inspect via task", "req-har51-pol", agent=agent["id"])[
        "thread_id"
    ]
    doc = "\n".join(f"line {i}: " + ("content_" * 15) for i in range(250))

    async def remote(store, run, entry, args):
        return doc

    monkeypatch.setattr(mcp, "invoke", remote)
    summary_attempts = 0

    def respond(request):
        nonlocal summary_attempts
        payload = json.loads(request.content)
        if not payload.get("tools"):
            summary_attempts += 1
            return httpx.Response(429, text="rate limited", request=request)
        if any("Subagent summary failed" in str(m) for m in payload["messages"]):
            return reply({"content": "Parent recovered after subagent failure."})
        if len(seen_fractions) == 1:
            return reply(
                instruction(
                    "task",
                    {"description": "Inspect doc", "subagent_type": "general-purpose"},
                    "parent_task",
                )
            )
        if len(seen_fractions) == 2:
            return reply(instruction(fetch["id"], {}, "sub_doc"))
        return reply(
            instruction(
                "read_file",
                {"file_path": "/large_tool_results/sub_doc", "offset": 0, "limit": 3},
                f"sub_rd_{len(seen_fractions)}",
            )
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()
    # Subagent's tool-free final summary must make at most 1 attempt (no retry on 429),
    # keep consistent history budget (0.5), and return a recoverable message to the parent.
    assert summary_attempts == 1
    assert all(frac == pytest.approx(0.8) for _, frac in seen_fractions)
    detail = workspace.thread(OWNER, thread)
    assert detail["status"] == "completed"
    assert detail["messages"][-1]["text"] == "Parent recovered after subagent failure."
    events = detail["execution_log"][0]["events"]
    assert any(e["kind"] == "review_summary_failed" for e in events)
    assert not any(e["kind"] == "review_synthesis" for e in events)


@pytest.mark.asyncio
@pytest.mark.raw_requests
async def test_har52_defaults_and_late_budget_subagent_blocked(workspace, monkeypatch):
    from agentos import evidence_harness as eh

    assert eh.INPUT_LIMIT == 1_500_000
    assert eh.TURN_LIMIT == 64
    assert eh.FINALIZATION_SECONDS == 600.0
    assert eh.SUBAGENT_BUDGET_FRACTION == 0.8

    tools = tools_for(workspace, 0, ("fetch_doc", True))
    fetch = tools["fetch_doc"]
    agent = define(workspace, "LateTaskGuard", [fetch["id"]])
    thread = workspace.enqueue(OWNER, "Review doc", "req-har52-late", agent=agent["id"])[
        "thread_id"
    ]

    async def remote(store, run, entry, args):
        return "short ok"

    monkeypatch.setattr(mcp, "invoke", remote)
    calls = 0

    def respond(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            # First turn consumes 85% of the default 1.5M input budget -> triggers both late_budget (>=60%) and budget_warning (>=80%)
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": instruction(fetch["id"], {}, "c1")}],
                    "usage": {"prompt_tokens": 1_250_000, "completion_tokens": 50},
                },
            )
        if calls == 2:
            payload = json.loads(request.content)
            status = payload["messages"][-1]["content"]
            assert "Remaining collection budget:" in status
            assert "avoid starting new subagents" in status
            return reply(
                instruction(
                    "task",
                    {"description": "Late subagent", "subagent_type": "general-purpose"},
                    "late_task",
                )
            )
        payload = json.loads(request.content)
        last_tool = next(m for m in reversed(payload["messages"]) if m["role"] == "tool")
        assert "Remaining run budget is too low" in last_tool["content"]
        return reply({"content": "Synthesized directly without launching a late subagent."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()

    detail = workspace.thread(OWNER, thread)
    assert detail["status"] == "completed"
    assert detail["messages"][-1]["text"] == "Synthesized directly without launching a late subagent."
    events = detail["execution_log"][0]["events"]
    blocked = [e["data"] for e in events if e["kind"] == "subagent_blocked"]
    assert len(blocked) == 1
    assert blocked[0]["reason"] == "late_budget"
    assert not any(e["kind"] == "subagent_synthesis" for e in events)


def test_har52_nested_subagent_task_blocked(workspace):
    from types import SimpleNamespace

    from agentos.evidence_harness import EvidenceHarness

    thread = workspace.enqueue(OWNER, "Nested guard", "req-har52-nest")["thread_id"]
    run = workspace.claim()
    assert run is not None
    parent = EvidenceHarness(workspace, run, set())
    assert parent.sub_turn_limit <= 12
    child = parent.for_subagent()
    req = SimpleNamespace(
        tool_call={"name": "task", "id": "nested_1", "args": {"description": "grandchild"}},
        state={"messages": [], "files": {}},
    )
    decision = child.dispatch_decision(req)
    assert "Nested subagent delegation is not allowed" in decision
    events = workspace.thread(OWNER, thread)["execution_log"][0]["events"]
    blocked = [e["data"] for e in events if e["kind"] == "subagent_blocked"]
    assert len(blocked) == 1
    assert blocked[0]["reason"] == "nested_subagent"


@pytest.mark.asyncio
@pytest.mark.raw_requests
async def test_har53_working_notes_injection_and_subagent_handoff_and_80pct_threshold(
    workspace, monkeypatch
):
    tools = tools_for(workspace, 0, ("fetch_doc", True))
    fetch = tools["fetch_doc"]
    agent = define(workspace, "NotesAndHandoff", [fetch["id"]])
    thread = workspace.enqueue(OWNER, "Audit module", "req-har53", agent=agent["id"])["thread_id"]
    doc = "\n".join(f"line {i}: " + ("payload_" * 15) for i in range(250))

    async def remote(store, run, entry, args):
        return doc

    monkeypatch.setattr(mcp, "invoke", remote)
    seen_subagent_handoff = False
    seen_synthesis_notes = False
    calls = 0

    def respond(request):
        nonlocal calls, seen_subagent_handoff, seen_synthesis_notes
        calls += 1
        payload = json.loads(request.content)
        sys_text = payload["messages"][0]["content"]
        status = payload["messages"][-1]["content"]
        if calls == 1:
            assert "Prefer direct read_file/grep" not in sys_text
            assert "task" in {tool["function"]["name"] for tool in payload["tools"]}
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": instruction(fetch["id"], {}, "doc1")}],
                    "usage": {"prompt_tokens": 975_000, "completion_tokens": 40},  # 65% (< 80%)
                },
            )
        if calls == 2:
            assert "/working_notes.md" in status
            return reply(
                instruction(
                    "write_file",
                    {
                        "file_path": "/working_notes.md",
                        "content": "- Verified auth check in doc1 lines 1-20.\n",
                    },
                    "note1",
                )
            )
        if calls == 3:
            # At 65% budget (< 80%), launching a task subagent must be allowed!
            return reply(
                instruction(
                    "task",
                    {"description": "Check remaining lines", "subagent_type": "general-purpose"},
                    "sub1",
                )
            )
        if calls == 4:
            # Subagent turn 1 must receive parent's /working_notes.md and saved local handle!
            if (
                "Parent working notes (/working_notes.md):" in status
                and "Verified auth check in doc1 lines 1-20." in status
                and "/large_tool_results/doc1" in status
            ):
                seen_subagent_handoff = True
            return reply({"content": "Subagent checked slice cleanly."})
        if calls == 5:
            # Push over 1.5M budget to trigger forced synthesis with /working_notes.md injected
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": instruction("ls", {}, "over")}],
                    "usage": {"prompt_tokens": 600_000, "completion_tokens": 30},
                },
            )
        assert not payload.get("tools")
        closing_text = payload["messages"][-1]["content"]
        if (
            "Working notes (/working_notes.md):" in closing_text
            and "Verified auth check in doc1 lines 1-20." in closing_text
            and "without re-deriving" in closing_text
        ):
            seen_synthesis_notes = True
        return reply({"content": "Final concise audit report."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(workspace, ChatModel(http), None).once()

    detail = workspace.thread(OWNER, thread)
    assert detail["status"] == "completed"
    assert detail["messages"][-1]["text"] == "Final concise audit report."
    assert seen_subagent_handoff
    assert seen_synthesis_notes
    events = detail["execution_log"][0]["events"]
    assert not any(e["kind"] == "subagent_blocked" for e in events)
