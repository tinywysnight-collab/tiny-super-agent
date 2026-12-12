import asyncio
import json

import httpx
import pytest

from agentos import mcp_connections as mcp


async def test_fragmented_stream():
    from agentos.model_stream import completion

    chunks = [
        {
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "tool_calls": [
                            {"index": 1, "id": "b", "function": {"name": "two", "arguments": "{"}},
                            {"index": 0, "id": "a", "function": {"name": "one", "arguments": "{}"}},
                        ]
                    },
                }
            ]
        },
        {
            "choices": [
                {
                    "index": 0,
                    "delta": {"tool_calls": [{"index": 1, "function": {"arguments": "}"}}]},
                    "finish_reason": "tool_calls",
                }
            ]
        },
        {"choices": [], "usage": {"completion_tokens": 3}},
    ]
    body = "".join("data: " + json.dumps(c) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
    timing = {}
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, headers={"content-type": "text/event-stream"}, text=body)
        )
    ) as h:
        data = await completion(h, "https://fixture", {}, {"stream": True}, timing)
    assert [c["id"] for c in data["choices"][0]["message"]["tool_calls"]] == ["a", "b"]
    assert (
        data["usage"]["completion_tokens"] == 3
        and timing["last_data_ms"] >= timing["first_data_ms"]
    )


async def test_stream_interruption():
    from agentos.model_stream import StreamFailure, completion

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                text='data: {"choices":[{"index":0,"delta":{"content":"hello"}}]}\n\n',
            )
        )
    ) as h:
        with pytest.raises(StreamFailure, match="model_stream_incomplete"):
            await completion(h, "https://fixture", {}, {"stream": True}, {})


@pytest.mark.parametrize("mode", ["long", "first", "stall"])
async def test_socket_read_timeout_is_per_idle_gap(mode):
    from agentos.model_stream import StreamFailure, completion

    idle = 0.3
    finished = asyncio.Event()

    async def serve(reader, writer):
        try:
            await reader.readuntil(b"\r\n\r\n")
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n"
            )
            await writer.drain()
            if mode != "first":
                for _ in range(5 if mode == "long" else 1):
                    writer.write(b'data: {"choices":[{"delta":{"content":"x"}}]}\n\n')
                    await writer.drain()
                    await asyncio.sleep(idle / 3)
            if mode == "long":
                writer.write(b'data: {"choices":[{"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')
                await writer.drain()
            else:
                await asyncio.sleep(idle * 1.3)
        finally:
            writer.close()
            await writer.wait_closed()
            finished.set()

    async with await asyncio.start_server(serve, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        timing = {}
        async with httpx.AsyncClient(timeout=idle, trust_env=False) as http:
            read = completion(http, f"http://127.0.0.1:{port}", {}, {"stream": True}, timing)
            if mode == "long":
                result = await read
                assert result["choices"][0]["message"]["content"] == "xxxxx"
                assert timing["duration_ms"] > idle * 1000
            else:
                expected = "model_first_data_timeout" if mode == "first" else "model_stream_stalled"
                with pytest.raises(StreamFailure, match=expected):
                    await read
                assert ("first_data_ms" in timing) == (mode == "stall")
            await asyncio.wait_for(finished.wait(), 3)


async def test_run_session_lifecycle(monkeypatch):
    from contextlib import asynccontextmanager

    opened, closed = [], []

    @asynccontextmanager
    async def fake(url, token):
        opened.append(token)
        try:
            yield object(), None
        finally:
            closed.append(token)

    monkeypatch.setattr(mcp, "session", fake)
    async with mcp.run_sessions() as pool:
        a, _ = await pool.client("srv", "https://test", "alice", "revision1", "token")
        b, _ = await pool.client("srv", "https://test", "alice", "revision1", "token")
        assert a is b
        c, _ = await pool.client("srv", "https://test", "alice", "revision2", "token")
        assert c is not a and closed == ["token"]
    async with mcp.run_sessions() as other:
        d, _ = await other.client("srv", "https://test", "bob", "revision2", "token2")
        assert d is not c
    assert opened == closed


@pytest.mark.parametrize("short_reference", [False, True])
async def test_worker_preserves_provider_arguments_across_runs(
    tmp_path, monkeypatch, short_reference
):
    from test_deep_worker import instruction, reply

    from agentos.runtime import ChatModel, Worker
    from agentos.store import Problem, Settings, Store

    cfg = Settings(tmp_path / "partial.db", password="test")
    store = Store(cfg)
    store.initialize()
    with store.connection(True) as db:
        db.execute(
            "INSERT INTO mcp_servers(id,ws,name,url,auth,github) VALUES ('gh','workspace','GitHub','http://localhost/mcp','anonymous',1)"
        )
    definitions = [
        {
            "name": n,
            "inputSchema": {
                "type": "object",
                "properties": {
                    key: {"type": "integer" if key == "pullNumber" else "string"}
                    for key in ("repo", "owner", "ref", "path", "method", "pullNumber")
                },
            },
        }
        for n in ("pull_request_read", "get_file_contents")
    ]
    mcp.replace_catalog(store, "gh", definitions)
    ids = {e["name"]: e["id"] for e in mcp.catalog(store, "workspace")}
    user = {"id": "owner", "ws": "workspace"}
    agent = store.save_agent(
        user, {"name": "Review", "instructions": "", "model": "", "tools": list(ids.values())}
    )
    text = (
        "Review demo/sample PR #1"
        if short_reference
        else "Review https://github.com/demo/sample/pull/1"
    )
    thread = store.enqueue(user, text, "start", agent=agent["id"])["thread_id"]
    requests = []
    head = "v1"
    fail = True

    async def invoke(store, run, entry, args):
        if entry["name"] == "pull_request_read":
            return {"head": {"sha": head if args["pullNumber"] == 1 else "other-head"}}
        requests.append((args["path"], args.get("ref")))
        if args["path"] == "B" and fail:
            raise Problem(422, "mcp_tool_failed")
        return "Reviewed source " + args["path"]

    monkeypatch.setattr(mcp, "invoke", invoke)
    turns = []

    def reads(paths):
        for path in paths:
            turns.append(
                instruction(
                    ids["get_file_contents"],
                    {"owner": "demo", "repo": "sample", "path": path},
                    uuid4().hex,
                )
            )
        turns.append({"content": "Finished available files."})

    from uuid import uuid4

    async def no_local(*args):
        pytest.fail("unrelated tool")

    async def execute():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda req: reply(turns.pop(0)))
        ) as h:
            assert await Worker(Store(cfg), ChatModel(h), no_local).once()

    if short_reference:
        turns.append(
            instruction(
                ids["pull_request_read"],
                {"method": "get", "repo": "sample", "owner": "demo", "pullNumber": 1},
                uuid4().hex,
            )
        )
    reads("ABC")
    await execute()
    assert requests == [("A", None), ("B", None), ("C", None)]
    detail = store.thread(user, thread)
    assert detail["status"] == "completed"
    assert [c["status"] for c in detail["calls"]][-3:] == ["completed", "failed", "completed"]
    store.enqueue(user, "Continue", "resume", thread=thread)
    reads("ABC")
    fail = False
    await execute()
    assert requests[3:] == [("A", None), ("B", None), ("C", None)]
    head = "v2"
    store.enqueue(user, "Review the updated PR", "updated", thread=thread)
    reads("A")
    await execute()
    assert requests[-1] == ("A", None)
    store.enqueue(user, "Now review demo/sample PR #2", "other-pr", thread=thread)
    turns.append(
        instruction(
            ids["pull_request_read"],
            {"method": "get", "owner": "demo", "repo": "sample", "pullNumber": 2},
            uuid4().hex,
        )
    )
    reads("A")
    before = len(requests)
    await execute()
    assert requests[before:] == [("A", None)]


@pytest.mark.parametrize("legacy_pending", [False, True])
async def test_lost_write_receipt_reconciles_without_second_post(
    tmp_path, monkeypatch, legacy_pending
):
    from contextlib import asynccontextmanager

    from mcp.types import CallToolResult, TextContent

    from agentos.store import Problem, Settings, Store

    store = Store(Settings(tmp_path / "pub.db", password="test"))
    store.initialize()
    with store.connection(True) as db:
        db.execute(
            "INSERT INTO mcp_servers(id,ws,name,url,auth,github) VALUES ('gh','workspace','GitHub','http://localhost/mcp','anonymous',1)"
        )
    mcp.replace_catalog(
        store,
        "gh",
        [
            {"name": n, "inputSchema": {"type": "object"}}
            for n in ("pull_request_read", "add_issue_comment")
        ],
    )
    entries = mcp.catalog(store, "workspace")
    writer = next(e for e in entries if e["name"] == "add_issue_comment")
    agent = store.save_agent(
        {"id": "owner", "ws": "workspace"},
        {"name": "R", "model": "", "instructions": "", "tools": [e["id"] for e in entries]},
    )
    store.enqueue({"id": "owner", "ws": "workspace"}, "post review", "post", agent=agent["id"])
    run = store.claim()
    posted = []
    offline = True
    denied = True

    class Client:
        async def call_tool(self, name, args):
            if name == "add_issue_comment":
                if denied:
                    return CallToolResult(
                        isError=True, content=[TextContent(type="text", text="Forbidden")]
                    )
                posted.append({"id": 42 + len(posted), "body": args["body"]})
                raise Problem(502, "mcp_request_failed")
            if offline:
                raise Problem(502, "mcp_request_failed")
            return CallToolResult(content=[TextContent(type="text", text=json.dumps(posted))])

    @asynccontextmanager
    async def fixture(url, token):
        yield Client(), None

    monkeypatch.setattr(mcp, "session", fixture)
    args = {"owner": "demo", "repo": "sample", "issue_number": 7, "body": "Reviewed."}
    with pytest.raises(Problem, match="mcp_access_denied"):
        await mcp.invoke(store, run, writer, args)
    denied = False
    with pytest.raises(Problem, match="publication_unconfirmed"):
        await mcp.invoke(store, run, writer, args)
    if legacy_pending:
        with store.connection(True) as db:
            db.execute("ALTER TABLE pr_publication_attempts DROP COLUMN body_digest")
        store.initialize()
    offline = False
    other = args | {"body": "A different comment."}
    with pytest.raises(Problem, match="publication_unconfirmed"):
        await mcp.invoke(store, run, writer, other)
    result = await mcp.invoke(store, run, writer, args)
    assert result["status"] == "publication_confirmed" and len(posted) == 1
    assert (await mcp.invoke(store, run, writer, other))["comment_id"] == 43
    assert len(posted) == 2 and posted[1]["body"].startswith(other["body"])
