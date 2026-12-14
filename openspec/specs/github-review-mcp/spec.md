# github-review-mcp Specification

## Purpose

Provide a standalone, read-only Streamable HTTP GitHub Review MCP server that forwards caller Bearer PAT credentials to the GitHub REST API and delivers compact, serialized-budgeted, line-numbered, revision-consistent pull request and repository inspection evidence for code review Agents.

## Requirements

### Requirement: Serve read-only tools over stateless Streamable HTTP with PAT passthrough

The standalone server under `mcp-servers/github-custom-mcp/` SHALL expose `POST /mcp` (stateless Streamable HTTP) and unauthenticated `GET /healthz`. Every `/mcp` request SHALL require `Authorization: Bearer <PAT>`, forward that PAT only on same-origin GitHub REST `GET` calls without persisting or logging tokens, bound every serialized JSON tool result below `16,000` characters, and mark all tools `readOnlyHint = true` and `destructiveHint = false`.

#### Scenario: Discover six read-only review tools with strict input schemas

- **WHEN** an MCP client connects to `POST /mcp` with a non-empty `Authorization: Bearer <PAT>` header, runs `initialize`, and calls `tools/list`
- **THEN** `initialize` and `tools/list` succeed with zero upstream GitHub calls, returning concise server usage instructions and six tools (`get_pr_overview`, `get_pr_diff`, `read_repo_file`, `list_repo_tree`, `get_pr_comments`, `get_pr_commits`), each carrying `annotations.readOnlyHint = true`, `destructiveHint = false`, `idempotentHint = true`, `openWorldHint = true`, and `inputSchema.additionalProperties = false`
- **AND** no write or mutation tool is exposed, and `GET /healthz` returns HTTP `200` without authentication.

#### Scenario: Reject missing or GitHub-rejected Bearer tokens with HTTP 401

- **WHEN** a client sends a request to `POST /mcp` without an `Authorization: Bearer <PAT>` header or with a blank Bearer token, OR completes `initialize` and invokes a tool whose PAT is rejected by GitHub with HTTP `401`
- **THEN** the server responds to that HTTP request with HTTP `401` (`WWW-Authenticate: Bearer`) and never discloses any token value in responses or server logs
- **AND** upstream redirects are followed only when scheme and host:port match `GITHUB_API_BASE` so Bearer tokens are never forwarded across origins.

#### Scenario: Return structured error metadata for schema violations, unknown fields, rate limits, and denials

- **WHEN** a `tools/call` request omits a required field (such as `pull_number`), passes a wrong or coercible field type (such as `pull_number="xyz"` or boolean `pull_number=true`), passes an undeclared field (such as `page=2` without `cursor`), or fails due to GitHub `403` access denial, `403`/`429` rate limit, `404` missing resource, or mid-review revision/cursor mismatch
- **THEN** strict raw argument validation (`strict=true`) intercepts missing, mistyped/coercible, and undeclared fields before SDK coercion/stripping with zero upstream GitHub calls, and every tool failure returns `CallToolResult(isError=true)` carrying **both** `content` text and `structuredContent` (`error_code`, `message`, `retryable`, `action`, and optional `retry_after_seconds`, `rate_limit_reset`, `current_revision`)
- **AND** `forbidden` messages retain explicit `"Forbidden: resource not accessible"` wording while keeping the server healthy for subsequent requests.

### Requirement: Retrieve pull request overview with cursor-bound revision consistency and truncation flags

The `get_pr_overview` tool SHALL return pull request metadata (including `base_sha`, `head_sha`, and `pr_revision = "<base_sha>:<head_sha>"`) and changed files filterable by `languages`, `path_prefixes`, and `exclude_prefixes`. It SHALL re-verify PR SHAs after every `/files` fetch, require filter- and revision-bound `cursor` tokens for all subsequent pages, keep serialized JSON output within `max_chars` (`<= 15,000`), and flag upstream scan truncation.

#### Scenario: Filter PR overview files by language and directory within serialized budget

- **WHEN** a caller invokes `get_pr_overview` for a pull request touching Python files under `src/`, Python tests under `tests/`, and JavaScript files under `static/` with `languages=["python"]`, `path_prefixes=["src/"]`, and `exclude_prefixes=["src/generated/"]`
- **THEN** the serialized JSON response fits within `max_chars` (`< 16,000` characters) and includes PR metadata, `pr_revision`, `total_pr_files`, `scanned_files`, `coverage_complete: true`, `upstream_truncated: false`, and only matching `src/**/*.py` entries (excluding `src/generated/`).

#### Scenario: Reject single-page races, mid-pagination updates, filter changes, and legacy page arguments

- **WHEN** a PR push changes `base_sha` or `head_sha` between the initial PR metadata fetch and `/files` fetch (even on a single-page PR with unchanged file count) or between `cursor` pages, OR a caller reuses `next_cursor` with altered filter arguments, passes an invalid cursor, or passes an undeclared `page=2` field without `cursor`
- **THEN** `get_pr_overview` returns `isError: true` with `structuredContent.error_code` set to `pr_revision_changed` (`action: "restart_from_page_1"`, `current_revision`), `cursor_mismatch`, or `invalid_argument` (never silently returning page 1 on `page=2`), while bare `expected_pr_revision` is accepted only to validate an initial `cursor=null` request
- **AND** when `scanned_files < total_pr_files` (such as a 3,001-file PR truncated at 3,000 files where the sole `src/` match is entry 3,001), the response sets `upstream_truncated: true` and `coverage_complete: false` so zero matches in the scanned prefix are never reported as complete PR coverage.

### Requirement: Return line-numbered, serialized-budgeted, lossless pull request diffs

The `get_pr_diff` tool SHALL filter pull request file patches by `files`, `languages`, `path_prefixes`, and `exclude_prefixes`, annotate hunk lines with explicit old and new 1-based line numbers, re-verify `(base_sha, head_sha)` after every `/files` fetch (including single-page PRs), report upstream truncation, and paginate losslessly within a total serialized JSON `max_chars` budget (`<= 15,000`).

#### Scenario: Format filtered PR hunks with exact old and new line numbers

- **WHEN** a caller invokes `get_pr_diff` with `languages=["python"]` and `path_prefixes=["src/"]` on a PR containing context, deleted, and added lines across multiple hunks
- **THEN** only matching files are included alongside `base_sha`, `head_sha`, and `pr_revision`, and each diff line displays exact old and new 1-based line numbers (`-` for the absent side) derived from each `@@ -old,count +new,count @@` hunk header.

#### Scenario: Bound full serialized JSON length, split oversized lines losslessly, and reject revision drift

- **WHEN** formatted diffs—including quote-heavy diffs that expand under JSON escaping or a single diff line exceeding `max_chars`—require multiple pages
- **THEN** every serialized JSON tool response (including metadata and `next_cursor`) stays at or below `max_chars` (`<= 15,000 < 16,000` characters so `next_cursor` remains inline without file eviction), and intra-line `char_offset` cursor slicing reconstructs every character of oversized lines without omission or duplication
- **AND** any PR SHA change (between metadata and single-page `/files`, or between cursor pages) returns `isError: true` (`error_code: "pr_revision_changed"`, `action: "restart_from_page_1"`), changed filters with a cursor return `error_code: "cursor_mismatch"`, and truncated `/files` scans set `upstream_truncated: true` and `coverage_complete: false`.

#### Scenario: Report binary and patchless files explicitly

- **WHEN** a matched file in the PR is binary or omits `patch` in the GitHub REST response
- **THEN** `get_pr_diff` emits an explicit per-file notice directing the caller to `read_repo_file` with `base_sha` or `head_sha` rather than silently omitting the file or failing the call.

### Requirement: Read line-sliced repository files with PAT-isolated caching and pinned-blob continuation

The `read_repo_file` tool SHALL fetch UTF-8 files at `ref` via `application/vnd.github.object+json` (falling back to Git Blobs for >1 MiB files up to `max_file_bytes`), cache decoded lines and `blob_sha` in a bounded in-memory LRU and TTL cache partitioned by `sha256(PAT)`, and return 1-based line slices bounded by serialized JSON `max_chars` (`<= 15,000`) with `blob_sha`-pinned intra-line cursor continuation.

#### Scenario: Cache inline and large files, slice single-line files, and enforce pinned blob continuity

- **WHEN** a caller reads consecutive slices of a `<= 1 MiB` file, a `1.5 MiB` text file (`<= max_file_bytes`), and a `30,000`-character single-line source file using the same PAT within the cache TTL
- **THEN** cold reads issue 1 upstream `GET` for `<= 1 MiB` files and 2 upstream `GET`s (`contents` object metadata + `git/blobs/{sha}`) for `1.5 MiB` files, warm cache hits issue 0 upstream `GET`s (`cache_hit: true`), and every serialized JSON page for the `30,000`-character single-line file stays within `max_chars` (`< 16,000`) and reconstructs the entire line via `next_cursor`
- **AND** `next_cursor` pins the initial `blob_sha`: while the cache still holds that `blob_sha` (even if a mutable branch moved upstream during TTL), continuation serves that pinned `blob_sha` with 0 upstream `GET`s; if the entry was evicted/expired and either repopulated in cache by another request or re-fetched with a different `blob_sha`, continuation fails with `isError: true` (`error_code: "file_revision_changed"`, `action: "restart_from_page_1"`, `current_revision`) rather than splicing two file versions.

#### Scenario: Isolate file cache entries across different PATs

- **WHEN** caller A caches a private repository file using `PAT_A` and caller B requests the same `(owner, repo, path, ref)` using `PAT_B` which lacks repository access
- **THEN** caller B misses caller A's cache entry, triggers a fresh upstream GitHub request using `PAT_B`, and receives the upstream `403` or `404` structured error without seeing caller A's cached content.

#### Scenario: Handle empty files, out-of-range lines, directories, and binary or oversized files

- **WHEN** a caller reads a `0`-byte file or passes `end_line > total_lines` or `start_line > total_lines` on a valid text file, OR passes `start_line < 1`, `start_line > end_line`, a directory/submodule path, a missing path, a binary file, or a file exceeding `max_file_bytes`
- **THEN** `0`-byte files and `start_line > total_lines` return a non-error empty slice reporting `total_lines` (and `end_line > total_lines` clamps to `total_lines`), whereas invalid bounds, directories/submodules, missing paths, binary files, and oversized files return structured `isError: true` responses.

### Requirement: List filtered repository file trees with snapshot-bound cursor pagination

The `list_repo_tree` tool SHALL resolve `ref` (commit SHAs, tags, and slash-containing branch names) to its Git `resolved_tree_sha`, filter entries by `path_prefix`, `max_depth`, and `languages`, verify snapshot continuity across cursor pages, keep serialized JSON output within `max_chars` (`<= 15,000`), and report `upstream_truncated` and `coverage_complete`.

#### Scenario: Filter repository tree and reject mid-pagination branch mutations

- **WHEN** a caller paginates `list_repo_tree` on `ref="feature/review"` with `path_prefix`, `max_depth`, and `languages` filters, and in a separate run mutates branch `feature/review` (changing its tree SHA, such as deleting an already-listed file) before requesting `next_cursor`
- **THEN** unchanged-branch pages return deterministic sorted entries with `resolved_tree_sha`, `upstream_truncated: false`, and `coverage_complete: true`, whereas continuation after the branch mutation fails with `isError: true` (`error_code: "tree_revision_changed"`, `action: "restart_from_page_1"`, `current_revision`) rather than skipping entries.

#### Scenario: Surface GitHub tree truncation and paginate within serialized budget

- **WHEN** a repository tree contains more matched entries than fit in `limit` or `max_chars`, or GitHub reports `truncated: true` on the recursive tree response
- **THEN** `list_repo_tree` paginates matched entries via `next_cursor` within `< 16,000` serialized characters and sets `upstream_truncated: true` and `coverage_complete: false` whenever GitHub truncated the recursive tree.

### Requirement: Retrieve pull request comments with stable scans and lossless hunk-and-body slicing

The `get_pr_comments` tool SHALL retrieve pull request conversation and inline review comments, verify unfiltered comment stability across multi-page upstream reads and cursor continuations, filter by `kind` (`all`, `issue`, `review`) and `path_prefixes`, paginate losslessly within serialized JSON `max_chars` (`<= 15,000`) across both `diff_hunk` and `body`, and report `scan_limit_reached` and `coverage_complete`.

#### Scenario: Slice oversized inline diff hunks and comment bodies losslessly and detect intra-call shifts

- **WHEN** a caller invokes `get_pr_comments` on a PR containing issue comments, an inline review comment with a short `body` and an oversized quote-dense `diff_hunk` followed by trailing comments, and an oversized comment `body`
- **THEN** comments are ordered chronologically (`created_at`, tie-broken by ID), every serialized JSON page stays `<= max_chars` (`< 16,000` characters), two-stage `(hunk_char_offset, body_char_offset)` cursor slicing delivers both oversized `diff_hunk` and `body` fields losslessly without stalling before trailing comments, and any comment mutation either across multi-page upstream fetches within a single call (such as deleting an item on page 1 before reading page 2) or between cursor calls returns `isError: true` (`error_code: "comments_changed"`, `action: "restart_from_page_1"`).

#### Scenario: Filter inline review comments, reject contradictory filters, and flag 30-page scan caps

- **WHEN** a caller filters with `path_prefixes=["src/"]`, passes contradictory `kind="issue"` with non-empty `path_prefixes`, or queries a PR whose comments extend past the 30-page scan cap (`Link: rel="next"` on page 30)
- **THEN** `path_prefixes` returns matching inline review comments via `next_cursor`, `kind="issue"` with `path_prefixes` returns `isError: true` (`error_code: "invalid_argument"`), and hitting the 30-page cap sets `scan_limit_reached: true` and `coverage_complete: false`.

### Requirement: Retrieve pull request commits with revision-bound cursors and 250-commit truncation flags

The `get_pr_commits` tool SHALL retrieve pull request commits via `pr_revision`-bound cursor pagination (re-verifying PR SHAs before and after `/commits` fetches), keep serialized JSON output within `max_chars` (`<= 15,000`), and report `upstream_truncated` and `coverage_complete` against `total_pr_commits`.

#### Scenario: Paginate PR commits consistently and reject mid-pagination force-pushes

- **WHEN** a caller paginates a 5-commit pull request (`per_page=2`) via `next_cursor` to completion, and in a separate run force-pushes a replacement 5-commit history between page 1 and page 2
- **THEN** unchanged-PR pages deliver all 5 commits in order (`total_pr_commits: 5`, `upstream_truncated: false`, `coverage_complete: true`), whereas page 2 after the force-push returns `isError: true` (`error_code: "pr_revision_changed"`, `action: "restart_from_page_1"`) instead of splicing commits from two revisions.

#### Scenario: Surface GitHub's 250-commit ceiling on large pull requests

- **WHEN** a caller invokes `get_pr_commits` on a pull request with `total_pr_commits > 250` (such as 251 commits where GitHub stops `/pulls/{pull_number}/commits` at 250 without a `next` link)
- **THEN** `get_pr_commits` sets `total_pr_commits: 251`, `upstream_truncated: true`, and `coverage_complete: false` so callers know commits beyond 250 were omitted by GitHub.
