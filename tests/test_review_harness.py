"""Drive a real Worker with synthetic PR data and a scripted model transport."""

import asyncio
import json

import httpx
import pytest
from test_deep_worker import instruction, reply

from agentos import mcp_connections as mcp
from agentos.runtime import ChatModel, Worker
from agentos.store import Problem, Settings, Store


@pytest.mark.parametrize(
    "mode",
    [
        "denied",
        "repeat",
        "rate_limit",
        "write_denied",
        "natural",
        "reclaim",
        "new_head",
        "new_grant",
        "denied_en",
        "budget",
        "budget_failure",
        "patch_plan",
        "status_only",
        "ordinary",
        "unrelated_mcp",
        "summary_reclaim",
    ],
)
@pytest.mark.raw_requests
async def test_review_outcome(tmp_path, monkeypatch, mode):
    store = Store(Settings(tmp_path / "review.db", password="test"))
    store.initialize()
    user = {"id": "owner", "ws": "workspace"}
    with store.connection(True) as db:
        db.execute("UPDATE users SET locale='zh-CN' WHERE id='owner'")
        db.execute(
            "INSERT INTO mcp_servers(id,ws,name,url,auth,github) VALUES('gh','workspace','GitHub','http://localhost/mcp','anonymous',1)"
        )
    spec = {
        "type": "object",
        "properties": {k: {"type": "string"} for k in ("owner", "repo", "method", "body")},
    }
    spec["properties"]["pullNumber"] = {"type": "integer"}
    mcp.replace_catalog(
        store,
        "gh",
        [{"name": n, "inputSchema": spec, "annotations": {"readOnlyHint": n == "pull_request_read"}} for n in ("pull_request_read", "add_issue_comment")],
    )
    ids = {e["name"]: e["id"] for e in mcp.catalog(store, "workspace")}
    agent = store.save_agent(
        user, {"name": "Reviewer", "tools": list(ids.values()), "instructions": "", "model": ""}
    )
    thread = store.enqueue(
        user, "Review https://github.com/demo/repo/pull/1", "start", agent=agent["id"]
    )["thread_id"]
    if mode == "unrelated_mcp":
        with store.connection(True) as db:
            db.execute("UPDATE mcp_servers SET github=0 WHERE id='gh'")
    args = {"owner": "demo", "repo": "repo", "pullNumber": 1}
    source = "\n".join(f"+ source line {n} " + "x" * 75 for n in range(100))
    operations = []
    head = "revision-one"
    if mode == "denied_en":
        with store.connection(True) as db:
            db.execute("UPDATE users SET locale='en' WHERE id='owner'")

    async def invoke(store, run, entry, inputs):
        method = inputs.get("method")
        operations.append(method or entry["name"])
        if method == "get":
            return {"head": {"sha": head}}
        if method == "get_files":
            if mode == "patch_plan":
                return source
            return source
        raise Problem(403, "mcp_access_denied")

    monkeypatch.setattr(mcp, "invoke", invoke)
    script = [
        instruction(ids["pull_request_read"], args | {"method": m}, key)
        for m, key in [("get", "head"), ("get_files", "a")]
    ]

    def read(offset, limit, key, handle="a"):
        return instruction(
            "read_file",
            {"file_path": "/large_tool_results/" + handle, "offset": offset, "limit": limit},
            key,
        )

    if mode in ("repeat", "rate_limit"):
        script += [
            read(0, 40, "r1"),
            read(30, 30, "r2"),
            read(0, 8, "r3"),
            instruction(
                "grep",
                {"path": "/large_tool_results/a", "pattern": "line 12 ", "output_mode": "content"},
                "r4",
            ),
            {"tool_calls": read(0, 8, "same")["tool_calls"] + read(90, 40, "r5")["tool_calls"]},
            read(90, 10, "r6"),
            instruction(
                "grep",
                {"path": "/large_tool_results/a", "pattern": "absent", "output_mode": "content"},
                "g",
            ),
            read(120, 20, "outside"),
        ]
    elif mode in ("reclaim", "new_head", "new_grant"):
        script += [read(0, 40, "first"), read(0, 12, "duplicate1"), read(0, 12, "duplicate2")]
    elif mode in ("denied", "denied_en", "write_denied"):
        script.append(
            instruction(ids["pull_request_read"], args | {"method": "get_check_runs"}, "checks")
            if mode.startswith("denied")
            else instruction(ids["add_issue_comment"], args | {"body": "test"}, "write")
        )
    elif mode != "patch_plan":
        script += [read(n, 10, f"r{n}") for n in (10, 20, 30, 40)]
    requests = []
    interrupted = False
    stalled = asyncio.Event()

    async def provider(request):
        nonlocal interrupted
        requests.append(json.loads(request.content))
        if mode in ("ordinary", "status_only", "unrelated_mcp"):
            count = {"ordinary": 0, "status_only": 1, "unrelated_mcp": 2}[mode]
            msg = script.pop(0) if json.loads(request.content).get("tools") and len(requests) <= count else {"content": "Done."}
            return httpx.Response(
                200, json={"choices": [{"message": msg}], "usage": {"prompt_tokens": 1_500_000}}
            )
        if mode.startswith("budget") or mode == "summary_reclaim":
            if len(requests) <= 2:
                usage = {
                    "prompt_tokens": 1_499_999 if len(requests) == 1 else 1,
                    "completion_tokens": 100,
                    "prompt_tokens_details": {"cached_tokens": 1},
                }
                return httpx.Response(
                    200, json={"choices": [{"message": script.pop(0)}], "usage": usage}
                )
            if mode == "summary_reclaim":
                stalled.set()
                await asyncio.Event().wait()
            if mode == "budget_failure":
                return httpx.Response(429)
            return reply({"content": "Partial findings."})
        if mode == "patch_plan" and len(requests) == 3:
            page = requests[-1]["messages"][-1]["content"]
            calls = []
            assert "next offset=" in page
            for offset in (30, 60):
                calls.extend(read(offset, 5, f"w{offset}")["tool_calls"])
            return reply({"tool_calls": calls})
        if script:
            return reply(script.pop(0))
        if mode in ("reclaim", "new_head", "new_grant") and not interrupted:
            interrupted = True
            stalled.set()
            await asyncio.Event().wait()
        if mode == "rate_limit":
            return httpx.Response(429)
        if mode.startswith("denied"):
            assert "mcp_access_denied" in str(requests[-1]["messages"])
            return reply({"content": "Finding from source line 20. Checks unavailable."})
        return reply({"content": "Finding from source line 20."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        if mode in ("reclaim", "new_head", "new_grant", "summary_reclaim"):
            first = asyncio.create_task(Worker(store, ChatModel(http), None).once())
            await asyncio.wait_for(stalled.wait(), 5)
            first.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
            with store.connection(True) as db:
                db.execute("UPDATE runs SET lease_until=0 WHERE state='running'")
            if mode == "new_grant":
                with store.connection(True) as db:
                    db.execute(
                        "INSERT INTO mcp_credentials(member,server,secret,revision) VALUES(?,?,?,?)",
                        ("owner", "gh", "fixture", "new-revision"),
                    )
            if mode == "new_head":
                head = "revision-two"
            if mode == "reclaim":
                script.append(read(0, 12, "after-recovery"))
            else:
                script.append(instruction(ids["pull_request_read"], args | {"method": "get_files"}, "again"))
        await Worker(Store(store.cfg), ChatModel(http), None).once()
    detail = store.thread(user, thread)
    events = detail["execution_log"][0]["events"]
    if mode in ("ordinary", "status_only", "unrelated_mcp"):
        assert detail["status"] == "completed"
        assert sum(e["kind"] == "review_synthesis" for e in events) == int(mode != "ordinary")
        assert not any(e["kind"] == "review_coverage" for e in events)
        assert all("Batch independent" not in str(req["messages"][0]) for req in requests)
        assert len(requests) == {"ordinary": 1, "status_only": 2, "unrelated_mcp": 2}[mode]
        return
    if mode == "summary_reclaim":
        assert detail["status"] == "failed"
        assert detail["messages"][-1]["text"] == "review_summary_interrupted"
        assert len(requests) == 3 and operations == ["get"]
        return
    if mode.startswith("budget"):
        assert operations == ["get"]
        assert len(requests) == 3 and not requests[-1].get("tools")
        stops = [e["data"] for e in events if e["kind"] == "review_synthesis"]
        assert len(stops) == 1 and stops[0]["reason"] == "review_input_budget"
        assert stops[0]["input_tokens"] == stops[0]["input_limit"] == 1_500_000
        if mode == "budget_failure":
            assert detail["status"] == "failed"
            assert any(
                e["kind"] == "review_summary_failed" and e["data"]["error"] == "model_http_429"
                for e in events
            )
        else:
            assert detail["status"] == "completed"
            assert "1,500,000" in detail["messages"][-2]["text"]
            assert detail["messages"][-1]["text"] == "Partial findings."
            store.enqueue(user, "Review again", "next", thread=thread)
            replies = [
                instruction(ids["pull_request_read"], args | {"method": "get_files"}, "fresh"),
                {"content": "New run complete."},
            ]
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(lambda req: reply(replies.pop(0)))
            ) as next_http:
                await Worker(store, ChatModel(next_http), None).once()
            assert operations.count("get_files") == 1 and not replies
            assert store.thread(user, thread)["messages"][-1]["text"] == "New run complete."
        return
    if mode == "patch_plan":
        messages = requests[2]["messages"]
        assert "offset=" in messages[-1]["content"]
        assert "src/f2.py" not in messages[0]["content"]
        assert "source line 0" in messages[-2]["content"]
        assert "next offset=" not in messages[-2]["content"]
        assert len(requests) == 4 and detail["status"] == "completed"
        assert [m["tool_call_id"] for m in requests[-1]["messages"][-3:-1]] == ["w30", "w60"]
        return
    if mode == "write_denied":
        assert (
            detail["status"] == "failed" and detail["messages"][-1]["text"] == "mcp_access_denied"
        )
        return
    if mode.startswith("denied"):
        assert detail["status"] == "completed"
        answer = detail["messages"][-1]["text"]
        assert "Checks unavailable" in answer
        assert ("未核验的工具调用" if mode == "denied" else "Unverified tool calls") in answer
        assert operations.count("get_check_runs") == 1
        assert detail["calls"][-1]["status"] == "failed"
        assert "mcp_access_denied" in str(requests[-1]["messages"])
        return
    progress = [e["data"] for e in events if e["kind"] == "review_coverage"]
    assert progress
    triggers = [e for e in events if e["kind"] == "review_synthesis"]
    if mode in ("reclaim", "new_head", "new_grant"):
        # Re-fetching opaque data creates a fresh snapshot, regardless of the
        # provider's notion of head. Recovery alone cannot invent an alias.
        assert operations.count("get") == 1
        assert detail["status"] == "completed" and len(triggers) == int(mode == "reclaim")
        assert progress[-1]["streak"] == (3 if mode == "reclaim" else 0)
        return
    if mode == "natural":
        assert detail["status"] == "completed" and not triggers and requests[-1].get("tools")
        return
    assert [e["new_lines"] for e in progress[-7:]] == [20, 0, 0, 10, 0, 0, 0]
    assert progress[-4]["receipts"] == 2 and progress[-4]["streak"] == 0
    assert progress[-1]["streak"] == 3
    assert len(triggers) == 1 and not requests[-1].get("tools")
    assert detail["status"] == ("failed" if mode == "rate_limit" else "completed")
    assert any("Repeated references: /large_tool_results/a" in str(req["messages"])
               for req in requests)
    if mode == "rate_limit":
        assert detail["messages"][-1]["text"] == "model_http_429"


@pytest.mark.parametrize("declaration", ["mcp", "skill", "off"])
@pytest.mark.parametrize("trigger", ["budget", "repeats"])
async def test_portable_reader(tmp_path, monkeypatch, declaration, trigger):
    import io
    import zipfile

    from agentos import skills

    store = Store(Settings(tmp_path / "docs.db", password="test"))
    store.initialize()
    user = {"id": "owner", "ws": "workspace"}
    with store.connection(True) as db:
        db.execute("INSERT INTO mcp_servers(id,ws,name,url,auth,github) VALUES('docs','workspace','Docs','http://localhost/mcp','anonymous',0)")
    tool = {"name": "lookup_sections", "inputSchema": {"type": "object", "properties": {}}}
    if declaration == "mcp":
        tool["_meta"] = {"agentos/evidence": True}
    mcp.replace_catalog(store, "docs", [tool])
    tid = mcp.catalog(store, "workspace")[0]["id"]
    releases = []
    if declaration == "skill":
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("SKILL.md", "---\nname: documents\ndescription: Assess documents.\nmetadata: {agentos: {evidence_tools: [lookup_sections]}}\n---\nUse the supplied sources.")
        bundle = skills.preview(archive.getvalue())
        releases.append(skills.publish(store, "workspace", bundle, bundle["digest"])["id"])
    agent = store.save_agent(user, {"name": "Analyst", "model": "", "instructions": "", "tools": [tid], "skill_ids": releases})
    thread = store.enqueue(user, "Compare the supplied documents", "start", agent=agent["id"])["thread_id"]
    text = "\n".join(f"Document section {n}: " + "a" * 64 for n in range(120))
    reads = []

    async def invoke(store, run, entry, inputs):
        reads.append(entry["name"])
        return text

    monkeypatch.setattr(mcp, "invoke", invoke)
    payloads = []
    def respond(request):
        payload = json.loads(request.content)
        payloads.append(payload)
        step = len(payloads)
        if not payload.get("tools") or step > 5:
            return reply({"content": "Available evidence summarized."})
        msg = instruction(tid, {}, f"d{step}")
        if step > 1:
            msg = instruction("read_file", {"file_path": "/large_tool_results/d1", "offset": 0, "limit": 2}, f"r{step}")
        return httpx.Response(200, json={"choices": [{"message": msg}], "usage": {"prompt_tokens": 1_500_000 if trigger == "budget" else 20}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        await Worker(store, ChatModel(http), None).once()
    detail = store.thread(user, thread)
    assert detail["status"] == "completed"
    events = detail["execution_log"][0]["events"]
    stops = [e["data"]["reason"] for e in events if e["kind"] == "review_synthesis"]
    assert stops == ["review_input_budget" if trigger == "budget" else "review_no_progress"]
    assert not payloads[-1].get("tools")
    assert len(reads) == (0 if trigger == "budget" else 1)
    if trigger == "repeats":
        assert any(e["kind"] == "review_coverage" and e["data"]["streak"] == 3 for e in events)


@pytest.mark.parametrize("finish", ["natural", "limit"])
async def test_no_mcp_no_skill_missing_usage(tmp_path, monkeypatch, finish):
    from agentos import evidence_harness

    monkeypatch.setattr(evidence_harness, "TURN_LIMIT", 3)
    store = Store(Settings(tmp_path / "plain.db", password="test"))
    store.initialize()
    user = {"id": "owner", "ws": "workspace"}
    thread = store.enqueue(user, "Inspect the workspace", "start", agent="general")["thread_id"]
    requests = []

    def respond(request):
        payload = json.loads(request.content)
        requests.append(payload)
        if not payload.get("tools") or (finish == "natural" and len(requests) == 3):
            return reply({"content": "Inspection complete."})
        return reply(instruction("ls", {"path": "/"}, f"list-{len(requests)}"))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(store, ChatModel(http), None).once()
    detail = store.thread(user, thread)
    assert detail["status"] == "completed"
    events = detail["execution_log"][0]["events"]
    assert not any(e["kind"] == "review_coverage" for e in events)
    assert len(requests) == (4 if finish == "limit" else 3)
    assert len(detail["calls"]) == 2
    stops = [e["data"] for e in events if e["kind"] == "review_synthesis"]
    if finish == "limit":
        assert len(stops) == 1 and stops[0]["reason"] == "run_turn_limit"
        assert stops[0]["model_turns"] == 3 and stops[0]["input_tokens"] == 0
        assert not requests[-1].get("tools")
    else:
        assert not stops


@pytest.mark.parametrize("error", [Problem(422, "mcp_tool_failed"), ValueError("invalid argument"),
                                   httpx.ConnectError("unreachable")])
async def test_failed_document_call_keeps_independent_evidence(tmp_path, monkeypatch, error):
    store = Store(Settings(tmp_path / "documents.db", password="test"))
    store.initialize()
    user = {"id": "owner", "ws": "workspace"}
    with store.connection(True) as db:
        db.execute("""INSERT INTO mcp_servers(id,ws,name,url,auth,github)
                      VALUES('docs','workspace','Library','http://localhost/mcp','anonymous',0)""")
    mcp.replace_catalog(store, "docs", [{"name": "excerpt", "inputSchema": {
        "type": "object", "properties": {"document": {"type": "string"}}}}])
    tool = mcp.catalog(store, "workspace")[0]["id"]
    agent = store.save_agent(user, {"name": "Archivist", "model": "", "instructions": "", "tools": [tool]})
    thread = store.enqueue(user, "Check documents A and B.", "docs", agent=agent["id"])["thread_id"]
    observed = []

    async def fetch(store, run, entry, args):
        observed.append(args["document"])
        if args["document"] == "A":
            raise error
        return "Document B requires two signatures."

    monkeypatch.setattr(mcp, "invoke", fetch)
    batch = instruction(tool, {"document": "A"}, "first")
    batch["tool_calls"] += instruction(tool, {"document": "B"}, "second")["tool_calls"]

    def respond(request):
        if not observed:
            return reply(batch)
        messages = json.loads(request.content)["messages"]
        assert "unavailable" in messages[-2]["content"] and "two signatures" in messages[-1]["content"]
        return reply({"content": "B requires two signatures. A was unavailable."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(store, ChatModel(http), None).once()
    detail = store.thread(user, thread)
    assert detail["status"] == "completed" and observed == ["A", "B"]
    assert [call["status"] for call in detail["calls"]] == ["failed", "completed"]
    assert "Unverified tool calls: Library · excerpt" in detail["messages"][-1]["text"]
