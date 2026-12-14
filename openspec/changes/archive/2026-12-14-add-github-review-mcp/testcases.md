# Manual End-to-End Acceptance Cases: GitHub Review MCP (`add-github-review-mcp`)

This casebook verifies the standalone read-only GitHub Review MCP server under `mcp-servers/github-custom-mcp/` both independently via Streamable HTTP MCP clients and registered inside AgentOS. Every path below is relative to the repository root.

## Shared Isolated Setup

### Controlled Mock GitHub Setup (for `GRM-01` through `GRM-09`)

1. From the repository root, install dependencies for the standalone MCP server:

   ```zsh
   uv sync --directory mcp-servers/github-custom-mcp --locked
   ```

2. In **Terminal A**, start the deterministic mock GitHub REST API server on `127.0.0.1:18080`:

   ```zsh
   uv run --directory mcp-servers/github-custom-mcp \
     python -m tests.mock_github --host 127.0.0.1 --port 18080
   ```

   `tests.mock_github` provides the following controlled fixtures and `/fixture/*` control endpoints (`GET /fixture/stats`, `POST /fixture/reset`, `POST /fixture/mutate-pr`, `POST /fixture/race-next-files-fetch`, `POST /fixture/race-next-comments-page`, `POST /fixture/mutate-branch`, `POST /fixture/mutate-comments`):
   - Valid `PAT_A` (`ghp_valid_alpha_token`) authorized for `acme/payments` and `PAT_A2` (`ghp_valid_alpha_second_token`) also authorized for `acme/payments` (with its own isolated cache partition).
   - Valid `PAT_B` (`ghp_valid_beta_token`) **denied** (`403` forbidden) on `acme/payments`.
   - Invalid `PAT_BAD` (`ghp_revoked_token`) returning HTTP `401` on GitHub REST endpoints.
   - Rate-limited repo `acme/throttled` returning HTTP `403` with `X-RateLimit-Remaining: 0`, `Retry-After: 20`, and `X-RateLimit-Reset`.
   - Redirect test paths: same-origin `301` (`acme/old-payments` → `acme/payments`) and cross-origin `302` (`acme/evil-redirect` → `http://127.0.0.1:19999/leak`).
   - Standard PR `acme/payments#42` (`base_sha = base42...`, `head_sha = head42v1...`, 6 files, 5 commits):
     - `src/billing/calc.py` (Python, multi-hunk patch including a 2,500-character added line ending with `TAIL_SENTINEL_END_991`),
     - `src/billing/quotes_heavy.py` (Python, ~11,800 characters of quote-dense added lines ending with `QUOTE_DIFF_TAIL_552`),
     - `src/generated/proto_pb2.py` (Python, omitted `patch`),
     - `tests/test_calc.py` (Python, patch),
     - `static/app.js` (JavaScript, patch),
     - `assets/logo.png` (binary, omitted `patch`).
   - Multi-page comment shift PR `acme/payments#102`: 102 inline review comments (`per_page=100` → 2 upstream pages) where comments 1–100 and 102 are under `docs/` and **only comment #101** is on `src/billing/calc.py`. Arming `POST /fixture/race-next-comments-page` deletes comment #1 right after upstream page 1 (`1..100`) is served so comment #101 shifts onto page 1 before page 2 is read.
   - Truncation PR `acme/payments#3001`: `changed_files = 3001` (`/pulls/3001/files` returns 3,000 `docs/file_NNNN.md` entries, omitting #3,001 `src/late_match.py`), `commits = 251` (`/pulls/3001/commits` stops at 250 without a `next` link), and 3,050 review comments spanning 31 pages.
   - Repository files at `head42v1...` and mutable branch `feature/review`:
     - `src/billing/calc.py` (260 lines, `<= 1 MiB`; on `feature/review`, initially `blob_sha = blob_calc_v1` with 260 lines, mutable via `POST /fixture/mutate-branch` to `blob_sha = blob_calc_v2`),
     - `src/billing/large_report.py` (~1.5 MiB UTF-8 text via `object` metadata + `/git/blobs/{sha}`),
     - `src/billing/minified_bundle.js` (single line of `30,000` characters ending with `SINGLE_LINE_TAIL_773`),
     - `src/billing/empty.py` (`0` bytes),
     - `src/billing/huge.txt` (`2.5 MiB` > 2 MiB limit),
     - `assets/logo.png` (binary).
   - Git trees for commit SHA `head42v1...`, mutable slash-containing branch `feature/review` (`[src/billing/b.py, src/billing/c.py, src/billing/calc.py, src/billing/deep/nested/util.py]`), and `truncated-ref` (`"truncated": true`).
   - PR `#42` activity:
     - 4 issue comments (including an `18,000`-character body ending with `COMMENT_TAIL_882`, and a final issue comment `"FINAL_COMMENT_AFTER_LONG_HUNK_441"`),
     - 4 inline review comments across `src/billing/calc.py` and `static/app.js` (including one on `src/billing/quotes_heavy.py` with short `body = "Check escaping"` and an `11,800`-character quote-dense `diff_hunk` that JSON-escapes past `17,700` characters, ordered right before `"FINAL_COMMENT_AFTER_LONG_HUNK_441"`),
     - 5 PR commits.

3. In **Terminal B**, launch the standalone MCP server pointed at `tests.mock_github`:

   ```zsh
   GITHUB_API_BASE=http://127.0.0.1:18080 \
   GITHUB_REVIEW_MCP_CACHE_TTL_SECONDS=300 \
   uv run --directory mcp-servers/github-custom-mcp \
     github-custom-mcp --host 127.0.0.1 --port 8765
   ```

4. Keep **Terminal B** logs visible throughout testing to confirm zero raw PAT values appear.

### AgentOS Integration Setup & External Prerequisites (for `GRM-10`)

- **External Prerequisites** (tracked separately in AgentOS Slim outside `mcp-servers/github-custom-mcp/`):
  1. Step 1 MCP modes (`workspace_bearer` and personal `bearer`) plus the Slim `RunSessions` fix in `src/agentos/mcp_connections.py` propagating mid-session background HTTP `401` errors to awaiting `call_tool` callers without waiting for the 30s RPC timeout.
  2. Slim selective forwarding of recoverable MCP `CallToolResult.structuredContent` error fields (`error_code`, `action`, `retry_after_seconds`, `rate_limit_reset`, `current_revision`, `message`) into model-visible `ToolMessage` payloads.
- Follow `testcases/README.md` to start an isolated AgentOS QA API (`http://127.0.0.1:5194`) and Worker against a fresh temporary SQLite database with `AGENTOS_CREDENTIAL_KEY` set while `github-custom-mcp` runs at `http://127.0.0.1:8765/mcp`.

---

## GRM-01: Health Check and Zero-Upstream Discovery of Six Read-Only Tools with Strict Schemas

- **Spec scenario**: `Discover six read-only review tools with strict input schemas`
- **Prerequisites & roles**: `tests.mock_github` and `github-custom-mcp` running; caller holding `PAT_A`.
- **Concrete inputs**:
  - `GET http://127.0.0.1:8765/healthz` (no `Authorization` header)
  - MCP `initialize` + `tools/list` over `POST http://127.0.0.1:8765/mcp` with `Authorization: Bearer ghp_valid_alpha_token`
- **Actions**:
  1. Reset mock stats (`curl -X POST http://127.0.0.1:18080/fixture/reset`).
  2. Run `curl -i http://127.0.0.1:8765/healthz`.
  3. Connect via `mcp.client.streamable_http.streamable_http_client` with `Authorization: Bearer ghp_valid_alpha_token`, call `initialize()`, and call `list_tools()`.
  4. Check `GET http://127.0.0.1:18080/fixture/stats` to verify upstream GitHub call count.
- **Expected results**:
  - `GET /healthz` returns HTTP `200` with `{"status": "ok"}`.
  - `initialize()` returns concise server `instructions` (< 600 chars) and `list_tools()` returns exactly 6 tools (`get_pr_overview`, `get_pr_diff`, `read_repo_file`, `list_repo_tree`, `get_pr_comments`, `get_pr_commits`), each with `readOnlyHint == true`, `destructiveHint == false`, `idempotentHint == true`, `openWorldHint == true`, `inputSchema.additionalProperties == false`, and zero write tools.
  - Mock upstream GitHub call count remains `0` after `initialize` + `tools/list`.
- **Evidence to record**: `/healthz` status, 6 tool names/annotations/`additionalProperties`, `instructions` length, and mock upstream request count (`0`).

---

## GRM-02: Missing/Blank Bearer, Post-Initialize Tool-Call HTTP 401, and Redirect Safety

- **Spec scenario**: `Reject missing or GitHub-rejected Bearer tokens with HTTP 401`
- **Prerequisites & roles**: `tests.mock_github` and `github-custom-mcp` running (`PAT_BAD` returns GitHub `401`).
- **Concrete inputs**:
  - Request 1: `POST /mcp` without `Authorization`
  - Request 2: `POST /mcp` with `Authorization: Bearer    `
  - Session 3: MCP client with `Authorization: Bearer ghp_revoked_token` calling `initialize()`, then `get_pr_overview(owner="acme", repo="payments", pull_number=42)`
  - Redirect Calls 4a & 4b (`PAT_A`): `get_pr_overview(owner="acme", repo="old-payments", pull_number=42)` (same-origin `301`) vs `get_pr_overview(owner="acme", repo="evil-redirect", pull_number=42)` (cross-origin `302`)
- **Actions**:
  1. Send Request 1 and Request 2 via `curl -i`.
  2. Open Session 3 with `ghp_revoked_token`: verify `initialize()` succeeds (`200`), then invoke `get_pr_overview` and capture the HTTP status / exception.
  3. Run Redirect Calls 4a and 4b with `PAT_A`.
  4. Check **Terminal B** logs and response payloads for any token strings.
- **Expected results**:
  - Requests 1 and 2 return HTTP `401` (`WWW-Authenticate: Bearer`) with `0` upstream requests.
  - In Session 3, `initialize()` succeeds with HTTP `200`, and the subsequent `tools/call` `POST /mcp` returns **HTTP `401`** (`WWW-Authenticate: Bearer`).
  - Call 4a follows the same-origin `301` and returns PR `#42`; Call 4b blocks the cross-origin `302` (`isError=True`, `structuredContent.error_code == "redirect_blocked"`) without sending `Authorization` to `127.0.0.1:19999`.
  - Zero occurrences of `ghp_revoked_token` or `ghp_valid_alpha_token` appear in responses or logs.
- **Evidence to record**: HTTP status lines for Requests 1–2 and Session 3 (`initialize` `200` → `tools/call` `401`), Call 4a/4b `structuredContent`, and zero-match log grep.

---

## GRM-03: Structured Error Metadata for Schema Violations, Access Denial, Rate Limits, and 404

- **Spec scenario**: `Return structured error metadata for schema violations, unknown fields, rate limits, and denials`
- **Prerequisites & roles**: `tests.mock_github` reset; caller using `PAT_A` and `PAT_B`.
- **Concrete inputs**:
  - Call 0a (missing required field): `call_tool("get_pr_overview", {"owner": "acme", "repo": "payments"})` (`pull_number` omitted) with `PAT_A`.
  - Call 0b (wrong string type): `call_tool("get_pr_overview", {"owner": "acme", "repo": "payments", "pull_number": "xyz"})` with `PAT_A`.
  - Call 0c (coercible boolean type): `call_tool("get_pr_overview", {"owner": "acme", "repo": "payments", "pull_number": true})` with `PAT_A`.
  - Call 1 (access denial): `get_pr_overview(owner="acme", repo="payments", pull_number=42)` with `PAT_B`.
  - Call 2 (rate limit): `get_pr_overview(owner="acme", repo="throttled", pull_number=1)` with `PAT_A`.
  - Call 3 (missing PR): `get_pr_overview(owner="acme", repo="payments", pull_number=9999)` with `PAT_A`.
- **Actions**:
  1. Reset `/fixture/stats`, execute Calls 0a, 0b, and 0c, verify `structuredContent` on each, and confirm `/fixture/stats` still records `0` upstream GitHub requests (specifically confirming `pull_number: true` never requested `/repos/acme/payments/pulls/1`).
  2. Execute Calls 1, 2, and 3 and inspect both `reply.content[0].text` and `reply.structuredContent`.
  3. Run a valid `get_pr_overview(owner="acme", repo="payments", pull_number=42)` with `PAT_A`.
- **Expected results**:
  - Calls 0a, 0b, and 0c all return `isError=True` with **non-null `structuredContent`** (`error_code: "invalid_argument"`, `retryable: false`, `action: "fix_arguments"`) and **0** upstream GitHub requests.
  - Call 1 returns `isError=True`, `content[0].text` containing `"Forbidden: resource not accessible"`, and `structuredContent` (`error_code: "forbidden"`, `retryable: false`, `action: "check_permissions_or_target"`).
  - Call 2 returns `isError=True` and `structuredContent` (`error_code: "rate_limited"`, `retryable: true`, `action: "wait_and_retry"`, `retry_after_seconds: 20`, non-null `rate_limit_reset`).
  - Call 3 returns `isError=True` and `structuredContent` (`error_code: "not_found"`, `retryable: false`, `action: "check_permissions_or_target"`).
  - Follow-up valid call succeeds normally.
- **Evidence to record**: `structuredContent` JSON for Calls 0a, 0b, 0c, 1, 2, 3, mock request count `0` after Calls 0a–0c, and follow-up success.

---

## GRM-04: PR Overview Filtering, Single-Page Race, Legacy `page=2` Rejection, and 3,001-File Truncation

- **Spec scenarios**: `Filter PR overview files by language and directory within serialized budget`; `Reject single-page races, mid-pagination updates, filter changes, and legacy page arguments`
- **Prerequisites & roles**: `tests.mock_github` reset; caller using `PAT_A`.
- **Concrete inputs**:
  - Call 1 (filtered): `get_pr_overview(owner="acme", repo="payments", pull_number=42, languages=["py"], path_prefixes=["src/"], exclude_prefixes=["src/generated/"])`
  - Call 2 (cursor pagination): `get_pr_overview(owner="acme", repo="payments", pull_number=42, per_page=2)` following `next_cursor` to completion.
  - Call 3a (single-page mid-call race): arm `POST /fixture/race-next-files-fetch` so PR `#42` switches from `head42v1...` to `head42v2_same_count...` (editing 1 line of `calc.py`, keeping file count 6) **between** initial `GET /pulls/42` and the single `GET /pulls/42/files` call, then invoke `get_pr_overview(owner="acme", repo="payments", pull_number=42)`.
  - Call 3b (mid-pagination PR push): reset fixture, fetch page 1 (`per_page=2`), mutate PR `#42` via `POST /fixture/mutate-pr`, then call `get_pr_overview` with page 1's `next_cursor`.
  - Call 3c (same-revision filter change, malformed cursor, and legacy `page=2` without cursor): reset fixture, fetch page 1 (`languages=["python"], per_page=1`), reuse `next_cursor` with `languages=["javascript"]`; test `cursor="not-a-valid-cursor"`; reset `/fixture/stats` and call `call_tool("get_pr_overview", {"owner": "acme", "repo": "payments", "pull_number": 42, "page": 2})`.
  - Call 4 (3,001-file truncation): `get_pr_overview(owner="acme", repo="payments", pull_number=3001, path_prefixes=["src/"])`.
- **Actions**:
  1. Execute Calls 1 and 2 and check `len(reply.content[0].text) < 16000`.
  2. Execute Calls 3a, 3b, and 3c (resetting fixture between mutations).
  3. Execute Call 4 on PR `#3001`.
- **Expected results**:
  - Call 1 returns serialized JSON `< 16,000` chars, `pr_revision: "base42...:head42v1..."`, `total_pr_files: 6`, `scanned_files: 6`, `upstream_truncated: false`, `coverage_complete: true`, and only `src/billing/calc.py` + `src/billing/quotes_heavy.py`.
  - Call 2 enumerates all 6 files across 3 cursor pages without duplicates and terminates with `has_more: false`.
  - Calls 3a and 3b fail with `isError=True`, `structuredContent.error_code == "pr_revision_changed"`, `action == "restart_from_page_1"`, and `current_revision` populated.
  - Call 3c rejects changed `languages` with `error_code == "cursor_mismatch"`, rejects malformed `cursor` with `error_code == "invalid_argument"`, and **rejects `page=2` (without `cursor`) with `isError=True`, `structuredContent.error_code == "invalid_argument"`, `action == "fix_arguments"`, and `0` upstream GitHub requests** (never silently returning page 1!).
  - Call 4 reports `total_pr_files: 3001`, `scanned_files: 3000`, `matched_files: 0`, **`upstream_truncated: true`**, **`coverage_complete: false`**, and `coverage_warning`.
- **Evidence to record**: Serialized char lengths, `structuredContent` errors for Calls 3a/3b/3c (plus `0` upstream calls on `page=2`), and Call 4 truncation fields.

---

## GRM-05: Serialized-Budget Quote-Dense & Oversized-Line Diffs, Single-Page Race, and Patchless Notices

- **Spec scenarios**: `Format filtered PR hunks with exact old and new line numbers`; `Bound full serialized JSON length, split oversized lines losslessly, and reject revision drift`; `Report binary and patchless files explicitly`
- **Prerequisites & roles**: `tests.mock_github` reset; caller using `PAT_A`.
- **Concrete inputs**:
  - Call 1a (quote-dense serialized budget): `get_pr_diff(owner="acme", repo="payments", pull_number=42, files=["src/billing/quotes_heavy.py"])` (default `max_chars=12000`) following `next_cursor` until `has_more == false`.
  - Call 1b (2,500-char single line under `max_chars=1500`): `get_pr_diff(owner="acme", repo="payments", pull_number=42, files=["src/billing/calc.py"], max_chars=1500)` following `next_cursor` until `has_more == false`.
  - Call 2a (single-page mid-call race): arm `POST /fixture/race-next-files-fetch` and call `get_pr_diff(owner="acme", repo="payments", pull_number=42, files=["src/billing/calc.py"])`.
  - Call 2b (mid-pagination PR push & changed filter): reset fixture, fetch page 1 (`max_chars=1500`), test changed `files` filter (`cursor_mismatch`), then mutate PR `#42` and test `next_cursor` (`pr_revision_changed`).
  - Call 3 (patchless/binary) & Call 4 (3,001-file truncation): `files=["assets/logo.png", "src/generated/proto_pb2.py"]` on PR `#42`, and `path_prefixes=["src/"]` on PR `#3001`.
- **Actions**:
  1. Execute Calls 1a and 1b across all `next_cursor` pages, recording `len(reply.content[0].text)` on every page and reassembling diff text.
  2. Execute Calls 2a and 2b (resetting fixture afterward), then Calls 3 and 4.
- **Expected results**:
  - Every page of Call 1a (despite dense `\"` JSON escaping) has `len(reply.content[0].text) <= 12000 < 16000` with `next_cursor` intact, and reassembling pages delivers `QUOTE_DIFF_TAIL_552` once.
  - Every page of Call 1b has `len(reply.content[0].text) <= 1500`, formats `old:new` line numbers accurately (`10:10`, `11:-`, `-:11`), and delivers `TAIL_SENTINEL_END_991` **once and intact** via intra-line `char_offset` slices.
  - Calls 2a and 2b return `isError=True` with `error_code == "pr_revision_changed"` and `"cursor_mismatch"`.
  - Call 3 emits explicit `read_repo_file` notices; Call 4 sets `upstream_truncated: true, coverage_complete: false`.
- **Evidence to record**: Max serialized char lengths, single-occurrence verification of `QUOTE_DIFF_TAIL_552` and `TAIL_SENTINEL_END_991`, Call 2a/2b `structuredContent`, and Call 3/4 outputs.

---

## GRM-06: Inline (`<= 1 MiB`), Large (`1.5 MiB`), `30,000`-Char Single-Line, and Pinned-Blob Mutable Branch File Reads

- **Spec scenarios**: `Cache inline and large files, slice single-line files, and enforce pinned blob continuity`; `Handle empty files, out-of-range lines, directories, and binary or oversized files`
- **Prerequisites & roles**: `tests.mock_github` reset; `github-custom-mcp` running (or started with `--cache-max-entries 2` / short TTL for the eviction sub-step); caller using `PAT_A`.
- **Concrete inputs**:
  - Normal file (`<= 1 MiB`, 260 lines): `src/billing/calc.py` at `ref="head42v1..."` (`1..100`, `101..200`, `250..400`, `300..350`).
  - Large file (`1.5 MiB`): `src/billing/large_report.py` at `ref="head42v1..."` (`1..100`, `101..200`).
  - Single-line `30,000`-char file: `src/billing/minified_bundle.js` at `ref="head42v1..."` (`start_line=1, end_line=1`), iterating via `next_cursor` until `has_more == false`.
  - Mutable branch pinned-blob Scenario A (in-TTL branch move): read `src/billing/calc.py` at `ref="feature/review"` (`start_line=1, end_line=200, max_chars=1500`) returning page 1 (`blob_calc_v1`) and `next_cursor`; mutate `feature/review` via `POST /fixture/mutate-branch` to `blob_calc_v2` **while `blob_calc_v1` is still cached**; call `read_repo_file` with page 1's `next_cursor`.
  - Mutable branch pinned-blob Scenario B (cache eviction + repopulation with new blob B): read 2 other files when `cache_max_entries=2` (evicting `(PAT_A, feature/review, src/billing/calc.py)`), issue a fresh uncursored `read_repo_file` on `ref="feature/review", path="src/billing/calc.py", start_line=1, end_line=5` so the cache is repopulated with `blob_calc_v2`, then pass Scenario A's old `blob_calc_v1` `next_cursor` (hitting the cache entry that now holds `blob_calc_v2`).
  - Empty file (`0` bytes): `src/billing/empty.py`; plus 5 error cases (`start_line=50, end_line=10`, dir `src/billing`, binary `assets/logo.png`, `2.5 MiB` `src/billing/huge.txt`, missing `src/missing.py`).
- **Actions**:
  1. Verify upstream `GET` deltas via `/fixture/stats` for cold/warm reads of `src/billing/calc.py` and `1.5 MiB` `src/billing/large_report.py`.
  2. Read `src/billing/minified_bundle.js` across all `next_cursor` pages, recording `len(reply.content[0].text)` and reassembling line 1.
  3. Execute Mutable Branch Scenario A (in-TTL branch move) and Scenario B (eviction + cache repopulation with `blob_calc_v2`, then old `next_cursor` hitting cache).
  4. Read `src/billing/empty.py` and run the 5 error calls.
- **Expected results**:
  - Normal file: cold=**1** `GET`, warm=**0** `GET`s; `250..400` clamps to `250..260`; `300..350` returns non-error empty slice (`total_lines: 260`).
  - `1.5 MiB` file: cold=**2** `GET`s (`Accept: application/vnd.github.object+json` + `/git/blobs/{sha}`), warm=**0** `GET`s.
  - `30,000`-char single-line file: every page `< 16,000` serialized chars, warm continuations issue `0` extra `GET`s, and `SINGLE_LINE_TAIL_773` is reconstructed once and intact.
  - Scenario A (in-TTL branch move): continuation hits cached `blob_calc_v1` with **0** upstream `GET`s (`cache_hit: true`) and coherently returns lines from pinned `blob_calc_v1` without mixing `blob_calc_v2`.
  - Scenario B (evicted & repopulated cache hit on `blob_calc_v2`): continuation hits the cached `blob_calc_v2` entry (`0` extra `GET`s), detects `entry.blob_sha ("blob_calc_v2") != cursor.blob_sha ("blob_calc_v1")`, and fails with `isError=True`, `structuredContent.error_code == "file_revision_changed"`, `action == "restart_from_page_1"`, `current_revision == "blob_calc_v2"`.
  - `0`-byte file returns non-error empty slice (`total_lines: 0`); the 5 error calls return `isError=True` with structured `error_code`.
- **Evidence to record**: Upstream `GET` deltas, `SINGLE_LINE_TAIL_773` check, Scenario A `0`-GET coherent `blob_calc_v1` output, Scenario B `file_revision_changed` `structuredContent` on repopulated cache hit, and 5 error codes.

---

## GRM-07: Cross-PAT File Cache Isolation

- **Spec scenario**: `Isolate file cache entries across different PATs`
- **Prerequisites & roles**: `PAT_A` allowed and `PAT_B` denied (`403`) on `acme/payments`.
- **Concrete inputs**:
  - Call 1 (`PAT_A`): `read_repo_file(owner="acme", repo="payments", path="src/billing/calc.py", ref="head42v1...", start_line=1, end_line=20)`
  - Call 2 (`PAT_B`): identical arguments with `Authorization: Bearer ghp_valid_beta_token`
- **Actions**:
  1. Execute Call 1 with `PAT_A` to warm cache, then immediately execute Call 2 with `PAT_B` and inspect `/fixture/stats`.
- **Expected results**:
  - Call 2 misses `PAT_A`'s cache entry, sends a fresh upstream request bearing `PAT_B`, and returns `isError=True` (`structuredContent.error_code == "forbidden"`) with zero cached content leaked.
- **Evidence to record**: Upstream request entry for `PAT_B` and Call 2 `structuredContent`.

---

## GRM-08: Filtered Repository Tree, Mid-Pagination Branch Mutation, and Truncation Flags

- **Spec scenarios**: `Filter repository tree and reject mid-pagination branch mutations`; `Surface GitHub tree truncation and paginate within serialized budget`
- **Prerequisites & roles**: `tests.mock_github` reset; caller using `PAT_A`.
- **Concrete inputs**:
  - Call 1 (filtered + pagination): `list_repo_tree(owner="acme", repo="payments", ref="feature/review", path_prefix="src/billing", max_depth=1, languages=["python"], limit=1)` following `next_cursor` to completion.
  - Call 2 (mid-pagination branch mutation): fetch page 1 (`limit=1`, returning `src/billing/b.py` and `resolved_tree_sha`), call `POST /fixture/mutate-branch` to delete `src/billing/b.py` on `feature/review` (updating its tree SHA), then request page 2 with page 1's `next_cursor`; reset fixture afterward.
  - Call 3 (truncated tree): `list_repo_tree(owner="acme", repo="payments", ref="truncated-ref", limit=2)`.
- **Actions**:
  1. Run Call 1 across pages, then run Call 2 (page 1 → mutate `feature/review` → page 2), reset fixture, and run Call 3.
- **Expected results**:
  - Call 1 resolves `feature/review` to `resolved_tree_sha` and returns `[src/billing/b.py, src/billing/c.py, src/billing/calc.py]` across 3 pages (`upstream_truncated: false, coverage_complete: true`).
  - Call 2 rejects page 2 after the branch edit with `isError=True`, `structuredContent.error_code == "tree_revision_changed"`, `action == "restart_from_page_1"`, and `current_revision` set to the new tree SHA (never skipping `src/billing/c.py`).
  - Call 3 sets `upstream_truncated: true, coverage_complete: false` with serialized JSON `< 16,000` chars.
- **Evidence to record**: `resolved_tree_sha` and entries from Call 1, `tree_revision_changed` `structuredContent` from Call 2, and Call 3 truncation flags.

---

## GRM-09: PR Comments (Oversized Quote-Dense `diff_hunk` + Body Slicing, Intra-Call Page-Shift Race, 31-Page Cap) and PR Commits (Mid-Pagination Force-Push & 251-Commit Ceiling)

- **Spec scenarios**: `Slice oversized inline diff hunks and comment bodies losslessly and detect intra-call shifts`; `Filter inline review comments, reject contradictory filters, and flag 30-page scan caps`; `Paginate PR commits consistently and reject mid-pagination force-pushes`; `Surface GitHub's 250-commit ceiling on large pull requests`
- **Prerequisites & roles**: `tests.mock_github` reset; caller using `PAT_A`.
- **Concrete inputs**:
  - Comments Call 1a (default `max_chars=12000` across 18,000-char `body` + 11,800-char quote-dense `diff_hunk` + trailing comment): `get_pr_comments(owner="acme", repo="payments", pull_number=42, kind="all")` iterating via `next_cursor` until `has_more == false`.
  - Comments Call 1b (`max_chars=1500` across short `body` + quote-dense `diff_hunk` + trailing issue comment): `get_pr_comments(owner="acme", repo="payments", pull_number=42, kind="all", max_chars=1500)` iterating via `next_cursor` until `has_more == false`.
  - Comments Call 2a (**intra-call multi-page deletion race on PR `#102`**): arm `POST /fixture/race-next-comments-page` (so comment #1 of 102 is deleted right after upstream page 1 `1..100` is read, shifting the sole `src/` match #101 onto page 1 before page 2 is read) and invoke `get_pr_comments(owner="acme", repo="payments", pull_number=102, kind="review", path_prefixes=["src/"])`.
  - Comments Call 2b (between-call comment mutation & contradictory filter): reset fixture, fetch page 1 (`limit=1`) on PR `#42`, mutate comments via `POST /fixture/mutate-comments`, pass `next_cursor` (`comments_changed`); test `kind="issue", path_prefixes=["src/billing"]` (`invalid_argument`).
  - Comments Call 3 (31-page cap): `get_pr_comments(owner="acme", repo="payments", pull_number=3001, path_prefixes=["src/nonexistent"])`.
  - Commits Call 1 (clean 5-commit cursor pagination): `get_pr_commits(owner="acme", repo="payments", pull_number=42, per_page=2)` iterating via `next_cursor`.
  - Commits Call 2 (mid-pagination 5-commit force-push): fetch page 1 (`per_page=2`) on PR `#42`, force-push 5 replacement commits via `POST /fixture/mutate-pr` (keeping `total_pr_commits = 5` with new `head_sha`), then pass page 1's `next_cursor`; reset fixture afterward.
  - Commits Call 3 (251-commit ceiling): `get_pr_commits(owner="acme", repo="payments", pull_number=3001, per_page=100)` following `next_cursor` to commit 250.
- **Actions**:
  1. Run Comments Calls 1a and 1b through all `next_cursor` pages, recording `len(reply.content[0].text)` on every page and reassembling sliced `diff_hunk` and `body` values.
  2. Run Comments Calls 2a (intra-call shift on PR `#102`), 2b, and 3.
  3. Run Commits Calls 1–3.
- **Expected results**:
  - Comments Calls 1a and 1b keep every page `<= max_chars` (`<= 12000` and `<= 1500` respectively, `< 16,000`), advance two-stage `(hunk_char_offset, body_char_offset)` cursors without stalling on the quote-dense `11,800`-char `diff_hunk`, reconstruct `COMMENT_TAIL_882` and the full `diff_hunk` once and intact, and reach the trailing comment `"FINAL_COMMENT_AFTER_LONG_HUNK_441"` on the final page.
  - Comments Call 2a detects the mid-scan front-page deletion on PR `#102` and returns `isError=True` (`structuredContent.error_code == "comments_changed"`, `action == "restart_from_page_1"`)—never returning `matched: 0, coverage_complete: true`! A subsequent un-raced retry returns the 1 matching `src/billing/calc.py` review comment with `coverage_complete: true`.
  - Comments Call 2b returns `error_code == "comments_changed"` and `"invalid_argument"`; Comments Call 3 sets `scan_limit_reached: true, coverage_complete: false`.
  - Commits Call 1 delivers all 5 commits (`coverage_complete: true`); Commits Call 2 rejects page 2 after the same-count force-push with `error_code == "pr_revision_changed"`; Commits Call 3 reports `total_pr_commits: 251, upstream_truncated: true, coverage_complete: false`.
- **Evidence to record**: Max serialized lengths for Calls 1a/1b, single-occurrence verification of `COMMENT_TAIL_882` and `"FINAL_COMMENT_AFTER_LONG_HUNK_441"`, Call 2a `comments_changed` `structuredContent` + clean retry result, Call 2b/Commits Call 2 `structuredContent`, and 31-page / 251-commit truncation flags.

---

## GRM-10: AgentOS End-to-End Integration (Inline Cursors, Structured Error Forwarding, Shared 401, and Reactivated Personal Bearer Reconnect)

- **Spec scenarios**: `Discover six read-only review tools with strict input schemas`; `Reject missing or GitHub-rejected Bearer tokens with HTTP 401`; `Return structured error metadata for schema violations, unknown fields, rate limits, and denials`; `Bound full serialized JSON length, split oversized lines losslessly, and reject revision drift`
- **Prerequisites & roles**: Isolated AgentOS QA API + Worker running **with both tracked Slim prerequisites** (`RunSessions` mid-call `401` propagation and selective recoverable MCP structured error forwarding); `owner` (admin) and `teammate` (member) accounts; `github-custom-mcp` running on `http://127.0.0.1:8765/mcp` against `tests.mock_github`.
- **Concrete inputs**:
  - Server URL: `http://127.0.0.1:8765/mcp`
  - Review Agent bound to all 6 tools from `github-custom-mcp`
- **Actions**:
  1. **Discovery & inline cursor verification (`workspace_bearer`)**: As `owner`, register `http://127.0.0.1:8765/mcp` with `auth = workspace_bearer` and `PAT_A`, click **Discover tools** (confirming 6 active read-only tools), and bind them to Review Agent. As `teammate` (with zero personal credentials), ask Review Agent to read `src/billing/quotes_heavy.py` diff on PR `#42` and `src/billing/minified_bundle.js` at `head42v1...` to the end and report both tail markers (`QUOTE_DIFF_TAIL_552` and `SINGLE_LINE_TAIL_773`). Inspect recorded model requests / tool receipts to confirm zero `/large_tool_results/` eviction and visible `next_cursor` continuation.
  2. **Model-visible structured error differentiation**: Trigger `acme/throttled#1` (`rate_limited`), `acme/payments#9999` (`not_found`), and a mid-pagination `pr_revision_changed` call; inspect the next-turn model request inputs to confirm the model receives distinct `error_code`, `action`, `retry_after_seconds`, and `current_revision` fields rather than bare `mcp_tool_failed`.
  3. **Shared `workspace_bearer` mid-call `401`**: As `owner`, rotate `shared_token` to `PAT_BAD`. As `teammate`, run a PR `#42` read task (`initialize` returns `200`, first `tools/call` returns HTTP `401`), record elapsed time and failure code, then restore `PAT_A` and confirm recovery.
  4. **Personal `bearer` reactivation & mid-call `401` reconnect**:
     - As `owner`, switch the server to `auth = bearer` (which deactivates its catalog tools in AgentOS), open `owner`'s **Personal Settings** (`#settings`) and save `owner`'s valid personal token `PAT_A`, then return to **Platform → MCP Servers** and click **Discover tools** to reactivate all 6 original tool IDs to `active = 6` on Review Agent (or if registering a separate `bearer` server, discover with `owner`'s `PAT_A` and bind its 6 tools to Review Agent).
     - Reset `/fixture/stats` on `tests.mock_github`. As `teammate`, save invalid personal token `PAT_BAD` in `teammate`'s **Personal Settings**, dispatch a PR `#42` read task, verify in `/fixture/stats` that `tools/call` actually reached `github-custom-mcp` with `PAT_BAD` and returned HTTP `401`, observe the immediate personal reconnection prompt, connect `PAT_A`, and confirm the task resumes and completes.
- **Expected results**:
  - Step 1: Zero `/large_tool_results/` single-line eviction; the model receives `next_cursor` inline across turns and accurately reports both `QUOTE_DIFF_TAIL_552` and `SINGLE_LINE_TAIL_773`.
  - Step 2: Next-turn model `ToolMessage` inputs carry distinct `rate_limited` (`retry_after_seconds: 20`), `not_found`, and `pr_revision_changed` (`action: "restart_from_page_1"`) metadata.
  - Step 3: Fails immediately (no 30s timeout) with **`mcp_shared_auth_failed`** and recovers once `PAT_A` is restored.
  - Step 4: Admin re-discovery restores `6` active tools on Review Agent; `teammate`'s first `tools/call` with `PAT_BAD` reaches `github-custom-mcp`, triggers HTTP `401`, immediately enters personal reconnection without a 30s timeout, and completes after `teammate` connects `PAT_A`.
- **Evidence to record**: AgentOS commit SHA, zero-eviction receipt confirmation + both reconstructed tail sentinels, next-turn model error payloads for the 3 error codes, `/fixture/stats` confirming `teammate`'s `PAT_BAD` `tools/call` reached the server, elapsed times, and `mcp_shared_auth_failed` / personal reconnect run IDs.
