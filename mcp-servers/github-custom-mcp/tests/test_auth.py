"""Unit tests for auth ASGI wrapper, HTTP 401 promotion, and structured error envelopes."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult

from github_custom_mcp.auth import (
    GitHubAuthError,
    ReviewASGIApp,
    current_auth,
    extract_bearer_token,
)
from github_custom_mcp.errors import (
    ToolFailure,
    build_error_result,
    build_success_result,
    redact_token,
)


def test_extract_bearer_token_variants() -> None:
    assert extract_bearer_token([(b"authorization", b"Bearer ghp_abc123")]) == "ghp_abc123"
    assert extract_bearer_token([(b"Authorization", b"bearer   ghp_trim  ")]) == "ghp_trim"
    assert extract_bearer_token([]) is None
    assert extract_bearer_token([(b"authorization", b"Bearer    ")]) is None
    assert extract_bearer_token([(b"authorization", b"Basic dXNlcjpwYXNz")]) is None
    assert extract_bearer_token([(b"authorization", b"Bearer bad\ntoken")]) is None


def test_structured_error_and_redaction() -> None:
    secret = "ghp_top_secret_pat_999"
    cleaned = redact_token(f"Failed calling upstream with {secret}", secret)
    assert secret not in cleaned
    assert "[REDACTED]" in cleaned

    err = ToolFailure(
        "rate_limited",
        "GitHub API rate limit exceeded.",
        retryable=True,
        action="wait_and_retry",
        retry_after_seconds=20,
        rate_limit_reset="2026-12-14T10:00:00Z",
    ).to_call_tool_result()
    assert err.isError is True
    assert err.structuredContent == {
        "error_code": "rate_limited",
        "message": "GitHub API rate limit exceeded.",
        "retryable": True,
        "action": "wait_and_retry",
        "retry_after_seconds": 20,
        "rate_limit_reset": "2026-12-14T10:00:00Z",
        "current_revision": None,
    }
    assert "rate_limited" in err.content[0].text or "rate limit" in err.content[0].text.lower()

    ok = build_success_result({"hello": "world"})
    assert ok.isError is False
    assert ok.structuredContent == {"hello": "world"}


async def test_asgi_healthz_missing_bearer_and_upstream_401_promotion() -> None:
    started = False
    stopped = False

    @asynccontextmanager
    async def resources() -> AsyncIterator[None]:
        nonlocal started, stopped
        started = True
        try:
            yield
        finally:
            stopped = True

    mcp = FastMCP("auth-test", stateless_http=True, json_response=True)

    @mcp.tool(structured_output=False)
    async def probe(fail_401: bool = False) -> CallToolResult:
        ctx = current_auth()
        if fail_401:
            ctx.upstream_unauthorized = True
            raise GitHubAuthError("Upstream 401")
        if ctx.token == "ghp_secret_err":
            return build_error_result(
                "not_found",
                redact_token(f"Missing PR for {ctx.token}", ctx.token),
                retryable=False,
                action="check_permissions_or_target",
            )
        return build_success_result({"digest_len": len(ctx.token_digest)})

    app = ReviewASGIApp(mcp.streamable_http_app(), resources)
    async with app.lifespan():
        assert started is True
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8765") as raw:
            health = await raw.get("/healthz")
            assert health.status_code == 200
            assert health.json() == {"status": "ok"}

            no_auth = await raw.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
            assert no_auth.status_code == 401
            assert no_auth.headers.get("www-authenticate") == "Bearer"

            blank_auth = await raw.post(
                "/mcp",
                headers={"Authorization": "Bearer    "},
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
            )
            assert blank_auth.status_code == 401
            assert "Bearer" not in blank_auth.text or "ghp_" not in blank_auth.text

        # Valid initialize + normal tool call + structured error without token leak
        async with (
            httpx.AsyncClient(
                transport=transport,
                base_url="http://127.0.0.1:8765",
                headers={"Authorization": "Bearer ghp_secret_err"},
            ) as authed,
            streamable_http_client("http://127.0.0.1:8765/mcp", http_client=authed) as (
                read,
                write,
                _,
            ),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            err_res = await session.call_tool("probe", {"fail_401": False})
            assert err_res.isError is True
            assert "ghp_secret_err" not in err_res.content[0].text

        # Post-initialize tool-call HTTP 401 promotion
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://127.0.0.1:8765",
            headers={"Authorization": "Bearer ghp_revoked_pat"},
        ) as bad_http:
            init_resp = await bad_http.post(
                "/mcp",
                headers={"Accept": "application/json, text/event-stream"},
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-11-25",
                        "capabilities": {},
                        "clientInfo": {"name": "t", "version": "1.0"},
                    },
                },
            )
            assert init_resp.status_code == 200
            call_resp = await bad_http.post(
                "/mcp",
                headers={"Accept": "application/json, text/event-stream"},
                json={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "probe", "arguments": {"fail_401": True}},
                },
            )
            assert call_resp.status_code == 401
            assert call_resp.headers.get("www-authenticate") == "Bearer"
            assert "ghp_revoked_pat" not in call_resp.text
    assert stopped is True
