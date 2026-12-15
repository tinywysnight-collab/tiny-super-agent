"""End-to-end Streamable HTTP integration tests (live Uvicorn TCP when permitted, ASGI lifespan fallback in no-net sandboxes)."""

import asyncio
import logging
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from github_custom_mcp.config import ServerConfig
from github_custom_mcp.server import create_app

from .mock_github import (
    BLOB_CALC_V1,
    BLOB_CALC_V2,
    HEAD_SHA_42_V1,
    PAT_A,
    PAT_A2,
    PAT_B,
    PAT_BAD,
    create_mock_github_app,
)


def _loopback_tcp_connect_allowed() -> bool:
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    cli = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]
        cli.settimeout(0.5)
        cli.connect(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        cli.close()
        srv.close()


@asynccontextmanager
async def _run_asgi_lifespan_protocol(app: Any) -> AsyncIterator[None]:
    """Drive the exact ASGI 3.0 lifespan protocol messages that Uvicorn sends."""
    in_q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    out_q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    await in_q.put({"type": "lifespan.startup"})
    task = asyncio.create_task(app({"type": "lifespan"}, in_q.get, out_q.put))
    started = await out_q.get()
    assert started["type"] == "lifespan.startup.complete"
    try:
        yield
    finally:
        await in_q.put({"type": "lifespan.shutdown"})
        stopped = await out_q.get()
        assert stopped["type"] == "lifespan.shutdown.complete"
        await task


@asynccontextmanager
async def _serve_endpoint(
    app: Any,
    *,
    use_tcp: bool,
    fallback_url: str,
) -> AsyncIterator[tuple[str, httpx.AsyncBaseTransport | None]]:
    if not use_tcp:
        if hasattr(app, "router"):
            async with app.router.lifespan_context(app):
                yield fallback_url, httpx.ASGITransport(app=app)
        else:
            async with _run_asgi_lifespan_protocol(app):
                yield fallback_url, httpx.ASGITransport(app=app)
        return

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    sock.listen(128)
    port = sock.getsockname()[1]

    uv_cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="info", access_log=False)
    server = uvicorn.Server(uv_cfg)
    task = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        for _ in range(100):
            if server.started:
                break
            await asyncio.sleep(0.02)
        assert server.started is True
        yield f"http://127.0.0.1:{port}", None
    finally:
        server.should_exit = True
        await task
        sock.close()


async def test_live_e2e_all_tools_races_isolation_and_zero_token_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    use_tcp = _loopback_tcp_connect_allowed()
    mock_app, _ = create_mock_github_app()

    async with _serve_endpoint(
        mock_app, use_tcp=use_tcp, fallback_url="http://127.0.0.1:18080"
    ) as (mock_url, mock_transport):
        mcp_cfg = ServerConfig(
            github_api_base=mock_url,
            host="127.0.0.1",
            port=8765,
            cache_max_entries=2,
        )
        mcp_app = create_app(mcp_cfg, http_transport=mock_transport)
        async with (
            _serve_endpoint(
                mcp_app, use_tcp=use_tcp, fallback_url="http://127.0.0.1:8765"
            ) as (mcp_url, mcp_transport),
            httpx.AsyncClient(transport=mock_transport) as mock_ctrl,
            httpx.AsyncClient(transport=mcp_transport) as raw_http,
        ):
            # 1. /healthz and 404/405 routes + missing/blank Bearer 401
            h_resp = await raw_http.get(f"{mcp_url}/healthz")
            assert h_resp.status_code == 200
            assert h_resp.json() == {"status": "ok"}

            head_resp = await raw_http.head(f"{mcp_url}/healthz")
            assert head_resp.status_code == 200

            m405 = await raw_http.post(f"{mcp_url}/healthz")
            assert m405.status_code == 405

            n404 = await raw_http.get(f"{mcp_url}/unknown")
            assert n404.status_code == 404

            no_auth = await raw_http.post(
                f"{mcp_url}/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
            )
            assert no_auth.status_code == 401

            # 2. Post-initialize tool-call HTTP 401
            init_ok = await raw_http.post(
                f"{mcp_url}/mcp",
                headers={
                    "Authorization": f"Bearer {PAT_BAD}",
                    "Accept": "application/json, text/event-stream",
                },
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-11-25",
                        "capabilities": {},
                        "clientInfo": {"name": "e2e", "version": "1.0"},
                    },
                },
            )
            assert init_ok.status_code == 200
            call_401 = await raw_http.post(
                f"{mcp_url}/mcp",
                headers={
                    "Authorization": f"Bearer {PAT_BAD}",
                    "Accept": "application/json, text/event-stream",
                },
                json={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "get_pr_overview",
                        "arguments": {"owner": "acme", "repo": "payments", "pull_number": 42},
                    },
                },
            )
            assert call_401.status_code == 401
            assert PAT_BAD not in call_401.text

            # 3. Full MCP ClientSession workflow across all 6 tools, races, and budgets
            async with (
                httpx.AsyncClient(
                    transport=mcp_transport, headers={"Authorization": f"Bearer {PAT_A}"}
                ) as http_a,
                httpx.AsyncClient(
                    transport=mcp_transport, headers={"Authorization": f"Bearer {PAT_A2}"}
                ) as http_a2,
                httpx.AsyncClient(
                    transport=mcp_transport, headers={"Authorization": f"Bearer {PAT_B}"}
                ) as http_b,
                streamable_http_client(f"{mcp_url}/mcp", http_client=http_a) as (ra, wa, _),
                streamable_http_client(f"{mcp_url}/mcp", http_client=http_a2) as (ra2, wa2, _),
                streamable_http_client(f"{mcp_url}/mcp", http_client=http_b) as (rb, wb, _),
                ClientSession(ra, wa) as sess_a,
                ClientSession(ra2, wa2) as sess_a2,
                ClientSession(rb, wb) as sess_b,
            ):
                await sess_a.initialize()
                await sess_a2.initialize()
                await sess_b.initialize()

                # Raw argument validation (page=2, pull_number=True, missing pull_number)
                stats_before = (await mock_ctrl.get(f"{mock_url}/fixture/stats")).json()[
                    "request_count"
                ]
                for bad_args in (
                    {"owner": "acme", "repo": "payments", "pull_number": 42, "page": 2},
                    {"owner": "acme", "repo": "payments", "pull_number": True},
                    {"owner": "acme", "repo": "payments"},
                ):
                    r_bad = await sess_a.call_tool("get_pr_overview", bad_args)
                    assert r_bad.isError is True
                    assert r_bad.structuredContent is not None
                    assert r_bad.structuredContent["error_code"] == "invalid_argument"
                stats_after = (await mock_ctrl.get(f"{mock_url}/fixture/stats")).json()[
                    "request_count"
                ]
                assert stats_after == stats_before

                # Same-origin redirect works; cross-origin redirect blocked
                r_redir_ok = await sess_a.call_tool(
                    "get_pr_overview",
                    {"owner": "acme", "repo": "old-payments", "pull_number": 42},
                )
                assert r_redir_ok.isError is False
                r_redir_evil = await sess_a.call_tool(
                    "get_pr_overview",
                    {"owner": "acme", "repo": "evil-redirect", "pull_number": 42},
                )
                assert r_redir_evil.isError is True
                assert r_redir_evil.structuredContent is not None
                assert r_redir_evil.structuredContent["error_code"] == "redirect_blocked"

                # Quote-dense diff < 16,000 serialized chars
                cur: str | None = None
                diff_chunks: list[str] = []
                while True:
                    d_res = await sess_a.call_tool(
                        "get_pr_diff",
                        {
                            "owner": "acme",
                            "repo": "payments",
                            "pull_number": 42,
                            "files": ["src/billing/quotes_heavy.py"],
                            "cursor": cur,
                        },
                    )
                    assert d_res.isError is False
                    assert len(d_res.content[0].text) < 16000
                    dd = d_res.structuredContent
                    assert dd is not None
                    if dd["continued_from_previous"] and diff_chunks:
                        diff_chunks[-1] += dd["diff"]
                    else:
                        diff_chunks.append(dd["diff"])
                    if not dd["has_more"]:
                        break
                    cur = dd["next_cursor"]
                assert "\n".join(diff_chunks).count("QUOTE_DIFF_TAIL_552") == 1

                # Single-page mid-call PR /files race via /fixture/race-next-files-fetch
                await mock_ctrl.post(f"{mock_url}/fixture/race-next-files-fetch")
                r_race = await sess_a.call_tool(
                    "get_pr_overview",
                    {"owner": "acme", "repo": "payments", "pull_number": 42},
                )
                assert r_race.isError is True
                assert r_race.structuredContent is not None
                assert r_race.structuredContent["error_code"] == "pr_revision_changed"
                await mock_ctrl.post(f"{mock_url}/fixture/reset")

                # Intra-call comment page-shift race via /fixture/race-next-comments-page
                await mock_ctrl.post(f"{mock_url}/fixture/race-next-comments-page")
                c_race = await sess_a.call_tool(
                    "get_pr_comments",
                    {
                        "owner": "acme",
                        "repo": "payments",
                        "pull_number": 102,
                        "kind": "review",
                        "path_prefixes": ["src/"],
                    },
                )
                assert c_race.isError is True
                assert c_race.structuredContent is not None
                assert c_race.structuredContent["error_code"] == "comments_changed"
                await mock_ctrl.post(f"{mock_url}/fixture/reset")

                # Concurrent multi-PAT cache isolation (PAT_A, PAT_A2, PAT_B)
                f_a, f_a2, f_b = await asyncio.gather(
                    sess_a.call_tool(
                        "read_repo_file",
                        {
                            "owner": "acme",
                            "repo": "payments",
                            "path": "src/billing/calc.py",
                            "ref": HEAD_SHA_42_V1,
                            "start_line": 1,
                            "end_line": 10,
                        },
                    ),
                    sess_a2.call_tool(
                        "read_repo_file",
                        {
                            "owner": "acme",
                            "repo": "payments",
                            "path": "src/billing/calc.py",
                            "ref": HEAD_SHA_42_V1,
                            "start_line": 1,
                            "end_line": 10,
                        },
                    ),
                    sess_b.call_tool(
                        "read_repo_file",
                        {
                            "owner": "acme",
                            "repo": "payments",
                            "path": "src/billing/calc.py",
                            "ref": HEAD_SHA_42_V1,
                            "start_line": 1,
                            "end_line": 10,
                        },
                    ),
                )
                assert f_a.isError is False
                assert f_a2.isError is False
                assert (
                    f_a.structuredContent is not None
                    and f_a.structuredContent["cache_hit"] is False
                )
                assert (
                    f_a2.structuredContent is not None
                    and f_a2.structuredContent["cache_hit"] is False
                )
                assert f_b.isError is True
                assert f_b.structuredContent is not None
                assert f_b.structuredContent["error_code"] == "forbidden"

                # Pinned-blob cache semantics
                p1_branch = await sess_a.call_tool(
                    "read_repo_file",
                    {
                        "owner": "acme",
                        "repo": "payments",
                        "path": "src/billing/calc.py",
                        "ref": "feature/review",
                        "start_line": 1,
                        "end_line": 200,
                        "max_chars": 1500,
                    },
                )
                assert p1_branch.structuredContent is not None
                assert p1_branch.structuredContent["blob_sha"] == BLOB_CALC_V1
                branch_cur = p1_branch.structuredContent["next_cursor"]
                await mock_ctrl.post(f"{mock_url}/fixture/mutate-branch")
                p2_in_ttl = await sess_a.call_tool(
                    "read_repo_file",
                    {
                        "owner": "acme",
                        "repo": "payments",
                        "path": "src/billing/calc.py",
                        "ref": "feature/review",
                        "max_chars": 1500,
                        "cursor": branch_cur,
                    },
                )
                assert p2_in_ttl.isError is False
                assert p2_in_ttl.structuredContent is not None
                assert p2_in_ttl.structuredContent["blob_sha"] == BLOB_CALC_V1

                await sess_a.call_tool(
                    "read_repo_file",
                    {
                        "owner": "acme",
                        "repo": "payments",
                        "path": "src/billing/b.py",
                        "ref": HEAD_SHA_42_V1,
                    },
                )
                await sess_a.call_tool(
                    "read_repo_file",
                    {
                        "owner": "acme",
                        "repo": "payments",
                        "path": "src/billing/c.py",
                        "ref": HEAD_SHA_42_V1,
                    },
                )
                await sess_a.call_tool(
                    "read_repo_file",
                    {
                        "owner": "acme",
                        "repo": "payments",
                        "path": "src/billing/calc.py",
                        "ref": "feature/review",
                        "start_line": 1,
                        "end_line": 5,
                    },
                )
                p2_evicted = await sess_a.call_tool(
                    "read_repo_file",
                    {
                        "owner": "acme",
                        "repo": "payments",
                        "path": "src/billing/calc.py",
                        "ref": "feature/review",
                        "max_chars": 1500,
                        "cursor": branch_cur,
                    },
                )
                assert p2_evicted.isError is True
                assert p2_evicted.structuredContent is not None
                assert p2_evicted.structuredContent["error_code"] == "file_revision_changed"
                assert p2_evicted.structuredContent["current_revision"] == BLOB_CALC_V2

                tr = await sess_a.call_tool(
                    "list_repo_tree",
                    {"owner": "acme", "repo": "payments", "ref": HEAD_SHA_42_V1, "limit": 10},
                )
                assert tr.isError is False
                cm = await sess_a.call_tool(
                    "get_pr_commits",
                    {"owner": "acme", "repo": "payments", "pull_number": 42},
                )
                assert cm.isError is False

    # Zero token disclosure in any captured log message!
    combined_logs = "\n".join(caplog.messages)
    for secret in (PAT_A, PAT_A2, PAT_B, PAT_BAD):
        assert secret not in combined_logs
