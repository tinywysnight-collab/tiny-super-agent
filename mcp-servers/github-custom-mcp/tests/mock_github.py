"""Deterministic controllable mock GitHub REST API server for tests and manual QA (GRM-01..10)."""

import argparse
import base64
from dataclasses import dataclass, field
from typing import Any

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

PAT_A = "ghp_valid_alpha_token"
PAT_A2 = "ghp_valid_alpha_second_token"
PAT_B = "ghp_valid_beta_token"
PAT_BAD = "ghp_revoked_token"

BASE_SHA_42 = "b" * 40
HEAD_SHA_42_V1 = "1" * 40
HEAD_SHA_42_V2_SAME = "2" * 40
HEAD_SHA_42_V3_PUSH = "3" * 40
TREE_SHA_V1 = "a" * 40
TREE_SHA_BRANCH_V1 = "c" * 40
TREE_SHA_BRANCH_V2 = "d" * 40
BLOB_CALC_V1 = "e1" * 20
BLOB_CALC_V2 = "e2" * 20
BLOB_LARGE = "f1" * 20
BLOB_SINGLE_LINE = "f2" * 20


def _make_260_line_file(tag: str = "v1") -> str:
    return "\n".join(f"def calc_step_{i}_{tag}(x: int) -> int: return x + {i}" for i in range(1, 261))


def _make_1_5_mib_file() -> str:
    # ~1.52 MiB UTF-8 text (~25,000 lines of ~64 bytes)
    line = "def large_ledger_entry_{idx:05d}(amount: int) -> int: return amount + 1"
    return "\n".join(line.format(idx=i) for i in range(1, 24501))


def _make_30k_single_line() -> str:
    prefix = "const bundle = [" + ",".join(str(i % 10) for i in range(14980)) + "];//"
    pad_len = 30000 - len(prefix) - len("SINGLE_LINE_TAIL_773")
    return prefix + ("x" * max(0, pad_len)) + "SINGLE_LINE_TAIL_773"


_LARGE_TEXT_CACHE = _make_1_5_mib_file()
_LARGE_B64_CACHE = base64.b64encode(_LARGE_TEXT_CACHE.encode("utf-8")).decode("ascii")
_SINGLE_LINE_30K = _make_30k_single_line()
_QUOTE_HEAVY_HUNK_BODY = 'a"' * 5900  # 11,800 chars; JSON-escapes past 17,700 chars


@dataclass
class MockGitHubState:
    request_count: int = 0
    requests_log: list[dict[str, Any]] = field(default_factory=list)
    head_sha_42: str = HEAD_SHA_42_V1
    pr42_files: list[dict[str, Any]] = field(default_factory=list)
    pr42_commits: list[dict[str, Any]] = field(default_factory=list)
    pr42_issue_comments: list[dict[str, Any]] = field(default_factory=list)
    pr42_review_comments: list[dict[str, Any]] = field(default_factory=list)
    pr102_review_comments: list[dict[str, Any]] = field(default_factory=list)
    branch_tree_sha: str = TREE_SHA_BRANCH_V1
    branch_files: list[str] = field(default_factory=list)
    branch_calc_blob: str = BLOB_CALC_V1
    branch_calc_text: str = ""
    race_next_files_fetch: bool = False
    race_next_comments_page: bool = False

    def __post_init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.request_count = 0
        self.requests_log.clear()
        self.head_sha_42 = HEAD_SHA_42_V1
        self.race_next_files_fetch = False
        self.race_next_comments_page = False
        self.branch_tree_sha = TREE_SHA_BRANCH_V1
        self.branch_files = [
            "src/billing/b.py",
            "src/billing/c.py",
            "src/billing/calc.py",
            "src/billing/deep/nested/util.py",
        ]
        self.branch_calc_blob = BLOB_CALC_V1
        self.branch_calc_text = _make_260_line_file("v1")

        long_added = "+" + ("x" * 2480) + "TAIL_SENTINEL_END_991"
        calc_patch = (
            "@@ -10,3 +10,5 @@ def compute_total():\n"
            "     subtotal = 100\n"
            "-    tax = 5\n"
            "+    tax = 8\n"
            f"{long_added}\n"
            "     return subtotal + tax"
        )
        quote_lines = "\n".join(
            f'+    row_{i} = "{("q\\\"" * 45)}{i}"' for i in range(75)
        )
        quotes_patch = (
            "@@ -1,1 +1,77 @@\n"
            " # quote heavy fixture\n"
            f"{quote_lines}\n"
            '+    tail = "QUOTE_DIFF_TAIL_552"'
        )

        self.pr42_files = [
            {
                "filename": "src/billing/calc.py",
                "status": "modified",
                "additions": 2,
                "deletions": 1,
                "changes": 3,
                "patch": calc_patch,
            },
            {
                "filename": "src/billing/quotes_heavy.py",
                "status": "added",
                "additions": 76,
                "deletions": 0,
                "changes": 76,
                "patch": quotes_patch,
            },
            {
                "filename": "src/generated/proto_pb2.py",
                "status": "modified",
                "additions": 5000,
                "deletions": 4000,
                "changes": 9000,
            },
            {
                "filename": "tests/test_calc.py",
                "status": "modified",
                "additions": 1,
                "deletions": 0,
                "changes": 1,
                "patch": "@@ -1,1 +1,2 @@\n def test_ok():\n+    assert True",
            },
            {
                "filename": "static/app.js",
                "status": "modified",
                "additions": 1,
                "deletions": 1,
                "changes": 2,
                "patch": "@@ -1,1 +1,1 @@\n-const v = 1;\n+const v = 2;",
            },
            {
                "filename": "assets/logo.png",
                "status": "added",
                "additions": 0,
                "deletions": 0,
                "changes": 0,
            },
        ]

        self.pr42_commits = [
            {
                "sha": f"{i:01x}" * 40,
                "commit": {
                    "author": {
                        "name": f"Dev {i}",
                        "email": f"dev{i}@example.com",
                        "date": f"2026-12-10T0{i}:00:00Z",
                    },
                    "committer": {"date": f"2026-12-10T0{i}:05:00Z"},
                    "message": f"feat(billing): step {i} implementation\n\nDetailed commit body {i}.",
                },
                "author": {"login": f"dev{i}"},
                "parents": [{"sha": f"{i - 1:01x}" * 40}],
                "html_url": f"https://github.com/acme/payments/commit/{f'{i:01x}' * 40}",
            }
            for i in range(1, 6)
        ]

        oversized_comment_body = ("Review detail line. " * 900) + "COMMENT_TAIL_882"
        self.pr42_issue_comments = [
            {
                "id": 1001,
                "user": {"login": "alice"},
                "created_at": "2026-12-11T01:00:00Z",
                "updated_at": "2026-12-11T01:00:00Z",
                "body": "Please double-check tax rounding.",
                "html_url": "https://github.com/acme/payments/pull/42#issuecomment-1001",
            },
            {
                "id": 1003,
                "user": {"login": "bob"},
                "created_at": "2026-12-11T03:00:00Z",
                "updated_at": "2026-12-11T03:00:00Z",
                "body": oversized_comment_body,
                "html_url": "https://github.com/acme/payments/pull/42#issuecomment-1003",
            },
            {
                "id": 1006,
                "user": {"login": "carol"},
                "created_at": "2026-12-11T06:00:00Z",
                "updated_at": "2026-12-11T06:00:00Z",
                "body": "Updated bench numbers look good.",
                "html_url": "https://github.com/acme/payments/pull/42#issuecomment-1006",
            },
            {
                "id": 1008,
                "user": {"login": "dave"},
                "created_at": "2026-12-11T08:00:00Z",
                "updated_at": "2026-12-11T08:00:00Z",
                "body": "FINAL_COMMENT_AFTER_LONG_HUNK_441",
                "html_url": "https://github.com/acme/payments/pull/42#issuecomment-1008",
            },
        ]

        self.pr42_review_comments = [
            {
                "id": 2002,
                "user": {"login": "reviewer1"},
                "created_at": "2026-12-11T02:00:00Z",
                "updated_at": "2026-12-11T02:00:00Z",
                "path": "src/billing/calc.py",
                "line": 12,
                "original_line": 11,
                "side": "RIGHT",
                "in_reply_to_id": None,
                "diff_hunk": "@@ -10,3 +10,5 @@\n-    tax = 5\n+    tax = 8",
                "body": "Confirm 8% rate applies to all regions.",
                "html_url": "https://github.com/acme/payments/pull/42#discussion_r2002",
            },
            {
                "id": 2004,
                "user": {"login": "author1"},
                "created_at": "2026-12-11T04:00:00Z",
                "updated_at": "2026-12-11T04:00:00Z",
                "path": "src/billing/calc.py",
                "line": 12,
                "original_line": 11,
                "side": "RIGHT",
                "in_reply_to_id": 2002,
                "diff_hunk": "@@ -10,3 +10,5 @@\n-    tax = 5\n+    tax = 8",
                "body": "Confirmed with finance spec.",
                "html_url": "https://github.com/acme/payments/pull/42#discussion_r2004",
            },
            {
                "id": 2005,
                "user": {"login": "reviewer2"},
                "created_at": "2026-12-11T05:00:00Z",
                "updated_at": "2026-12-11T05:00:00Z",
                "path": "static/app.js",
                "line": 1,
                "original_line": 1,
                "side": "RIGHT",
                "in_reply_to_id": None,
                "diff_hunk": "@@ -1,1 +1,1 @@\n-const v = 1;\n+const v = 2;",
                "body": "Bump version constant.",
                "html_url": "https://github.com/acme/payments/pull/42#discussion_r2005",
            },
            {
                "id": 2007,
                "user": {"login": "reviewer1"},
                "created_at": "2026-12-11T07:00:00Z",
                "updated_at": "2026-12-11T07:00:00Z",
                "path": "src/billing/quotes_heavy.py",
                "line": 2,
                "original_line": None,
                "side": "RIGHT",
                "in_reply_to_id": None,
                "diff_hunk": f"@@ -1 +1 @@\n+{_QUOTE_HEAVY_HUNK_BODY}",
                "body": "Check escaping",
                "html_url": "https://github.com/acme/payments/pull/42#discussion_r2007",
            },
        ]

        # 102 inline review comments on PR #102; only #101 (1-based) is under src/
        self.pr102_review_comments = [
            {
                "id": 5000 + idx,
                "user": {"login": "rev"},
                "created_at": f"2026-12-12T00:{idx // 60:02d}:{idx % 60:02d}Z",
                "updated_at": f"2026-12-12T00:{idx // 60:02d}:{idx % 60:02d}Z",
                "path": "src/billing/calc.py" if idx == 101 else f"docs/note_{idx:03d}.md",
                "line": 1,
                "original_line": 1,
                "side": "RIGHT",
                "in_reply_to_id": None,
                "diff_hunk": "@@ -1 +1 @@\n+line",
                "body": f"Comment #{idx}",
                "html_url": f"https://github.com/acme/payments/pull/102#discussion_r{5000 + idx}",
            }
            for idx in range(1, 103)
        ]


def create_mock_github_app(state: MockGitHubState | None = None) -> tuple[Starlette, MockGitHubState]:
    st = state if state is not None else MockGitHubState()

    def _auth(request: Request, owner: str, repo: str) -> Response | None:
        st.request_count += 1
        auth_header = request.headers.get("authorization", "")
        token = auth_header.removeprefix("Bearer ").strip() if auth_header.startswith("Bearer ") else ""
        st.requests_log.append(
            {
                "method": request.method,
                "path": request.url.path,
                "query": str(request.url.query),
                "accept": request.headers.get("accept", ""),
                "token_label": (
                    "PAT_A"
                    if token == PAT_A
                    else "PAT_A2"
                    if token == PAT_A2
                    else "PAT_B"
                    if token == PAT_B
                    else "PAT_BAD"
                    if token == PAT_BAD
                    else "OTHER"
                ),
            }
        )
        if not token or token == PAT_BAD:
            return JSONResponse({"message": "Bad credentials"}, status_code=401)
        if repo == "throttled":
            return JSONResponse(
                {"message": "API rate limit exceeded"},
                status_code=403,
                headers={
                    "X-RateLimit-Remaining": "0",
                    "Retry-After": "20",
                    "X-RateLimit-Reset": "1893456000",
                },
            )
        if repo == "old-payments":
            base = str(request.base_url).rstrip("/")
            new_path = request.url.path.replace("/repos/acme/old-payments/", "/repos/acme/payments/", 1)
            q = f"?{request.url.query}" if request.url.query else ""
            return Response(status_code=301, headers={"Location": f"{base}{new_path}{q}"})
        if repo == "evil-redirect":
            return Response(status_code=302, headers={"Location": "http://127.0.0.1:19999/leak"})
        if token == PAT_B and owner == "acme" and repo == "payments":
            return JSONResponse(
                {"message": "Resource not accessible by personal access token"},
                status_code=403,
            )
        if owner != "acme" or repo != "payments":
            return JSONResponse({"message": "Not Found"}, status_code=404)
        return None

    def _paginate(request: Request, items: list[dict[str, Any]], *, cap_items: int | None = None) -> JSONResponse:
        effective = items[:cap_items] if cap_items is not None else items
        page = max(1, int(request.query_params.get("page", "1")))
        per_page = max(1, min(100, int(request.query_params.get("per_page", "30"))))
        start = (page - 1) * per_page
        end = start + per_page
        chunk = effective[start:end]
        headers: dict[str, str] = {}
        if end < len(effective):
            base = str(request.base_url).rstrip("/")
            headers["Link"] = f'<{base}{request.url.path}?page={page + 1}&per_page={per_page}>; rel="next"'
        return JSONResponse(chunk, headers=headers)

    async def fixture_stats(_: Request) -> JSONResponse:
        return JSONResponse(
            {
                "request_count": st.request_count,
                "requests": st.requests_log,
                "head_sha_42": st.head_sha_42,
                "branch_tree_sha": st.branch_tree_sha,
            }
        )

    async def fixture_reset(_: Request) -> JSONResponse:
        st.reset()
        return JSONResponse({"ok": True})

    async def fixture_mutate_pr(request: Request) -> JSONResponse:
        body = await request.json() if await request.body() else {}
        mode = body.get("mode", "add_file")
        if mode == "force_push_commits":
            st.head_sha_42 = HEAD_SHA_42_V3_PUSH
            st.pr42_commits = [
                {
                    "sha": f"{(i + 8):01x}" * 40,
                    "commit": {
                        "author": {
                            "name": f"Rebased {i}",
                            "email": f"rebased{i}@example.com",
                            "date": f"2026-12-13T0{i}:00:00Z",
                        },
                        "committer": {"date": f"2026-12-13T0{i}:05:00Z"},
                        "message": f"refactor(billing): rebased commit {i}",
                    },
                    "author": {"login": f"rebased{i}"},
                    "parents": [{"sha": f"{(i + 7):01x}" * 40}],
                    "html_url": f"https://github.com/acme/payments/commit/{f'{(i + 8):01x}' * 40}",
                }
                for i in range(1, 6)
            ]
        else:
            st.head_sha_42 = HEAD_SHA_42_V3_PUSH
            st.pr42_files.insert(
                0,
                {
                    "filename": "src/a_new.py",
                    "status": "added",
                    "additions": 1,
                    "deletions": 0,
                    "changes": 1,
                    "patch": "@@ -0,0 +1,1 @@\n+NEW_HEAD = True",
                },
            )
        return JSONResponse({"ok": True, "head_sha_42": st.head_sha_42})

    async def fixture_race_next_files(_: Request) -> JSONResponse:
        st.race_next_files_fetch = True
        return JSONResponse({"ok": True})

    async def fixture_race_next_comments(_: Request) -> JSONResponse:
        st.race_next_comments_page = True
        return JSONResponse({"ok": True})

    async def fixture_mutate_branch(_: Request) -> JSONResponse:
        st.branch_tree_sha = TREE_SHA_BRANCH_V2
        if "src/billing/b.py" in st.branch_files:
            st.branch_files.remove("src/billing/b.py")
        st.branch_calc_blob = BLOB_CALC_V2
        st.branch_calc_text = _make_260_line_file("v2_updated")
        return JSONResponse({"ok": True, "branch_tree_sha": st.branch_tree_sha, "blob_sha": st.branch_calc_blob})

    async def fixture_mutate_comments(_: Request) -> JSONResponse:
        st.pr42_issue_comments.append(
            {
                "id": 1999,
                "user": {"login": "late"},
                "created_at": "2026-12-12T09:00:00Z",
                "updated_at": "2026-12-12T09:00:00Z",
                "body": "New comment inserted during pagination",
                "html_url": "https://github.com/acme/payments/pull/42#issuecomment-1999",
            }
        )
        return JSONResponse({"ok": True})

    async def get_pull(request: Request) -> Response:
        owner = str(request.path_params["owner"])
        repo = str(request.path_params["repo"])
        number = int(request.path_params["number"])
        err = _auth(request, owner, repo)
        if err is not None:
            return err
        if number == 42:
            return JSONResponse(
                {
                    "number": 42,
                    "title": "Harden billing tax rounding",
                    "body": "Fixes rounding edge cases across multi-currency invoices.",
                    "state": "open",
                    "draft": False,
                    "merged": False,
                    "user": {"login": "alice"},
                    "labels": [{"name": "billing"}, {"name": "review"}],
                    "created_at": "2026-12-10T00:00:00Z",
                    "updated_at": "2026-12-11T08:00:00Z",
                    "commits": len(st.pr42_commits),
                    "changed_files": len(st.pr42_files),
                    "additions": 5080,
                    "deletions": 4002,
                    "html_url": "https://github.com/acme/payments/pull/42",
                    "base": {"ref": "main", "sha": BASE_SHA_42},
                    "head": {"ref": "feature/review", "sha": st.head_sha_42},
                }
            )
        if number == 102:
            return JSONResponse(
                {
                    "number": 102,
                    "title": "102-comment PR",
                    "body": "",
                    "state": "open",
                    "draft": False,
                    "merged": False,
                    "user": {"login": "alice"},
                    "labels": [],
                    "created_at": "2026-12-12T00:00:00Z",
                    "updated_at": "2026-12-12T01:00:00Z",
                    "commits": 1,
                    "changed_files": 1,
                    "additions": 1,
                    "deletions": 0,
                    "html_url": "https://github.com/acme/payments/pull/102",
                    "base": {"ref": "main", "sha": BASE_SHA_42},
                    "head": {"ref": "feature/c102", "sha": HEAD_SHA_42_V1},
                }
            )
        if number == 3001:
            return JSONResponse(
                {
                    "number": 3001,
                    "title": "Massive monorepo sweep",
                    "body": "Touches 3,001 files and 251 commits.",
                    "state": "open",
                    "draft": False,
                    "merged": False,
                    "user": {"login": "bot"},
                    "labels": [],
                    "created_at": "2026-12-10T00:00:00Z",
                    "updated_at": "2026-12-10T01:00:00Z",
                    "commits": 251,
                    "changed_files": 3001,
                    "additions": 3001,
                    "deletions": 0,
                    "html_url": "https://github.com/acme/payments/pull/3001",
                    "base": {"ref": "main", "sha": BASE_SHA_42},
                    "head": {"ref": "sweep/all", "sha": HEAD_SHA_42_V1},
                }
            )
        return JSONResponse({"message": "Not Found"}, status_code=404)

    async def get_pull_files(request: Request) -> Response:
        owner = str(request.path_params["owner"])
        repo = str(request.path_params["repo"])
        number = int(request.path_params["number"])
        err = _auth(request, owner, repo)
        if err is not None:
            return err
        if number == 42:
            if st.race_next_files_fetch:
                st.race_next_files_fetch = False
                st.head_sha_42 = HEAD_SHA_42_V2_SAME
            return _paginate(request, st.pr42_files)
        if number == 3001:
            files_3000 = [
                {
                    "filename": f"docs/file_{i:04d}.md",
                    "status": "added",
                    "additions": 1,
                    "deletions": 0,
                    "changes": 1,
                    "patch": "@@ -0,0 +1,1 @@\n+# doc",
                }
                for i in range(1, 3001)
            ]
            return _paginate(request, files_3000, cap_items=3000)
        return JSONResponse({"message": "Not Found"}, status_code=404)

    async def get_pull_commits(request: Request) -> Response:
        owner = str(request.path_params["owner"])
        repo = str(request.path_params["repo"])
        number = int(request.path_params["number"])
        err = _auth(request, owner, repo)
        if err is not None:
            return err
        if number == 42:
            return _paginate(request, st.pr42_commits)
        if number == 3001:
            commits_250 = [
                {
                    "sha": f"{i:040x}",
                    "commit": {
                        "author": {"name": "Bot", "email": "b@e.com", "date": "2026-12-10T00:00:00Z"},
                        "committer": {"date": "2026-12-10T00:00:00Z"},
                        "message": f"chore: batch commit {i}",
                    },
                    "author": {"login": "bot"},
                    "parents": [],
                    "html_url": f"https://github.com/acme/payments/commit/{i:040x}",
                }
                for i in range(1, 251)
            ]
            return _paginate(request, commits_250, cap_items=250)
        return JSONResponse({"message": "Not Found"}, status_code=404)

    async def get_issue_comments(request: Request) -> Response:
        owner = str(request.path_params["owner"])
        repo = str(request.path_params["repo"])
        number = int(request.path_params["number"])
        err = _auth(request, owner, repo)
        if err is not None:
            return err
        if number == 42:
            return _paginate(request, st.pr42_issue_comments)
        if number in (102, 3001):
            return _paginate(request, [])
        return JSONResponse({"message": "Not Found"}, status_code=404)

    async def get_pull_comments(request: Request) -> Response:
        owner = str(request.path_params["owner"])
        repo = str(request.path_params["repo"])
        number = int(request.path_params["number"])
        err = _auth(request, owner, repo)
        if err is not None:
            return err
        if number == 42:
            return _paginate(request, st.pr42_review_comments)
        if number == 102:
            page = max(1, int(request.query_params.get("page", "1")))
            resp = _paginate(request, st.pr102_review_comments)
            if page == 1 and st.race_next_comments_page:
                st.race_next_comments_page = False
                if st.pr102_review_comments:
                    st.pr102_review_comments.pop(0)
            return resp
        if number == 3001:
            comments_3050 = [
                {
                    "id": 90000 + i,
                    "user": {"login": "bot"},
                    "created_at": "2026-12-10T00:00:00Z",
                    "updated_at": "2026-12-10T00:00:00Z",
                    "path": f"docs/file_{i:04d}.md",
                    "line": 1,
                    "original_line": 1,
                    "side": "RIGHT",
                    "in_reply_to_id": None,
                    "diff_hunk": "@@ -1 +1 @@\n+# doc",
                    "body": f"Auto note {i}",
                    "html_url": f"https://github.com/acme/payments/pull/3001#discussion_r{90000 + i}",
                }
                for i in range(1, 3051)
            ]
            return _paginate(request, comments_3050)
        return JSONResponse({"message": "Not Found"}, status_code=404)

    async def get_contents(request: Request) -> Response:
        owner = str(request.path_params["owner"])
        repo = str(request.path_params["repo"])
        file_path = str(request.path_params["file_path"]).strip("/")
        ref = request.query_params.get("ref", "main")
        err = _auth(request, owner, repo)
        if err is not None:
            return err
        if ref not in (HEAD_SHA_42_V1, BASE_SHA_42, "main", "feature/review"):
            return JSONResponse({"message": f"No commit found for the ref {ref}"}, status_code=404)

        if file_path in ("src", "src/billing"):
            return JSONResponse(
                {"type": "dir", "name": file_path.split("/")[-1], "path": file_path, "entries": []}
            )
        if file_path == "src/billing/calc.py":
            text = st.branch_calc_text if ref == "feature/review" else _make_260_line_file("v1")
            b_sha = st.branch_calc_blob if ref == "feature/review" else BLOB_CALC_V1
            raw = text.encode("utf-8")
            return JSONResponse(
                {
                    "type": "file",
                    "encoding": "base64",
                    "size": len(raw),
                    "name": "calc.py",
                    "path": file_path,
                    "sha": b_sha,
                    "content": base64.b64encode(raw).decode("ascii") + "\n",
                }
            )
        if file_path == "src/billing/large_report.py":
            # >1 MiB: GitHub omits inline content when Accept is application/vnd.github.object+json
            if "object" not in request.headers.get("accept", ""):
                return JSONResponse(
                    {"message": "This API returns blobs up to 1 MB in size."},
                    status_code=403,
                )
            raw_len = len(_LARGE_TEXT_CACHE.encode("utf-8"))
            return JSONResponse(
                {
                    "type": "file",
                    "encoding": "none",
                    "size": raw_len,
                    "name": "large_report.py",
                    "path": file_path,
                    "sha": BLOB_LARGE,
                    "content": "",
                }
            )
        if file_path == "src/billing/minified_bundle.js":
            raw = _SINGLE_LINE_30K.encode("utf-8")
            return JSONResponse(
                {
                    "type": "file",
                    "encoding": "base64",
                    "size": len(raw),
                    "name": "minified_bundle.js",
                    "path": file_path,
                    "sha": BLOB_SINGLE_LINE,
                    "content": base64.b64encode(raw).decode("ascii"),
                }
            )
        if file_path == "src/billing/empty.py":
            return JSONResponse(
                {
                    "type": "file",
                    "encoding": "none",
                    "size": 0,
                    "name": "empty.py",
                    "path": file_path,
                    "sha": "0" * 40,
                    "content": "",
                }
            )
        if file_path == "src/billing/huge.txt":
            return JSONResponse(
                {
                    "type": "file",
                    "encoding": "none",
                    "size": 2_621_440,
                    "name": "huge.txt",
                    "path": file_path,
                    "sha": "9" * 40,
                    "content": "",
                }
            )
        if file_path == "assets/logo.png":
            raw_bin = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
            return JSONResponse(
                {
                    "type": "file",
                    "encoding": "base64",
                    "size": len(raw_bin),
                    "name": "logo.png",
                    "path": file_path,
                    "sha": "8" * 40,
                    "content": base64.b64encode(raw_bin).decode("ascii"),
                }
            )
        if file_path in ("src/billing/b.py", "src/billing/c.py"):
            raw = f"# {file_path}\n".encode()
            return JSONResponse(
                {
                    "type": "file",
                    "encoding": "base64",
                    "size": len(raw),
                    "name": file_path.split("/")[-1],
                    "path": file_path,
                    "sha": ("7" * 39) + ("1" if file_path.endswith("b.py") else "2"),
                    "content": base64.b64encode(raw).decode("ascii"),
                }
            )
        return JSONResponse({"message": "Not Found"}, status_code=404)

    async def get_blob(request: Request) -> Response:
        owner = str(request.path_params["owner"])
        repo = str(request.path_params["repo"])
        sha = str(request.path_params["sha"])
        err = _auth(request, owner, repo)
        if err is not None:
            return err
        if sha == BLOB_LARGE:
            return JSONResponse(
                {
                    "sha": BLOB_LARGE,
                    "size": len(_LARGE_TEXT_CACHE.encode("utf-8")),
                    "encoding": "base64",
                    "content": _LARGE_B64_CACHE,
                }
            )
        return JSONResponse({"message": "Not Found"}, status_code=404)

    async def get_commit(request: Request) -> Response:
        owner = str(request.path_params["owner"])
        repo = str(request.path_params["repo"])
        ref = str(request.path_params["ref"])
        err = _auth(request, owner, repo)
        if err is not None:
            return err
        if ref in (HEAD_SHA_42_V1, "main"):
            return JSONResponse({"sha": HEAD_SHA_42_V1, "commit": {"tree": {"sha": TREE_SHA_V1}}})
        if ref == "feature/review":
            return JSONResponse({"sha": st.head_sha_42, "commit": {"tree": {"sha": st.branch_tree_sha}}})
        if ref == "truncated-ref":
            return JSONResponse({"sha": "5" * 40, "commit": {"tree": {"sha": "6" * 40}}})
        return JSONResponse({"message": "No commit found for ref"}, status_code=404)

    async def get_tree(request: Request) -> Response:
        owner = str(request.path_params["owner"])
        repo = str(request.path_params["repo"])
        tree_sha = str(request.path_params["tree_sha"])
        err = _auth(request, owner, repo)
        if err is not None:
            return err
        if tree_sha in (TREE_SHA_V1, TREE_SHA_BRANCH_V1, TREE_SHA_BRANCH_V2):
            active_files = (
                st.branch_files
                if tree_sha in (TREE_SHA_BRANCH_V1, TREE_SHA_BRANCH_V2)
                else [
                    "src/billing/b.py",
                    "src/billing/c.py",
                    "src/billing/calc.py",
                    "src/billing/deep/nested/util.py",
                    "static/app.js",
                    "README.md",
                ]
            )
            entries: list[dict[str, Any]] = [
                {"path": "src", "mode": "040000", "type": "tree", "sha": "t1"},
                {"path": "src/billing", "mode": "040000", "type": "tree", "sha": "t2"},
                {"path": "src/billing/deep", "mode": "040000", "type": "tree", "sha": "t3"},
                {"path": "src/billing/deep/nested", "mode": "040000", "type": "tree", "sha": "t4"},
            ]
            for fp in active_files:
                entries.append({"path": fp, "mode": "100644", "type": "blob", "size": 128, "sha": "b1"})
            return JSONResponse({"sha": tree_sha, "tree": entries, "truncated": False})
        if tree_sha == "6" * 40:
            return JSONResponse(
                {
                    "sha": tree_sha,
                    "tree": [
                        {"path": f"pkg/mod_{i}.py", "mode": "100644", "type": "blob", "size": 64, "sha": f"s{i}"}
                        for i in range(1, 6)
                    ],
                    "truncated": True,
                }
            )
        return JSONResponse({"message": "Not Found"}, status_code=404)

    routes = [
        Route("/fixture/stats", fixture_stats, methods=["GET"]),
        Route("/fixture/reset", fixture_reset, methods=["POST"]),
        Route("/fixture/mutate-pr", fixture_mutate_pr, methods=["POST"]),
        Route("/fixture/race-next-files-fetch", fixture_race_next_files, methods=["POST"]),
        Route("/fixture/race-next-comments-page", fixture_race_next_comments, methods=["POST"]),
        Route("/fixture/mutate-branch", fixture_mutate_branch, methods=["POST"]),
        Route("/fixture/mutate-comments", fixture_mutate_comments, methods=["POST"]),
        Route("/repos/{owner}/{repo}/pulls/{number:int}", get_pull, methods=["GET"]),
        Route("/repos/{owner}/{repo}/pulls/{number:int}/files", get_pull_files, methods=["GET"]),
        Route("/repos/{owner}/{repo}/pulls/{number:int}/commits", get_pull_commits, methods=["GET"]),
        Route("/repos/{owner}/{repo}/pulls/{number:int}/comments", get_pull_comments, methods=["GET"]),
        Route("/repos/{owner}/{repo}/issues/{number:int}/comments", get_issue_comments, methods=["GET"]),
        Route("/repos/{owner}/{repo}/contents/{file_path:path}", get_contents, methods=["GET"]),
        Route("/repos/{owner}/{repo}/git/blobs/{sha}", get_blob, methods=["GET"]),
        Route("/repos/{owner}/{repo}/commits/{ref:path}", get_commit, methods=["GET"]),
        Route("/repos/{owner}/{repo}/git/trees/{tree_sha}", get_tree, methods=["GET"]),
    ]
    return Starlette(routes=routes), st


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="python -m tests.mock_github",
        description="Deterministic mock GitHub REST API server for github-custom-mcp testing",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=18080, help="Bind port (default: 18080)")
    ns = parser.parse_args()
    app, _ = create_mock_github_app()
    uvicorn.run(app, host=ns.host, port=ns.port, access_log=False)


if __name__ == "__main__":  # pragma: no cover
    main()
