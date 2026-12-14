"""Regression tests for mcpreview.md findings (LF splitting, comment content digest, literal 'null', budget enforcement)."""

import base64
import json

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from github_custom_mcp.config import ServerConfig
from github_custom_mcp.errors import MAX_ERROR_SERIALIZED_CHARS, build_error_result
from github_custom_mcp.server import create_app

from .mock_github import HEAD_SHA_42_V1, PAT_A, MockGitHubState
from .test_pr_tools import open_mcp_session


async def test_lf_line_splitting_preserves_u2028_and_form_feed_like_git() -> None:
    st = MockGitHubState()
    # Case 1: 30,000-char single-line JSON containing U+2028 (Line Separator)
    u2028_payload = json.dumps({"str": "A" * 15000 + "\u2028" + "B" * 14988}, ensure_ascii=False)
    assert len(u2028_payload) == 30000
    st.branch_calc_text = u2028_payload
    st.branch_calc_blob = "u1" * 20

    async with open_mcp_session(st) as session:
        cursor: str | None = None
        chunks: list[str] = []
        while True:
            res = await session.call_tool(
                "read_repo_file",
                {
                    "owner": "acme",
                    "repo": "payments",
                    "path": "src/billing/calc.py",
                    "ref": "feature/review",
                    "start_line": 1,
                    "end_line": 1,
                    "cursor": cursor,
                },
            )
            assert res.isError is False
            assert len(res.content[0].text) <= 12000
            d = res.structuredContent
            assert d is not None
            assert d["total_lines"] == 1
            chunks.append(d["content"])
            if not d["has_more"]:
                break
            cursor = d["next_cursor"]
        reconstructed = "".join(chunks)
        assert len(reconstructed) == 30000
        assert reconstructed == u2028_payload

    # Case 2: Form feed '\f' must NOT create extra lines (Git counts 3 lines)
    st2 = MockGitHubState()
    st2.branch_calc_text = "x = 1\n\f\ny = x + 2\n"
    st2.branch_calc_blob = "u2" * 20
    async with open_mcp_session(st2) as session2:
        res3 = await session2.call_tool(
            "read_repo_file",
            {
                "owner": "acme",
                "repo": "payments",
                "path": "src/billing/calc.py",
                "ref": "feature/review",
                "start_line": 3,
                "end_line": 3,
            },
        )
        assert res3.isError is False
        d3 = res3.structuredContent
        assert d3 is not None
        assert d3["total_lines"] == 3
        assert d3["content"] == "3 | y = x + 2"

    # Case 3: CRLF normalized cleanly without extra blank lines or stray '\r'
    st3 = MockGitHubState()
    st3.branch_calc_text = "a = 1\r\nb = 2\r\n"
    st3.branch_calc_blob = "u3" * 20
    async with open_mcp_session(st3) as session3:
        res_crlf = await session3.call_tool(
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
        assert res_crlf.isError is False
        dc = res_crlf.structuredContent
        assert dc is not None
        assert dc["total_lines"] == 2
        assert dc["content"] == "1 | a = 1\n2 | b = 2"


async def test_same_timestamp_comment_edit_rejected_across_pages_and_hunk() -> None:
    # Case 1: Issue comment body edited with identical id & updated_at between cursor pages
    st = MockGitHubState()
    c1003 = next(c for c in st.pr42_issue_comments if c["id"] == 1003)
    c1003["body"] = "A" * 18000
    st.pr42_issue_comments = [c1003]

    async with open_mcp_session(st) as session:
        p1 = await session.call_tool(
            "get_pr_comments",
            {"owner": "acme", "repo": "payments", "pull_number": 42, "kind": "issue"},
        )
        assert p1.isError is False
        d1 = p1.structuredContent
        assert d1 is not None and d1["has_more"] is True
        cur = d1["next_cursor"]
        assert cur is not None

        # Replace body with equal-length B's while keeping id and updated_at identical
        c1003["body"] = "B" * 18000
        p2 = await session.call_tool(
            "get_pr_comments",
            {"owner": "acme", "repo": "payments", "pull_number": 42, "kind": "issue", "cursor": cur},
        )
        assert p2.isError is True
        assert p2.structuredContent is not None
        assert p2.structuredContent["error_code"] == "comments_changed"
        assert p2.structuredContent["action"] == "restart_from_page_1"

    # Case 2: Review comment diff_hunk edited with identical id & updated_at between cursor pages
    st2 = MockGitHubState()
    r2007 = next(c for c in st2.pr42_review_comments if c["id"] == 2007)
    st2.pr42_review_comments = [r2007]
    async with open_mcp_session(st2) as session2:
        rp1 = await session2.call_tool(
            "get_pr_comments",
            {
                "owner": "acme",
                "repo": "payments",
                "pull_number": 42,
                "kind": "review",
                "max_chars": 1500,
            },
        )
        assert rp1.isError is False
        rd1 = rp1.structuredContent
        assert rd1 is not None and rd1["has_more"] is True
        r2007["diff_hunk"] = r2007["diff_hunk"].replace("a", "z")
        rp2 = await session2.call_tool(
            "get_pr_comments",
            {
                "owner": "acme",
                "repo": "payments",
                "pull_number": 42,
                "kind": "review",
                "max_chars": 1500,
                "cursor": rd1["next_cursor"],
            },
        )
        assert rp2.isError is True
        assert rp2.structuredContent is not None
        assert rp2.structuredContent["error_code"] == "comments_changed"

    # Case 3: Intra-call multi-page scan where comment #1 body changes with identical id & updated_at
    page_hits = {"n": 0}
    comments_102 = [
        {
            "id": 5000 + i,
            "user": {"login": "bot"},
            "created_at": "2026-12-10T00:00:00Z",
            "updated_at": "2026-12-10T00:00:00Z",
            "path": "src/a.py" if i == 101 else f"docs/f_{i}.md",
            "line": 1,
            "original_line": 1,
            "side": "RIGHT",
            "in_reply_to_id": None,
            "diff_hunk": "@@ -1 +1 @@\n+x",
            "body": f"v1_{i}",
            "html_url": f"https://github.com/acme/payments/pull/102#r{i}",
        }
        for i in range(1, 103)
    ]

    async def get_pr102(_: Request) -> JSONResponse:
        return JSONResponse(
            {
                "number": 102,
                "title": "PR 102",
                "body": "",
                "state": "open",
                "draft": False,
                "merged": False,
                "user": {"login": "alice"},
                "labels": [],
                "commits": 1,
                "changed_files": 1,
                "additions": 1,
                "deletions": 0,
                "base": {"ref": "main", "sha": "b" * 40},
                "head": {"ref": "feat", "sha": HEAD_SHA_42_V1},
            }
        )

    async def get_pr102_comments(request: Request) -> JSONResponse:
        page = int(request.query_params.get("page", "1"))
        page_hits["n"] += 1
        # After first 2-page scan completes, edit comment #1 body with identical id & updated_at
        if page_hits["n"] == 3:
            comments_102[0]["body"] = "v2_edited_same_second"
        start = (page - 1) * 100
        chunk = comments_102[start : start + 100]
        headers: dict[str, str] = {}
        if start + 100 < len(comments_102):
            headers["Link"] = (
                f'<http://127.0.0.1:18080/repos/acme/payments/pulls/102/comments?per_page=100&page={page + 1}>; rel="next"'
            )
        return JSONResponse(chunk, headers=headers)

    intra_mock = Starlette(
        routes=[
            Route("/repos/{owner}/{repo}/pulls/{number:int}", get_pr102, methods=["GET"]),
            Route(
                "/repos/{owner}/{repo}/pulls/{number:int}/comments",
                get_pr102_comments,
                methods=["GET"],
            ),
        ]
    )
    intra_app = create_app(
        ServerConfig(github_api_base="http://127.0.0.1:18080"),
        http_transport=httpx.ASGITransport(app=intra_mock),
    )
    async with (
        intra_app.lifespan(),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=intra_app),
            base_url="http://127.0.0.1:8765",
            headers={"Authorization": f"Bearer {PAT_A}"},
        ) as intra_cli,
        streamable_http_client("http://127.0.0.1:8765/mcp", http_client=intra_cli) as (ir, iw, _),
        ClientSession(ir, iw) as intra_sess,
    ):
        await intra_sess.initialize()
        r_intra = await intra_sess.call_tool(
            "get_pr_comments",
            {"owner": "acme", "repo": "payments", "pull_number": 102, "kind": "review"},
        )
        assert r_intra.isError is True
        assert r_intra.structuredContent is not None
        assert r_intra.structuredContent["error_code"] == "comments_changed"


async def test_literal_null_string_preserved_without_sdk_pre_parsing() -> None:
    st = MockGitHubState()
    st.branch_files = ["null/only.py", "src/excluded.py"]

    async with open_mcp_session(st) as session:
        # 1. cursor="null" must fail locally with invalid_argument and 0 upstream requests
        r_cur = await session.call_tool(
            "get_pr_overview",
            {"owner": "acme", "repo": "payments", "pull_number": 42, "cursor": "null"},
        )
        assert r_cur.isError is True
        assert r_cur.structuredContent is not None
        assert r_cur.structuredContent["error_code"] == "invalid_argument"
        assert st.request_count == 0

        # 2. cursor="[]" or "{}" must also fail with invalid_argument and 0 upstream requests
        r_arr = await session.call_tool(
            "get_pr_overview",
            {"owner": "acme", "repo": "payments", "pull_number": 42, "cursor": "[]"},
        )
        assert r_arr.isError is True
        assert r_arr.structuredContent is not None
        assert r_arr.structuredContent["error_code"] == "invalid_argument"
        assert st.request_count == 0

        # 3. expected_pr_revision="null" must fail with pr_revision_changed (not ignored as None!)
        r_rev = await session.call_tool(
            "get_pr_overview",
            {
                "owner": "acme",
                "repo": "payments",
                "pull_number": 42,
                "expected_pr_revision": "null",
            },
        )
        assert r_rev.isError is True
        assert r_rev.structuredContent is not None
        assert r_rev.structuredContent["error_code"] == "pr_revision_changed"

        # 4. list_repo_tree(path_prefix="null") must match path_prefix="null/" and exclude src/excluded.py
        r_t1 = await session.call_tool(
            "list_repo_tree",
            {
                "owner": "acme",
                "repo": "payments",
                "ref": "feature/review",
                "path_prefix": "null",
                "languages": ["python"],
            },
        )
        r_t2 = await session.call_tool(
            "list_repo_tree",
            {
                "owner": "acme",
                "repo": "payments",
                "ref": "feature/review",
                "path_prefix": "null/",
                "languages": ["python"],
            },
        )
        assert r_t1.isError is False and r_t2.isError is False
        assert r_t1.structuredContent is not None and r_t2.structuredContent is not None
        paths_1 = [e["path"] for e in r_t1.structuredContent["entries"]]
        paths_2 = [e["path"] for e in r_t2.structuredContent["entries"]]
        assert paths_1 == ["null/only.py"]
        assert paths_1 == paths_2


async def test_serialized_budget_enforced_on_errors_empty_files_and_empty_lines() -> None:
    long_path = ("subdir/" * 115) + "file"

    async def get_pull(request: Request) -> JSONResponse:
        repo = str(request.path_params["repo"])
        if repo == "giant403":
            return JSONResponse({"message": "Forbidden " + ("Z" * 20000)}, status_code=403)
        return JSONResponse(
            {
                "number": 42,
                "title": "T",
                "body": "",
                "state": "open",
                "draft": False,
                "merged": False,
                "user": {"login": "alice"},
                "labels": [],
                "created_at": "2026-12-10T00:00:00Z",
                "updated_at": "2026-12-10T00:00:00Z",
                "commits": 1,
                "changed_files": 0,
                "additions": 0,
                "deletions": 0,
                "html_url": "https://github.com/acme/payments/pull/42",
                "base": {"ref": "main", "sha": "b" * 40},
                "head": {"ref": "feat", "sha": HEAD_SHA_42_V1},
            }
        )

    file_content: dict[str, bytes] = {"empty": b"", "blank_first": b"\nline2\n"}
    mode: dict[str, str] = {"current": "empty"}

    async def get_contents(request: Request) -> JSONResponse:
        raw = file_content[mode["current"]]
        return JSONResponse(
            {
                "type": "file",
                "encoding": "base64" if raw else "none",
                "size": len(raw),
                "name": "file",
                "path": str(request.path_params["file_path"]),
                "sha": "e" * 40 if mode["current"] == "empty" else "f" * 40,
                "content": base64.b64encode(raw).decode("ascii") if raw else "",
            }
        )

    custom_mock = Starlette(
        routes=[
            Route("/repos/{owner}/{repo}/pulls/{number:int}", get_pull, methods=["GET"]),
            Route("/repos/{owner}/{repo}/contents/{file_path:path}", get_contents, methods=["GET"]),
        ]
    )
    app = create_app(
        ServerConfig(github_api_base="http://127.0.0.1:18080"),
        http_transport=httpx.ASGITransport(app=custom_mock),
    )

    async with (
        app.lifespan(),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8765",
            headers={"Authorization": f"Bearer {PAT_A}"},
        ) as http_cli,
        streamable_http_client("http://127.0.0.1:8765/mcp", http_client=http_cli) as (r, w, _),
        ClientSession(r, w) as session,
    ):
        await session.initialize()

        # 1. 17,000-char expected_pr_revision -> bounded error < 16,000 chars with intact current_revision
        r_long_rev = await session.call_tool(
            "get_pr_overview",
            {
                "owner": "acme",
                "repo": "payments",
                "pull_number": 42,
                "expected_pr_revision": "X" * 17000,
            },
        )
        assert r_long_rev.isError is True
        assert r_long_rev.structuredContent is not None
        assert r_long_rev.structuredContent["error_code"] == "pr_revision_changed"
        assert r_long_rev.structuredContent["current_revision"] == f"{'b' * 40}:{HEAD_SHA_42_V1}"
        assert len(r_long_rev.content[0].text) < 16000
        assert r_long_rev.content[0].text == json.dumps(
            r_long_rev.structuredContent, ensure_ascii=False
        )

        # 2. Giant upstream 403 message -> bounded error < 16,000 chars
        r_403 = await session.call_tool(
            "get_pr_overview",
            {"owner": "acme", "repo": "giant403", "pull_number": 42},
        )
        assert r_403.isError is True
        assert r_403.structuredContent is not None
        assert r_403.structuredContent["error_code"] == "forbidden"
        assert "forbidden" in r_403.content[0].text.lower()
        assert len(r_403.content[0].text) < 16000
        assert r_403.content[0].text == json.dumps(r_403.structuredContent, ensure_ascii=False)

        # 3. Long path + max_chars=1000 on empty 0-byte file -> concise invalid_argument <= 1000 chars
        mode["current"] = "empty"
        r_empty_over = await session.call_tool(
            "read_repo_file",
            {
                "owner": "acme",
                "repo": "payments",
                "path": long_path,
                "ref": HEAD_SHA_42_V1,
                "max_chars": 1000,
            },
        )
        assert r_empty_over.isError is True
        assert r_empty_over.structuredContent is not None
        assert r_empty_over.structuredContent["error_code"] == "invalid_argument"
        assert r_empty_over.structuredContent["action"] == "fix_arguments"
        assert len(r_empty_over.content[0].text) <= 1000

        # 4. Long path + max_chars=1000 on "\nline2\n" (empty line 1) -> concise invalid_argument <= 1000 chars
        mode["current"] = "blank_first"
        r_blank_over = await session.call_tool(
            "read_repo_file",
            {
                "owner": "acme",
                "repo": "payments",
                "path": long_path + "_2",
                "ref": HEAD_SHA_42_V1,
                "max_chars": 1000,
            },
        )
        assert r_blank_over.isError is True
        assert r_blank_over.structuredContent is not None
        assert r_blank_over.structuredContent["error_code"] == "invalid_argument"
        assert r_blank_over.structuredContent["action"] == "fix_arguments"
        assert len(r_blank_over.content[0].text) <= 1000


def test_build_error_result_centrally_bounds_giant_messages() -> None:
    res = build_error_result(
        "forbidden",
        "Forbidden: resource not accessible: " + ('"Z' * 10000),
        retryable=False,
        action="check_permissions_or_target",
        current_revision="a" * 40 + ":" + "b" * 40,
    )
    assert res.isError is True
    assert res.structuredContent is not None
    assert len(res.content[0].text) <= MAX_ERROR_SERIALIZED_CHARS
    assert res.content[0].text == json.dumps(res.structuredContent, ensure_ascii=False)
    assert res.structuredContent["error_code"] == "forbidden"
    assert res.structuredContent["current_revision"] == ("a" * 40 + ":" + "b" * 40)
    assert res.structuredContent["message"].startswith("Forbidden: resource not accessible:")
    assert res.structuredContent["message"].endswith("...")
