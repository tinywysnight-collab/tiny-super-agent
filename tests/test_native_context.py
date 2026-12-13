"""Operation disclosure and evidence retention with the installed Deep Agents graph."""

import json

import httpx
import pytest
import test_model_connections
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from test_deep_graph import ScriptModel, config, invoke_tool
from test_deep_worker import reply
from test_native_history import OWNER, exchanges, graph_turn, make_model, setup_run

from agentos.deep_graph import build_graph

workspace = test_model_connections.workspace


def catalog(n):
    return {
        f"mcp_{i}": {
            "id": f"mcp_{i}",
            "server": "srv",
            "server_name": "East",
            "name": f"read_{i}",
            "instructions": "Use English units",
            "label": f"East · read_{i}",
            "description": f"Fetch item {i}\nUsage for East · read_{i}: Use English units",
            "parameters": {"type": "object", "properties": {}},
            "read_only": 1,
        }
        for i in range(n)
    }


async def ignore(*args):
    pass


@pytest.mark.parametrize("child", [True, False])
async def test_native_disclosure(child):
    entries = catalog(9)
    hits = []

    async def call(name, *args):
        hits.append(name)
        return "retrieved"

    steps = [
        invoke_tool("read_file", {"file_path": "/mcp-tools/mcp-2/SKILL.md"}, "disclose"),
        invoke_tool("mcp_2", {}, "use"),
        AIMessage(content="done"),
    ]
    if child:
        steps = [
            invoke_tool(
                "task", {"subagent_type": "general-purpose", "description": "Read item"}, "delegate"
            ),
            *steps,
            invoke_tool(
                "task", {"subagent_type": "general-purpose", "description": "Other"}, "sibling"
            ),
            AIMessage(content="second result"),
            AIMessage(content="finished"),
        ]
    model = ScriptModel(responses=steps)
    graph = build_graph(
        model, "", list(entries)[:8], entries, call, InMemorySaver(), ignore, native_harness=True
    )
    await graph.ainvoke({"messages": [("user", "Read item")]}, config("load"))
    assert not set(entries) & model.exposures[0]
    assert set(entries) & model.exposures[1 + int(child)] == {"mcp_2"}
    assert hits == ["mcp_2"]
    if child:
        assert all(not set(entries) & tools for tools in model.exposures[-3:])


@pytest.mark.raw_requests
@pytest.mark.parametrize("mode", ["summary", "length", "failed_read", "reused_id"])
async def test_compaction_retains_only_successful_discoveries(workspace, mode, monkeypatch):
    from deepagents.backends.protocol import ReadResult
    from test_deep_worker import instruction

    from agentos.skill_backend import OperationIndex

    if mode == "failed_read":
        monkeypatch.setattr(
            OperationIndex, "read", lambda *a, **kw: ReadResult(error="Operation unavailable")
        )

    store, thread, run = setup_run(workspace)
    entries = catalog(9)
    run["tools"] = list(entries)
    path = "/mcp-tools/mcp-2/SKILL.md"
    target = "mcp_2"
    requests, hits = [], []
    saver = InMemorySaver()
    cfg = config("east")

    async def call(name, *args):
        hits.append(name)
        return "42"

    def respond(req):
        body = json.loads(req.content)
        if body.get("max_tokens"):
            if mode == "length":
                return httpx.Response(200, json={"choices": [
                    {"finish_reason": "length", "message": {"content": "cut"}}
                ]})
            return reply({"content": "Mention mcp_2 and mcp_3 in the overview."})
        requests.append(body)
        if len(requests) == 1:
            return reply(instruction("read_file", {"file_path": path}, "discover"))
        if len(requests) == 3 and mode != "failed_read":
            return reply(instruction(target, {}, "fetch"))
        return reply({"content": "Done"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        def build():
            return build_graph(
                make_model(client, store, run, 32000), "", list(entries), entries,
                call, saver, ignore, native_harness=True,
            )

        graph = build()
        await graph.ainvoke({"messages": [("user", "Read East item two.")]}, cfg)
        history = exchanges()[1:]
        # An unrelated later read may reuse the provider ID from an evicted turn.
        if mode == "reused_id":
            again = invoke_tool("read_file", {"file_path": "/notes.txt"}, "discover")
            history.extend([again, ToolMessage(content="notes", tool_call_id="discover")])
        for item in history:
            if isinstance(item, ToolMessage):
                item.content = "x" * 10500
        await graph.ainvoke({"messages": history}, cfg)
        await build().ainvoke({"messages": [("user", "Continue.")]}, cfg)
        await graph.ainvoke({"messages": [("user", "Fresh task.")]}, config("west"))

    events = store.thread(OWNER, thread)["execution_log"][0]["events"]
    expected = "compaction_degraded" if mode == "length" else "compaction_semantic"
    assert any(e["kind"] == expected for e in events)
    decisions = [e["data"] for e in events if e["kind"] == "model_request"
                 and e["data"]["stage"] == "agent"]
    assert "discover" in decisions[1]["input_tool_calls"]
    if mode != "reused_id":
        assert all("discover" not in x["input_tool_calls"] for x in decisions[2:])
    else:
        assert "discover" in decisions[2]["input_tool_calls"]
    assert all(
        "mcp-2/SKILL.md" not in str(m.get("tool_calls", []))
        for body in requests[2:] for m in body["messages"]
    )
    visible = [[t["function"]["name"] for t in b["tools"]
                if t["function"]["name"] in entries] for b in requests]
    if mode == "failed_read":
        assert visible == [[], [], [], [], []] and hits == []
    else:
        assert visible == [[], [target], [target], [target], [target], []]
        assert hits == [target]
        assert any(m.get("tool_call_id") == "fetch" for m in requests[3]["messages"])


async def test_visible_schema_and_cost(workspace):
    store, thread, run = setup_run(workspace)
    entries = catalog(2)
    run["tools"] = list(entries)
    requests = []

    def respond(req):
        requests.append(json.loads(req.content))
        return reply({"content": "ok"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        model = make_model(client, store, run, 128000)
        graph = build_graph(
            model, "", list(entries), entries, ignore, InMemorySaver(), ignore, native_harness=True
        )
        await graph.ainvoke({"messages": [("user", "Read item")]}, config("small"))
    definitions = json.dumps(requests[0]["tools"])
    assert definitions.count("Use English units") == 1
    assert "Fetch item 0" in definitions and "Fetch item 1" in definitions
    events = store.thread(OWNER, thread)["execution_log"][0]["events"]
    data = next(e["data"] for e in events if e["kind"] == "model_request")
    assert data["context_estimate"]["tools"] > 0
    assert sum(data["context_estimate"].values()) == data["estimated_input"]
    assert "Use English units" not in str(data)


async def test_clear_saved_windows_before_summary(workspace):
    store, _, run = setup_run(workspace)
    requests = []

    def respond(req):
        requests.append(json.loads(req.content))
        return reply({"content": "ok"})

    messages = exchanges()
    for i, msg in enumerate(messages):
        if isinstance(msg, ToolMessage):
            msg.content = "x" * 12000
            msg.additional_kwargs["evidence_path"] = f"/large_tool_results/item{i}"
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        await graph_turn(make_model(client, store, run, 32000), messages)
    assert len(requests) == 1
    assert "/large_tool_results/item2" in str(requests)
    assert str(requests).count("x" * 12000) == 4
    assert messages[2].content == "x" * 12000


@pytest.mark.raw_requests
@pytest.mark.parametrize(
    "mode", ["stall", "recover", "unselected", "closed", "decide", "recheck", "finish_recheck"]
)
async def test_discovery_worker_limits_and_recovery(tmp_path, monkeypatch, mode):
    from test_answer_verification import CHECKS, decisions, execute, grader, setup
    from test_deep_worker import instruction
    from test_harness_review_followups import tools_for

    from agentos import mcp_connections as mcp

    store = setup(tmp_path, designated=False)
    ops = tools_for(store, False, *((f"read_{i}", True) for i in range(9)))
    selected = [ops[f"read_{i}"]["id"] for i in range(8)]
    agent = store.save_agent(
        OWNER,
        {
            "name": "Reader",
            "instructions": "Read the requested item.",
            "model": "",
            "tools": selected,
        },
    )
    tid = store.enqueue(
        OWNER, "Check Harbor.", "one", agent=agent["id"], verification_criteria="Check source"
    )["thread_id"]
    used = []

    async def remote(store, run, entry, args):
        used.append(entry["name"])
        return "\n".join(f"Document {i} " + "x" * 65 for i in range(110))

    monkeypatch.setattr(mcp, "invoke", remote)
    requests = []
    target = selected[2]
    path = "/mcp-tools/" + target.replace("_", "-") + "/SKILL.md"
    plan = [{"content": "Check exception", "status": "in_progress"}]
    saved = "/large_tool_results/fetch"
    actions = [
        ("read_file", {"file_path": path}, "enable"),
        (target, {}, "fetch"),
        ("write_todos", {"todos": plan}, "todo"),
        ("write_file", {"file_path": "/working_notes.md", "content": "Harbor pending"}, "save"),
        *[("query_saved_result", {"path": saved, "key": f"absent{i}"}, str(i)) for i in range(2)],
        (
            ("read_file", {"file_path": saved, "offset": 50, "limit": 3}, "new")
            if mode == "recover"
            else ("query_saved_result", {"path": saved, "key": "absent3"}, "last")
        ),
    ]

    if mode == "recheck":
        actions.extend(
            [
                (
                    "write_todos",
                    {"todos": [{"content": "Check Harbor replacement", "status": "in_progress"}]},
                    "plan",
                ),
                ("read_file", {"file_path": saved, "offset": 70, "limit": 2}, "more"),
            ]
        )
    if mode in {"finish_recheck", "stall", "closed"}:
        actions.append(("query_saved_result", {"path": saved, "key": "absent4"}, "check"))
    if mode in {"stall", "closed"}:
        actions.append((target, {}, "must-not-dispatch"))

    grades = []

    def respond(req):
        data = json.loads(req.content)
        if "GraderResponse" in req.content.decode():
            grades.append(data)
            return grader(mode != "decide" or len(grades) > 1, names=(*CHECKS, "Task", "Plan"))
        if mode == "decide" and grades:
            assert not data.get("tools")
            return reply({"content": "Harbor exception remains unverified."})
        requests.append(data)
        if mode == "unselected":
            return reply(instruction(ops["read_8"]["id"], {}, "unknown"))
        if len(requests) <= len(actions):
            return reply(instruction(*actions[len(requests) - 1]))
        return reply({"content": "Harbor pending."})

    await execute(store, respond)
    detail = store.thread(OWNER, tid)
    assert ops["read_8"]["id"] not in str(requests[0])
    assert target not in str(requests[0]["tools"]) and path in str(requests[0])
    if mode == "unselected":
        assert not used and detail["status"] == "failed"
        return
    assert used == ["read_2"] and detail["status"] == "completed"
    assert target in str(requests[1]["tools"])
    if mode != "recover":
        assert requests[7].get("tools")
        assert "one focused" in requests[7]["messages"][-1]["content"]
    if mode == "closed":
        assert not requests[-1].get("tools")
        return
    assert (
        "edit_file" in requests[5]["messages"][-1]["content"]
        and "1 open" in requests[6]["messages"][-1]["content"]
    )
    assert "offset=" in requests[6]["messages"][-1]["content"]
    (verdict,) = decisions(detail)
    events = detail["execution_log"][0]["events"]
    if mode in {"decide", "recheck", "finish_recheck", "recover"}:
        assert not any(e["kind"] == "review_synthesis" for e in events)
        assert verdict["status"] == "passed"
        if mode == "decide":
            assert len(grades) == 2 and verdict["revision_attempted"]
            assert detail["messages"][-1]["text"] == "Harbor exception remains unverified."
        coverage = [e["data"]["streak"] for e in events if e["kind"] == "review_coverage"]
        assert coverage[-1] == {"decide": 3, "finish_recheck": 4}.get(mode, 0)
        assert requests[-1]["tools"] and "forced" not in verdict["revision_blockers"]
    else:
        assert not requests[-1].get("tools") and "Harbor pending" in str(requests[-1])
        assert [e["data"]["streak"] for e in events if e["kind"] == "review_synthesis"] == [4]
        assert "forced" in verdict["revision_blockers"]
        assert not verdict["revision_attempted"]


@pytest.mark.raw_requests
async def test_grade_diagnostic_without_private_content(tmp_path):
    from test_answer_verification import decisions, execute, grader, setup

    store = setup(tmp_path)
    tid = store.enqueue(OWNER, "Give the value", "one", agent="general")["thread_id"]

    def respond(req):
        if "GraderResponse" in req.content.decode():
            return grader(names=["Other"])
        return reply({"content": "Seven."})

    await execute(store, respond)
    (result,) = decisions(store.thread(OWNER, tid))
    assert result["grade_detail"] == "criteria_mismatch"
    assert "protected" in result["revision_blockers"]
    assert "PRIVATE" not in str(result)


@pytest.mark.raw_requests
async def test_same_operation_on_two_servers_has_a_bounded_purpose_and_scope(workspace):
    store, _, run = setup_run(workspace)
    entries = catalog(8)
    entries["mcp_1"].update(
        server="west",
        server_name="West",
        label="West · read_0",
        name="read_0",
        description="Look up invoices "
        + "x" * 500
        + "\nUsage for West · read_0: Use English units",
        read_only=0,
    )
    run["tools"] = list(entries)
    requests = []

    def respond(req):
        requests.append(json.loads(req.content))
        return reply({"content": "ok"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        graph = build_graph(
            make_model(client, store, run, 128000),
            "",
            list(entries),
            entries,
            ignore,
            InMemorySaver(),
            ignore,
            native_harness=True,
        )
        await graph.ainvoke({"messages": [("user", "Check invoices")]}, config("names"))
    first = requests[0]
    assert "East · read_0" in str(first) and "West · read_0" in str(first)
    assert "Look up invoices" in str(first["tools"]) and "Fetch item 0" in str(first["tools"])
    assert "Look up invoices" not in str(first["messages"])
    assert "x" * 180 not in str(first) and "Use English units" not in str(first)
    assert "read-only" in str(first) and "may write" in str(first)


async def test_new_item_grep_can_resolve_stall_without_duplicate_credit(tmp_path):
    from test_answer_verification import setup

    from agentos.deep_graph import evidence_files
    from agentos.evidence_harness import EvidenceHarness

    store = setup(tmp_path, designated=False)
    store.enqueue(OWNER, "Find a counterexample", "one", agent="general")
    policy = EvidenceHarness(store, store.claim(), set())
    root = "/large_tool_results/source"
    files = {
        k: {"content": v}
        for k, v in evidence_files(
            root, json.dumps([{"name": "Alpha", "body": "x" * 6600}, {"name": "Beta"}])
        ).items()
    }
    item = json.loads(files["/large_tool_results/manifest/source.json"]["content"])["items"][1]
    policy.aliases[root] = root
    policy.streak = 2
    call = {
        "id": "lookup",
        "name": "grep",
        "args": {
            "path": "/large_tool_results",
            "output_mode": "content",
            "pattern": "Beta",
        },
    }
    msg = AIMessage(content="", id="turn", tool_calls=[call])
    hit = ToolMessage(content=f"{item['path']}:\n  1: Beta", tool_call_id="lookup")
    with store.connection() as db:
        event = policy.batch(msg, [hit], files, db)
        assert event["streak"] == 0 and event["new_lines"] == 1
        policy.apply(event)
        hit.content = f"{root}:\n  {item['source_offset'] + 1}: Beta"
        again = policy.batch(msg, [hit], files, db)
        assert again["streak"] == 1 and again["new_lines"] == 0


@pytest.mark.raw_requests
async def test_refresh_cannot_restore_a_removed_tool(tmp_path):
    from test_answer_verification import execute, setup
    from test_deep_worker import instruction
    from test_harness_review_followups import tools_for

    from agentos import mcp_connections as mcp

    store = setup(tmp_path, designated=False)
    ops = tools_for(store, False, *((f"read_{i}", True) for i in range(9)))
    agent = store.save_agent(
        OWNER,
        {
            "name": "Reader",
            "instructions": "Check items.",
            "model": "",
            "tools": [o["id"] for o in ops.values()],
        },
    )
    tid = store.enqueue(OWNER, "Prepare", "one", agent=agent["id"])["thread_id"]
    old = ops["read_0"]["id"]
    path = "/mcp-tools/" + old.replace("_", "-") + "/SKILL.md"
    steps = iter([instruction("read_file", {"file_path": path}, "enable"), {"content": "Done"}])
    await execute(store, lambda req: reply(next(steps)))
    mcp.replace_catalog(
        store,
        "test",
        [
            {"name": name, "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True}}
            for name in ops
            if name != "read_0"
        ],
    )
    store.enqueue(OWNER, "Continue", "two", thread=tid)
    sent = []

    def respond(req):
        sent.append(json.loads(req.content))
        return reply(instruction(old, {}, "old"))

    await execute(store, respond)
    assert old not in str(sent[0]["tools"]) and path not in str(sent[0]["messages"][0])
    detail = store.thread(OWNER, tid)
    assert detail["status"] == "failed" and all(d["name"] != old for d in detail["calls"])


@pytest.mark.raw_requests
async def test_published_skill_cannot_enable_a_deferred_tool(tmp_path):
    import io
    from zipfile import ZipFile

    from test_answer_verification import execute, setup
    from test_deep_worker import instruction
    from test_harness_review_followups import tools_for

    from agentos import skills

    store = setup(tmp_path, designated=False)
    ops = tools_for(store, False, *((f"read_{i}", True) for i in range(9)))
    selected = [ops[f"read_{i}"]["id"] for i in range(8)]
    target = selected[0]
    data = io.BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr(
            "demo-brief/SKILL.md",
            "---\nname: demo-brief\ndescription: Prepare a brief.\n"
            f"metadata:\n  include_tools: {target}\n---\nPrepare the brief.",
        )
    bundle = skills.preview(data.getvalue())
    release = skills.publish(store, OWNER["ws"], bundle, bundle["digest"])
    agent = store.save_agent(
        OWNER,
        {
            "name": "Reader",
            "instructions": "Prepare a brief.",
            "model": "",
            "tools": selected,
            "skill_ids": [release["id"]],
        },
    )
    tid = store.enqueue(OWNER, "Prepare", "one", agent=agent["id"])["thread_id"]
    path = "/mcp-tools/" + target.replace("_", "-") + "/SKILL.md"
    steps = iter(
        [
            instruction("read_file", {"file_path": "/skills/demo-brief/SKILL.md"}, "skill"),
            instruction("read_file", {"file_path": path}, "disclose"),
            {"content": "Done"},
        ]
    )
    bound = []

    def respond(req):
        data = json.loads(req.content)
        bound.append({tool["function"]["name"] for tool in data["tools"]} & set(selected))
        return reply(next(steps))

    await execute(store, respond)
    assert store.thread(OWNER, tid)["status"] == "completed"
    assert bound == [set(), set(), {target}]
