"""MCP protocol tests for read_repo_file (caching, 1.5MiB, 30k line, pinned blob) and list_repo_tree."""

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from github_custom_mcp.config import ServerConfig
from github_custom_mcp.server import create_app

from .mock_github import (
    BLOB_CALC_V1,
    BLOB_CALC_V2,
    HEAD_SHA_42_V1,
    PAT_A,
    PAT_B,
    TREE_SHA_BRANCH_V1,
    TREE_SHA_BRANCH_V2,
    MockGitHubState,
    create_mock_github_app,
)
from .test_pr_tools import open_mcp_session


async def test_read_repo_file_inline_large_30k_and_edge_cases() -> None:
    st = MockGitHubState()
    async with open_mcp_session(st) as session:
        # 1. Normal <= 1 MiB file: cold = 1 GET, warm = 0 GETs
        before = st.request_count
        s1 = await session.call_tool(
            "read_repo_file",
            {
                "owner": "acme",
                "repo": "payments",
                "path": "src/billing/calc.py",
                "ref": HEAD_SHA_42_V1,
                "start_line": 1,
                "end_line": 100,
            },
        )
        assert s1.isError is False
        assert st.request_count - before == 1
        d1 = s1.structuredContent
        assert d1 is not None
        assert d1["cache_hit"] is False
        assert d1["total_lines"] == 260
        assert d1["returned_start_line"] == 1
        assert d1["returned_end_line"] == 100
        assert "1 | def calc_step_1_v1" in d1["content"]

        before_warm = st.request_count
        s2 = await session.call_tool(
            "read_repo_file",
            {
                "owner": "acme",
                "repo": "payments",
                "path": "src/billing/calc.py",
                "ref": HEAD_SHA_42_V1,
                "start_line": 101,
                "end_line": 200,
            },
        )
        assert s2.isError is False
        assert st.request_count - before_warm == 0
        assert s2.structuredContent is not None
        assert s2.structuredContent["cache_hit"] is True

        # Clamped end_line (250..400 -> 250..260) and start_line > total_lines (300..350 -> non-error empty)
        s_clamp = await session.call_tool(
            "read_repo_file",
            {
                "owner": "acme",
                "repo": "payments",
                "path": "src/billing/calc.py",
                "ref": HEAD_SHA_42_V1,
                "start_line": 250,
                "end_line": 400,
            },
        )
        assert s_clamp.isError is False
        assert s_clamp.structuredContent is not None
        assert s_clamp.structuredContent["returned_end_line"] == 260

        s_beyond = await session.call_tool(
            "read_repo_file",
            {
                "owner": "acme",
                "repo": "payments",
                "path": "src/billing/calc.py",
                "ref": HEAD_SHA_42_V1,
                "start_line": 300,
                "end_line": 350,
            },
        )
        assert s_beyond.isError is False
        assert s_beyond.structuredContent is not None
        assert s_beyond.structuredContent["total_lines"] == 260
        assert s_beyond.structuredContent["content"] == ""

        # 2. Large 1.5 MiB text file: cold = 2 GETs (object metadata + blob), warm = 0 GETs
        before_large = st.request_count
        l1 = await session.call_tool(
            "read_repo_file",
            {
                "owner": "acme",
                "repo": "payments",
                "path": "src/billing/large_report.py",
                "ref": HEAD_SHA_42_V1,
                "start_line": 1,
                "end_line": 50,
            },
        )
        assert l1.isError is False
        assert st.request_count - before_large == 2
        assert "object" in st.requests_log[-2]["accept"]

        before_large_warm = st.request_count
        l2 = await session.call_tool(
            "read_repo_file",
            {
                "owner": "acme",
                "repo": "payments",
                "path": "src/billing/large_report.py",
                "ref": HEAD_SHA_42_V1,
                "start_line": 51,
                "end_line": 100,
            },
        )
        assert l2.isError is False
        assert st.request_count - before_large_warm == 0
        assert l2.structuredContent is not None
        assert l2.structuredContent["cache_hit"] is True

        # 3. 30,000-character single-line file lossless cursor slicing
        cursor: str | None = None
        chunks: list[str] = []
        while True:
            sl = await session.call_tool(
                "read_repo_file",
                {
                    "owner": "acme",
                    "repo": "payments",
                    "path": "src/billing/minified_bundle.js",
                    "ref": HEAD_SHA_42_V1,
                    "start_line": 1,
                    "end_line": 1,
                    "cursor": cursor,
                },
            )
            assert sl.isError is False
            assert len(sl.content[0].text) <= 12000
            sd = sl.structuredContent
            assert sd is not None
            chunks.append(sd["content"])
            if not sd["has_more"]:
                break
            cursor = sd["next_cursor"]
        reconstructed = "".join(chunks)
        assert len(reconstructed) == 30000
        assert reconstructed.endswith("SINGLE_LINE_TAIL_773")
        assert reconstructed.count("SINGLE_LINE_TAIL_773") == 1

        # 4. 0-byte empty file and 5 error cases
        emp = await session.call_tool(
            "read_repo_file",
            {"owner": "acme", "repo": "payments", "path": "src/billing/empty.py", "ref": HEAD_SHA_42_V1},
        )
        assert emp.isError is False
        assert emp.structuredContent is not None
        assert emp.structuredContent["total_lines"] == 0

        for args, expected_code in [
            ({"start_line": 50, "end_line": 10, "path": "src/billing/calc.py"}, "invalid_argument"),
            ({"path": "src/billing"}, "unsupported_file"),
            ({"path": "assets/logo.png"}, "unsupported_file"),
            ({"path": "src/billing/huge.txt"}, "file_too_large"),
            ({"path": "src/missing.py"}, "not_found"),
        ]:
            err = await session.call_tool(
                "read_repo_file",
                {"owner": "acme", "repo": "payments", "ref": HEAD_SHA_42_V1, **args},
            )
            assert err.isError is True
            assert err.structuredContent is not None
            assert err.structuredContent["error_code"] == expected_code


async def test_cross_pat_isolation_and_pinned_blob_mutable_branch() -> None:
    st = MockGitHubState()
    mock_app, _ = create_mock_github_app(st)
    app = create_app(
        ServerConfig(github_api_base="http://127.0.0.1:18080", cache_max_entries=2),
        http_transport=httpx.ASGITransport(app=mock_app),
    )
    async with (
        app.lifespan(),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8765",
            headers={"Authorization": f"Bearer {PAT_A}"},
        ) as http_a,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8765",
            headers={"Authorization": f"Bearer {PAT_B}"},
        ) as http_b,
        streamable_http_client("http://127.0.0.1:8765/mcp", http_client=http_a) as (ra, wa, _),
        streamable_http_client("http://127.0.0.1:8765/mcp", http_client=http_b) as (rb, wb, _),
        ClientSession(ra, wa) as sess_a,
        ClientSession(rb, wb) as sess_b,
    ):
        await sess_a.initialize()
        await sess_b.initialize()

        # PAT_A caches calc.py on mutable branch feature/review (page 1 under max_chars=1500)
        p1 = await sess_a.call_tool(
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
        assert p1.isError is False
        assert p1.structuredContent is not None
        assert p1.structuredContent["blob_sha"] == BLOB_CALC_V1
        cur_v1 = p1.structuredContent["next_cursor"]
        assert cur_v1 is not None

        # Cross-PAT isolation: PAT_B misses PAT_A's cache and gets 403 forbidden
        before_b = st.request_count
        res_b = await sess_b.call_tool(
            "read_repo_file",
            {
                "owner": "acme",
                "repo": "payments",
                "path": "src/billing/calc.py",
                "ref": "feature/review",
                "start_line": 1,
                "end_line": 20,
            },
        )
        assert st.request_count > before_b
        assert res_b.isError is True
        assert res_b.structuredContent is not None
        assert res_b.structuredContent["error_code"] == "forbidden"
        assert "calc_step_1" not in res_b.content[0].text

        # Scenario A: Branch moves to BLOB_CALC_V2 while BLOB_CALC_V1 is STILL in cache -> 0 GETs, coherent V1!
        st.branch_calc_blob = BLOB_CALC_V2
        st.branch_calc_text = "def changed_v2(): pass\n" * 260
        before_in_ttl = st.request_count
        p2_coherent = await sess_a.call_tool(
            "read_repo_file",
            {
                "owner": "acme",
                "repo": "payments",
                "path": "src/billing/calc.py",
                "ref": "feature/review",
                "max_chars": 1500,
                "cursor": cur_v1,
            },
        )
        assert p2_coherent.isError is False
        assert st.request_count - before_in_ttl == 0
        assert p2_coherent.structuredContent is not None
        assert p2_coherent.structuredContent["cache_hit"] is True
        assert p2_coherent.structuredContent["blob_sha"] == BLOB_CALC_V1
        assert "_v1(" in p2_coherent.structuredContent["content"]

        # Scenario B: Evict calc.py (cache_max_entries=2) by reading 2 other files, then repopulate cache with V2!
        await sess_a.call_tool(
            "read_repo_file",
            {"owner": "acme", "repo": "payments", "path": "src/billing/b.py", "ref": "feature/review"},
        )
        await sess_a.call_tool(
            "read_repo_file",
            {"owner": "acme", "repo": "payments", "path": "src/billing/c.py", "ref": "feature/review"},
        )
        repop = await sess_a.call_tool(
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
        assert repop.isError is False
        assert repop.structuredContent is not None
        assert repop.structuredContent["blob_sha"] == BLOB_CALC_V2

        # Now old cur_v1 hits cached BLOB_CALC_V2 (0 upstream GETs) and MUST fail with file_revision_changed!
        before_stale_hit = st.request_count
        p2_mismatch = await sess_a.call_tool(
            "read_repo_file",
            {
                "owner": "acme",
                "repo": "payments",
                "path": "src/billing/calc.py",
                "ref": "feature/review",
                "max_chars": 1500,
                "cursor": cur_v1,
            },
        )
        assert st.request_count - before_stale_hit == 0
        assert p2_mismatch.isError is True
        assert p2_mismatch.structuredContent is not None
        assert p2_mismatch.structuredContent["error_code"] == "file_revision_changed"
        assert p2_mismatch.structuredContent["current_revision"] == BLOB_CALC_V2


async def test_list_repo_tree_slash_branch_mutation_and_truncation() -> None:
    st = MockGitHubState()
    async with open_mcp_session(st) as session:
        # Page 1 on slash-containing branch ref="feature/review"
        t1 = await session.call_tool(
            "list_repo_tree",
            {
                "owner": "acme",
                "repo": "payments",
                "ref": "feature/review",
                "path_prefix": "src/billing",
                "max_depth": 1,
                "languages": ["python"],
                "limit": 1,
            },
        )
        assert t1.isError is False
        d1 = t1.structuredContent
        assert d1 is not None
        assert d1["resolved_tree_sha"] == TREE_SHA_BRANCH_V1
        assert [e["path"] for e in d1["entries"]] == ["src/billing/b.py"]
        cur = d1["next_cursor"]
        assert cur is not None

        # Mutate branch deleting src/billing/b.py before page 2 -> tree_revision_changed
        st.branch_tree_sha = TREE_SHA_BRANCH_V2
        st.branch_files.remove("src/billing/b.py")
        t2_mut = await session.call_tool(
            "list_repo_tree",
            {
                "owner": "acme",
                "repo": "payments",
                "ref": "feature/review",
                "path_prefix": "src/billing",
                "max_depth": 1,
                "languages": ["python"],
                "limit": 1,
                "cursor": cur,
            },
        )
        assert t2_mut.isError is True
        assert t2_mut.structuredContent is not None
        assert t2_mut.structuredContent["error_code"] == "tree_revision_changed"
        assert t2_mut.structuredContent["current_revision"] == TREE_SHA_BRANCH_V2

        # Truncated tree ref
        trunc = await session.call_tool(
            "list_repo_tree",
            {"owner": "acme", "repo": "payments", "ref": "truncated-ref", "limit": 2},
        )
        assert trunc.isError is False
        assert trunc.structuredContent is not None
        assert trunc.structuredContent["upstream_truncated"] is True
        assert trunc.structuredContent["coverage_complete"] is False
