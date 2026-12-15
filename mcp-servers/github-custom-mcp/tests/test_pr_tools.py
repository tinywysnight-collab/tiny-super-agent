"""MCP protocol tests for discovery, strict argument validation, get_pr_overview, and get_pr_diff."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from github_custom_mcp.config import ServerConfig
from github_custom_mcp.server import create_app

from .mock_github import (
    BASE_SHA_42,
    HEAD_SHA_42_V1,
    PAT_A,
    PAT_B,
    MockGitHubState,
    create_mock_github_app,
)


@asynccontextmanager
async def open_mcp_session(
    state: MockGitHubState,
    *,
    token: str = PAT_A,
    cache_max_entries: int = 256,
) -> AsyncIterator[ClientSession]:
    mock_app, _ = create_mock_github_app(state)
    cfg = ServerConfig(
        github_api_base="http://127.0.0.1:18080",
        cache_max_entries=cache_max_entries,
    )
    app = create_app(cfg, http_transport=httpx.ASGITransport(app=mock_app))
    async with (
        app.lifespan(),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8765",
            headers={"Authorization": f"Bearer {token}"},
        ) as http,
        streamable_http_client("http://127.0.0.1:8765/mcp", http_client=http) as (
            read,
            write,
            _,
        ),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        yield session


async def test_discovery_annotations_strict_schema_and_zero_upstream_calls() -> None:
    st = MockGitHubState()
    async with open_mcp_session(st) as session:
        init_res = await session.initialize()
        assert init_res.instructions is not None
        assert 0 < len(init_res.instructions) < 600

        tools_res = await session.list_tools()
        names = [t.name for t in tools_res.tools]
        assert names == [
            "get_pr_overview",
            "get_pr_diff",
            "read_repo_file",
            "list_repo_tree",
            "get_pr_comments",
            "get_pr_commits",
        ]
        for tool in tools_res.tools:
            assert tool.annotations is not None
            assert tool.annotations.readOnlyHint is True
            assert tool.annotations.destructiveHint is False
            assert tool.annotations.idempotentHint is True
            assert tool.annotations.openWorldHint is True
            assert tool.inputSchema.get("additionalProperties") is False
        assert st.request_count == 0


async def test_strict_raw_argument_validation_and_upstream_errors() -> None:
    st = MockGitHubState()
    async with open_mcp_session(st) as session:
        # Missing required pull_number
        r_miss = await session.call_tool("get_pr_overview", {"owner": "acme", "repo": "payments"})
        assert r_miss.isError is True
        assert r_miss.structuredContent is not None
        assert r_miss.structuredContent["error_code"] == "invalid_argument"
        assert r_miss.structuredContent["action"] == "fix_arguments"

        # Wrong string type
        r_str = await session.call_tool(
            "get_pr_overview", {"owner": "acme", "repo": "payments", "pull_number": "xyz"}
        )
        assert r_str.isError is True
        assert r_str.structuredContent is not None
        assert r_str.structuredContent["error_code"] == "invalid_argument"

        # Coercible boolean True must NOT silently become PR #1
        r_bool = await session.call_tool(
            "get_pr_overview", {"owner": "acme", "repo": "payments", "pull_number": True}
        )
        assert r_bool.isError is True
        assert r_bool.structuredContent is not None
        assert r_bool.structuredContent["error_code"] == "invalid_argument"

        # Undeclared legacy page=2 argument must NOT silently return page 1
        r_page2 = await session.call_tool(
            "get_pr_overview",
            {"owner": "acme", "repo": "payments", "pull_number": 42, "page": 2},
        )
        assert r_page2.isError is True
        assert r_page2.structuredContent is not None
        assert r_page2.structuredContent["error_code"] == "invalid_argument"

        # Zero upstream requests across all 4 invalid-argument calls!
        assert st.request_count == 0

        # Rate limited & 404
        r_rl = await session.call_tool(
            "get_pr_overview", {"owner": "acme", "repo": "throttled", "pull_number": 1}
        )
        assert r_rl.isError is True
        assert r_rl.structuredContent is not None
        assert r_rl.structuredContent["error_code"] == "rate_limited"
        assert r_rl.structuredContent["retry_after_seconds"] == 20

        r_404 = await session.call_tool(
            "get_pr_overview", {"owner": "acme", "repo": "payments", "pull_number": 9999}
        )
        assert r_404.isError is True
        assert r_404.structuredContent is not None
        assert r_404.structuredContent["error_code"] == "not_found"

    # 403 forbidden with PAT_B
    async with open_mcp_session(st, token=PAT_B) as session_b:
        r_403 = await session_b.call_tool(
            "get_pr_overview", {"owner": "acme", "repo": "payments", "pull_number": 42}
        )
        assert r_403.isError is True
        assert r_403.structuredContent is not None
        assert r_403.structuredContent["error_code"] == "forbidden"
        assert "Forbidden: resource not accessible" in r_403.content[0].text


async def test_pr_overview_filtering_pagination_races_and_3001_truncation() -> None:
    st = MockGitHubState()
    async with open_mcp_session(st) as session:
        # Filtered overview
        res = await session.call_tool(
            "get_pr_overview",
            {
                "owner": "acme",
                "repo": "payments",
                "pull_number": 42,
                "languages": ["py"],
                "path_prefixes": ["src/"],
                "exclude_prefixes": ["src/generated/"],
            },
        )
        assert res.isError is False
        assert len(res.content[0].text) < 16000
        data = res.structuredContent
        assert data is not None
        assert data["pr_revision"] == f"{BASE_SHA_42}:{HEAD_SHA_42_V1}"
        assert data["total_pr_files"] == 6
        assert data["scanned_files"] == 6
        assert data["coverage_complete"] is True
        assert data["upstream_truncated"] is False
        assert [f["filename"] for f in data["files"]] == [
            "src/billing/calc.py",
            "src/billing/quotes_heavy.py",
        ]

        # Multi-page cursor pagination
        collected: list[str] = []
        cursor: str | None = None
        while True:
            page = await session.call_tool(
                "get_pr_overview",
                {"owner": "acme", "repo": "payments", "pull_number": 42, "per_page": 2, "cursor": cursor},
            )
            assert page.isError is False
            pdata = page.structuredContent
            assert pdata is not None
            collected.extend(f["filename"] for f in pdata["files"])
            if not pdata["has_more"]:
                break
            cursor = pdata["next_cursor"]
        assert len(collected) == 6
        assert len(set(collected)) == 6

        # Same-revision filter change on continuation cursor -> cursor_mismatch
        p1 = await session.call_tool(
            "get_pr_overview",
            {"owner": "acme", "repo": "payments", "pull_number": 42, "languages": ["python"], "per_page": 1},
        )
        assert p1.structuredContent is not None
        cur1 = p1.structuredContent["next_cursor"]
        mismatch = await session.call_tool(
            "get_pr_overview",
            {
                "owner": "acme",
                "repo": "payments",
                "pull_number": 42,
                "languages": ["javascript"],
                "per_page": 1,
                "cursor": cur1,
            },
        )
        assert mismatch.isError is True
        assert mismatch.structuredContent is not None
        assert mismatch.structuredContent["error_code"] == "cursor_mismatch"

        # Single-page mid-call race (head SHA changes between GET /pulls/42 and single-page /files)
        st.race_next_files_fetch = True
        raced = await session.call_tool(
            "get_pr_overview", {"owner": "acme", "repo": "payments", "pull_number": 42}
        )
        assert raced.isError is True
        assert raced.structuredContent is not None
        assert raced.structuredContent["error_code"] == "pr_revision_changed"
        st.reset()

        # Between-page PR push -> pr_revision_changed
        p1_clean = await session.call_tool(
            "get_pr_overview",
            {"owner": "acme", "repo": "payments", "pull_number": 42, "per_page": 2},
        )
        assert p1_clean.structuredContent is not None
        cur_clean = p1_clean.structuredContent["next_cursor"]
        st.head_sha_42 = "9" * 40
        p2_pushed = await session.call_tool(
            "get_pr_overview",
            {"owner": "acme", "repo": "payments", "pull_number": 42, "per_page": 2, "cursor": cur_clean},
        )
        assert p2_pushed.isError is True
        assert p2_pushed.structuredContent is not None
        assert p2_pushed.structuredContent["error_code"] == "pr_revision_changed"
        st.reset()

        # 3,001-file truncated PR where sole src/ match is beyond 3,000
        trunc = await session.call_tool(
            "get_pr_overview",
            {"owner": "acme", "repo": "payments", "pull_number": 3001, "path_prefixes": ["src/"]},
        )
        assert trunc.isError is False
        tdata = trunc.structuredContent
        assert tdata is not None
        assert tdata["total_pr_files"] == 3001
        assert tdata["scanned_files"] == 3000
        assert tdata["matched_files"] == 0
        assert tdata["upstream_truncated"] is True
        assert tdata["coverage_complete"] is False
        assert tdata["coverage_warning"] is not None


async def test_pr_diff_quote_budget_oversized_line_races_and_patchless() -> None:
    st = MockGitHubState()
    async with open_mcp_session(st) as session:
        # Quote-dense diff stays <= 12,000 (< 16,000) serialized chars per page
        cursor: str | None = None
        quote_parts: list[str] = []
        while True:
            res = await session.call_tool(
                "get_pr_diff",
                {
                    "owner": "acme",
                    "repo": "payments",
                    "pull_number": 42,
                    "files": ["src/billing/quotes_heavy.py"],
                    "cursor": cursor,
                },
            )
            assert res.isError is False
            assert len(res.content[0].text) <= 12000
            d = res.structuredContent
            assert d is not None
            if d["continued_from_previous"] and quote_parts:
                quote_parts[-1] += d["diff"]
            else:
                quote_parts.append(d["diff"])
            if not d["has_more"]:
                break
            cursor = d["next_cursor"]
        assert "\n".join(quote_parts).count("QUOTE_DIFF_TAIL_552") == 1

        # 2,500-char single line under max_chars=1500
        cursor = None
        calc_parts: list[str] = []
        while True:
            res = await session.call_tool(
                "get_pr_diff",
                {
                    "owner": "acme",
                    "repo": "payments",
                    "pull_number": 42,
                    "files": ["src/billing/calc.py"],
                    "max_chars": 1500,
                    "cursor": cursor,
                },
            )
            assert res.isError is False
            assert len(res.content[0].text) <= 1500
            d = res.structuredContent
            assert d is not None
            if d["continued_from_previous"] and calc_parts:
                calc_parts[-1] += d["diff"]
            else:
                calc_parts.append(d["diff"])
            if not d["has_more"]:
                break
            cursor = d["next_cursor"]
        full_calc_diff = "\n".join(calc_parts)
        assert full_calc_diff.count("TAIL_SENTINEL_END_991") == 1
        assert "10:10      subtotal = 100" in full_calc_diff
        assert "11:- -    tax = 5" in full_calc_diff
        assert "-:11 +    tax = 8" in full_calc_diff

        # Single-page mid-call race on get_pr_diff
        st.race_next_files_fetch = True
        raced = await session.call_tool(
            "get_pr_diff",
            {"owner": "acme", "repo": "payments", "pull_number": 42, "files": ["src/billing/calc.py"]},
        )
        assert raced.isError is True
        assert raced.structuredContent is not None
        assert raced.structuredContent["error_code"] == "pr_revision_changed"
        st.reset()

        # Patchless and binary notices
        patchless = await session.call_tool(
            "get_pr_diff",
            {
                "owner": "acme",
                "repo": "payments",
                "pull_number": 42,
                "files": ["assets/logo.png", "src/generated/proto_pb2.py"],
            },
        )
        assert patchless.isError is False
        assert patchless.structuredContent is not None
        assert patchless.structuredContent["diff"].count("read_repo_file") == 2
