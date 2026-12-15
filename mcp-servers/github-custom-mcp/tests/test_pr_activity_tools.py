"""MCP protocol tests for get_pr_comments (two-stage hunk/body slicing, races, 31p cap) and get_pr_commits."""

from .mock_github import HEAD_SHA_42_V3_PUSH, MockGitHubState
from .test_pr_tools import open_mcp_session


async def test_pr_comments_two_stage_slicing_intra_call_shift_and_31_page_cap() -> None:
    st = MockGitHubState()
    async with open_mcp_session(st) as session:
        # 1. Paginate PR #42 comments under max_chars=1500 across 18,000-char body AND
        #    11,800-char quote-dense diff_hunk followed by FINAL_COMMENT_AFTER_LONG_HUNK_441
        cursor: str | None = None
        body_1003_parts: list[str] = []
        hunk_2007_parts: list[str] = []
        body_2007_parts: list[str] = []
        seen_ids: list[int] = []
        final_body_1008 = ""

        while True:
            res = await session.call_tool(
                "get_pr_comments",
                {
                    "owner": "acme",
                    "repo": "payments",
                    "pull_number": 42,
                    "kind": "all",
                    "max_chars": 1500,
                    "cursor": cursor,
                },
            )
            assert res.isError is False
            assert len(res.content[0].text) <= 1500
            d = res.structuredContent
            assert d is not None
            assert d["scan_limit_reached"] is False
            assert d["coverage_complete"] is True
            for c in d["comments"]:
                cid = c["id"]
                if not seen_ids or seen_ids[-1] != cid:
                    seen_ids.append(cid)
                if cid == 1003:
                    body_1003_parts.append(c["body"])
                elif cid == 2007:
                    if c["diff_hunk"]:
                        hunk_2007_parts.append(c["diff_hunk"])
                    if c["body"]:
                        body_2007_parts.append(c["body"])
                elif cid == 1008:
                    final_body_1008 += c["body"]
            if not d["has_more"]:
                break
            cursor = d["next_cursor"]

        assert seen_ids == [1001, 2002, 1003, 2004, 2005, 1006, 2007, 1008]
        assert "".join(body_1003_parts).endswith("COMMENT_TAIL_882")
        assert "".join(body_1003_parts).count("COMMENT_TAIL_882") == 1
        assert len("".join(hunk_2007_parts)) > 11800
        assert "".join(body_2007_parts) == "Check escaping"
        assert final_body_1008 == "FINAL_COMMENT_AFTER_LONG_HUNK_441"

        # 2. Intra-call multi-page deletion shift on 102-comment PR #102
        st.race_next_comments_page = True
        shifted = await session.call_tool(
            "get_pr_comments",
            {
                "owner": "acme",
                "repo": "payments",
                "pull_number": 102,
                "kind": "review",
                "path_prefixes": ["src/"],
            },
        )
        assert shifted.isError is True
        assert shifted.structuredContent is not None
        assert shifted.structuredContent["error_code"] == "comments_changed"
        assert shifted.structuredContent["action"] == "restart_from_page_1"

        # Retry without race finds the 1 matching src/ comment cleanly!
        clean_102 = await session.call_tool(
            "get_pr_comments",
            {
                "owner": "acme",
                "repo": "payments",
                "pull_number": 102,
                "kind": "review",
                "path_prefixes": ["src/"],
            },
        )
        assert clean_102.isError is False
        assert clean_102.structuredContent is not None
        assert len(clean_102.structuredContent["comments"]) == 1
        assert clean_102.structuredContent["comments"][0]["path"] == "src/billing/calc.py"

        # 3. Contradictory kind="issue" + path_prefixes -> invalid_argument
        bad_kind = await session.call_tool(
            "get_pr_comments",
            {
                "owner": "acme",
                "repo": "payments",
                "pull_number": 42,
                "kind": "issue",
                "path_prefixes": ["src/"],
            },
        )
        assert bad_kind.isError is True
        assert bad_kind.structuredContent is not None
        assert bad_kind.structuredContent["error_code"] == "invalid_argument"

        # 4. 31-page comment thread hits 30-page scan cap -> scan_limit_reached=True, coverage_complete=False
        capped = await session.call_tool(
            "get_pr_comments",
            {
                "owner": "acme",
                "repo": "payments",
                "pull_number": 3001,
                "path_prefixes": ["src/nonexistent"],
            },
        )
        assert capped.isError is False
        assert capped.structuredContent is not None
        assert capped.structuredContent["scan_limit_reached"] is True
        assert capped.structuredContent["coverage_complete"] is False


async def test_pr_commits_pagination_force_push_and_251_ceiling() -> None:
    st = MockGitHubState()
    async with open_mcp_session(st) as session:
        # 1. Clean 5-commit cursor pagination
        shas: list[str] = []
        cursor: str | None = None
        while True:
            res = await session.call_tool(
                "get_pr_commits",
                {"owner": "acme", "repo": "payments", "pull_number": 42, "per_page": 2, "cursor": cursor},
            )
            assert res.isError is False
            d = res.structuredContent
            assert d is not None
            assert d["total_pr_commits"] == 5
            assert d["upstream_truncated"] is False
            assert d["coverage_complete"] is True
            shas.extend(c["sha"] for c in d["commits"])
            if not d["has_more"]:
                break
            cursor = d["next_cursor"]
        assert len(shas) == 5

        # 2. Same-count 5-commit force-push between page 1 and page 2 -> pr_revision_changed
        p1 = await session.call_tool(
            "get_pr_commits",
            {"owner": "acme", "repo": "payments", "pull_number": 42, "per_page": 2},
        )
        assert p1.structuredContent is not None
        cur1 = p1.structuredContent["next_cursor"]
        st.head_sha_42 = HEAD_SHA_42_V3_PUSH
        p2_fp = await session.call_tool(
            "get_pr_commits",
            {"owner": "acme", "repo": "payments", "pull_number": 42, "per_page": 2, "cursor": cur1},
        )
        assert p2_fp.isError is True
        assert p2_fp.structuredContent is not None
        assert p2_fp.structuredContent["error_code"] == "pr_revision_changed"

        # 3. 251-commit PR reports upstream_truncated=True, coverage_complete=False
        big = await session.call_tool(
            "get_pr_commits",
            {"owner": "acme", "repo": "payments", "pull_number": 3001, "per_page": 100},
        )
        assert big.isError is False
        assert big.structuredContent is not None
        assert big.structuredContent["total_pr_commits"] == 251
        assert big.structuredContent["upstream_truncated"] is True
        assert big.structuredContent["coverage_complete"] is False
