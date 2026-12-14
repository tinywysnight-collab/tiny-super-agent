# Design

## Context

See `proposal.md` for motivation and capability scope, and `specs/github-review-mcp/spec.md` for the behavioral contract.

AgentOS Slim's remote MCP pipeline (`src/agentos/mcp_connections.py` and `src/agentos/deep_graph.py`) and `FastMCP` 1.30+ have five concrete behaviors that shape this standalone server's wire design:
1. AgentOS sends `Authorization: Bearer <token>` on every Streamable HTTP request (`workspace_bearer` and personal `bearer`), classifies HTTP `401` as an authentication error (`mcp_shared_auth_failed` or `mcp_connection_required`), and classifies tool errors containing `"forbidden"` / `"resource not accessible"` as `403 mcp_access_denied`.
2. AgentOS mounts deferred MCP tool discovery only when an Agent selects `>= 8` MCP tools (`LAZY_MCP_THRESHOLD = 8`).
3. When a tool returns `structuredContent`, `deep_graph.py` serializes `ToolMessage.content = json.dumps(structuredContent, ensure_ascii=False)` onto a **single JSON line**, and `MeteredFilesystemMiddleware` evicts any `ToolMessage` exceeding `TOOL_RESULT_EVICT_TOKENS = 4000` (`16,000` characters) to `/large_tool_results/<id>` where line-based `read_file(offset=...)` cannot paginate a 1-line JSON string—hiding tail text and `next_cursor` if `len(json.dumps(result)) >= 16,000`.
4. `FastMCP` 1.30+ registers `self._mcp_server.call_tool(validate_input=False)(self.call_tool)` using generated Pydantic models with `extra="ignore"`. By default, undeclared arguments such as `page=2` are silently discarded (returning page 1 instead of failing), and missing/mistyped arguments raise `ToolError` before entering the tool function, producing `CallToolResult(isError=True, structuredContent=None)` without structured error fields.
5. `FastMCP(stateless_http=True)` tears down internal MCP sessions after every HTTP request while `streamable_http_app()` binds Starlette's lifespan to `session_manager.run()`.

## Goals / Non-Goals

**Goals:**
- Keep `mcp-servers/github-custom-mcp/` completely standalone (`pyproject.toml`, `uv.lock`, `src/github_custom_mcp/`, `tests/mock_github.py`, `tests/`, `README.md`, zero `agentos` imports).
- Run as a stateless Streamable HTTP MCP server (`POST /mcp`, plus unauthenticated `GET /healthz`) forwarding per-request `Authorization: Bearer <PAT>` exclusively on same-origin GitHub REST `GET` requests.
- Subclass `FastMCP` (`ReviewFastMCP`) to set `inputSchema.additionalProperties = False` on all 6 read-only tools (`get_pr_overview`, `get_pr_diff`, `read_repo_file`, `list_repo_tree`, `get_pr_comments`, `get_pr_commits`), intercept raw `tools/call` arguments before Pydantic stripping/coercion, and return explicit `CallToolResult` envelopes (carrying both `structuredContent` and `content`) on every success and error path.
- Bound **every** tool response's **complete serialized JSON length** (`len(json.dumps(payload, ensure_ascii=False))`) to `max_chars` (default `12,000`, clamped to `[1,000, 15,000] < 16,000`), reserving metadata and `next_cursor` overhead upfront.
- Guarantee **snapshot and filter continuity** across multi-page reads and within multi-request upstream scans (including single-page PR `/files` and `/commits` races, intra-call multi-page comment shifts, mutable branch trees, `blob_sha`-pinned cached file continuations, and altered filter arguments), lossless intra-item slicing (including two-stage `(hunk_char_offset, body_char_offset)` slicing on inline review comments), explicit scan-completeness flags, and PAT-isolated in-memory file caching.

**Non-Goals:**
- Any GitHub write/mutation tools, OAuth flows, server-side secret persistence, local `git clone`, or external cache daemons.
- Modifying `src/agentos/` in this change (two Slim client integration items are tracked separately as external prerequisites for `GRM-10`; see Risks).

## Decisions

### 1. Standalone Package Structure and Outer ASGI Lifespan (`mcp-servers/github-custom-mcp/`)

**Choice:** Implement an independent Python `>=3.12` package under `mcp-servers/github-custom-mcp/` (`hatchling`, `mcp>=1.22,<2`, `httpx>=0.28,<1`, `uvicorn>=0.34,<1`).

Module layout under `mcp-servers/github-custom-mcp/src/github_custom_mcp/`:
- `config.py`: `ServerConfig` parsed from environment variables (`GITHUB_API_BASE`, `GITHUB_REVIEW_MCP_HOST`, `GITHUB_REVIEW_MCP_PORT`, `GITHUB_REVIEW_MCP_TIMEOUT`, `GITHUB_REVIEW_MCP_CACHE_MAX_ENTRIES`, `GITHUB_REVIEW_MCP_CACHE_MAX_BYTES`, `GITHUB_REVIEW_MCP_CACHE_TTL_SECONDS`, `GITHUB_REVIEW_MCP_MAX_FILE_BYTES`, `GITHUB_REVIEW_MCP_MAX_SCAN_PAGES`) and CLI flags.
- `auth.py`: Per-request `ContextVar[AuthContext]` (`token`, `token_digest`, `upstream_unauthorized`), Bearer parser, and outer ASGI app managing process lifespan, `/healthz`, and HTTP `401` enforcement/promotion.
- `errors.py`: Structured `CallToolResult` error builder (`error_code`, `message`, `retryable`, `action`, `retry_after_seconds`, `rate_limit_reset`, `current_revision`).
- `cursors.py`: Base64url JSON cursor codec binding `(tool, target_key, revision, filter_hash, position)` and serialized-JSON budget helper guaranteeing `len(json.dumps(payload, ensure_ascii=False)) <= max_chars <= 15000`.
- `cache.py`: Bounded in-memory LRU + TTL `FileCache` storing `(lines, byte_size, blob_sha)` partitioned by `(token_digest, api_base, owner, repo, ref, path)`.
- `filters.py`: Path normalization, directory-boundary prefix matching, and filename/extension language detection with alias normalization.
- `diff_format.py`: Unified diff hunk parser, `[old:new]` line-number formatter, and lossless intra-line `char_offset` slicer.
- `github_client.py`: Async `httpx.AsyncClient` REST wrapper (`GET`-only, per-request `Authorization` and `Accept`, same-origin-only redirects, `Link` pagination).
- `server.py`: `ReviewFastMCP(FastMCP)` (`host=config.host`, `port=config.port`, `stateless_http=True`, `json_response=True`, `streamable_http_path="/mcp"`) with raw-argument interception and the 6 `@mcp.tool(..., structured_output=False)` implementations.
- `cli.py`: `github-custom-mcp` console entrypoint running `uvicorn`.

**Outer ASGI lifespan:** The outer ASGI app's lifespan owns the process-wide `httpx.AsyncClient` and `FileCache` while entering `inner.router.lifespan_context(inner)` so connection pooling and cached file blobs persist across requests.

### 2. Stateless HTTP `401`, Raw `tools/call` Interception, and Structured Errors (`auth.py`, `errors.py`, `server.py`)

**Choice:**
- `GET /healthz` returns `200 {"status": "ok"}` without auth.
- `POST /mcp` requires a non-empty `Authorization: Bearer <PAT>`. Missing/blank/non-Bearer headers immediately return HTTP `401` (`WWW-Authenticate: Bearer`) with zero upstream requests. `initialize` and `tools/list` validate Bearer presence locally without probing GitHub.
- When GitHub rejects a tool call's PAT with HTTP `401`, `github_client.py` sets `auth_ctx.upstream_unauthorized = True` and `auth.py`'s ASGI `send` wrapper replaces FastMCP's buffered `200` JSON-RPC response with HTTP `401` (`WWW-Authenticate: Bearer`).
- **`ReviewFastMCP` raw argument interception:**
  - Override `list_tools()` so every published tool sets `inputSchema["additionalProperties"] = False`.
  - Override `call_tool(self, name: str, arguments: dict[str, Any])`:
    1. Look up `tool = self._tool_manager.get_tool(name)`. Reject unknown tool names or non-dict `arguments` with structured `invalid_argument` (`0` upstream requests).
    2. Inspect raw `arguments.keys()` **before** Pydantic runs: if `set(arguments) - set(tool.fn_metadata.arg_model.model_fields)` is non-empty (catching legacy/undeclared arguments such as `page=2` or `offset=10`), immediately return `CallToolResult(isError=True, structuredContent={"error_code": "invalid_argument", "action": "fix_arguments", "retryable": False, ...})` with `0` upstream requests instead of letting Pydantic drop `page=2` and silently return page 1.
    3. Validate raw arguments strictly via `tool.fn_metadata.arg_model.model_validate(arguments, strict=True)` **before** calling `super().call_tool(name, arguments)`, and catch `ValidationError` and `ToolError` (preventing non-strict Pydantic coercion such as `"pull_number": true` → `1` or `"pull_number": "42"` → `42`, as well as missing fields or `"pull_number": "xyz"`), converting them into the exact same structured `CallToolResult(isError=True)` with `0` upstream requests.
- Every non-`401` tool failure returns `CallToolResult(isError=True, structuredContent=err_dict, content=[TextContent(type="text", text=summary)])`:
  - `error_code`: `"forbidden"` | `"rate_limited"` | `"not_found"` | `"pr_revision_changed"` | `"tree_revision_changed"` | `"file_revision_changed"` | `"comments_changed"` | `"cursor_mismatch"` | `"invalid_argument"` | `"unsupported_file"` | `"file_too_large"` | `"redirect_blocked"` | `"upstream_error"`
  - `action`: `"wait_and_retry"` | `"restart_from_page_1"` | `"fix_arguments"` | `"check_permissions_or_target"`
  - `retryable`: `bool`, plus `retry_after_seconds: int | None`, `rate_limit_reset: str | None`, `current_revision: str | None`.
  - `"forbidden"` errors retain `"Forbidden: resource not accessible with the current token"` in `message` / `content[0].text`.

### 3. Same-Origin-Only Redirects and `Accept` Media Types (`github_client.py`)

**Choice:**
- Inject `Authorization: Bearer <token>` and `Accept` (`application/vnd.github+json` by default; `application/vnd.github.object+json` for `GET /repos/{owner}/{repo}/contents/{path}`) per request—never on shared client defaults.
- Set `follow_redirects=False` and follow `301`/`302`/`307`/`308` (max 3 hops) **only** when `(target.scheme, target.netloc) == (api_base.scheme, api_base.netloc)`; reject cross-origin redirects with `error_code="redirect_blocked"` without sending `Authorization`.

### 4. Total Serialized JSON Budget (`<= 15,000 < 16,000` Chars) Across All Six Tools

**Choice:**
- Clamp `max_chars` to `[1000, 15000]` (default `12000`) and enforce `len(json.dumps(payload, ensure_ascii=False)) <= max_chars <= 15000` across all 6 tools (accounting for JSON escaping of `"` / `\` / `\n`, envelope metadata, and `next_cursor` length).
- Because `len(serialized) <= 15,000 < 16,000`, AgentOS Slim's `MeteredFilesystemMiddleware` (`TOOL_RESULT_EVICT_TOKENS = 4000` → `16,000` chars) never evicts any tool result into a 1-line JSON file.
- If a caller sets `max_chars` so small that even fixed item metadata plus a 1-character slice cannot serialize within `max_chars` (for instance, an extreme path length at `max_chars=1000`), return a structured `error_code="invalid_argument"` (`action="fix_arguments"`) instructing a larger `max_chars` rather than overflowing or stalling.

### 5. Snapshot Consistency, Pinned-Blob Cache Semantics, Two-Stage Comment Slicing, and Completeness Flags

**Choice:**
- **Cursor-only continuation (`cursors.py`)**:
  - Every continuation call across all 6 tools MUST pass `cursor` (`next_cursor`), encoding `{"v": 1, "tool": tool_name, "target": target_key, "rev": snapshot_revision, "fh": filter_hash, ...position}`.
  - Bare `expected_pr_revision` is valid only to check an initial `cursor=None` request (or when equal to `cursor.rev`). Changing any target or filter argument while reusing `cursor` returns `error_code="cursor_mismatch"`, `action="restart_from_page_1"`; malformed cursors return `error_code="invalid_argument"`; undeclared `page` parameters are rejected by `ReviewFastMCP.call_tool`.
- **Unconditional pre/post SHA verification on PR tools (`get_pr_overview`, `get_pr_diff`, `get_pr_commits`)**:
  - Fetch `GET /repos/{owner}/{repo}/pulls/{pull_number}` (`rev_before`), verify against `cursor.rev` / `expected_pr_revision`, fetch `/files` or `/commits` (even when just 1 page), then **unconditionally** re-fetch `GET /repos/{owner}/{repo}/pulls/{pull_number}` (`rev_after`). Any `rev_after != rev_before` returns `error_code="pr_revision_changed"`, `action="restart_from_page_1"`, `current_revision=rev_after`.
- **Snapshot consistency on `list_repo_tree`**:
  - Resolve `ref` to `resolved_tree_sha` (`GET /commits/{ref}` → `commit.tree.sha`, falling back to `GET /git/trees/{ref}` only for raw non-commit 40-hex tree SHAs). Return `resolved_tree_sha` and bind `(ref, resolved_tree_sha, filter_hash, offset)` in `next_cursor`; on continuation, re-resolve `ref` and fail with `error_code="tree_revision_changed"`, `current_revision=current_tree_sha` if `ref` moved.
- **Pinned-blob cache semantics on `read_repo_file` (`cache.py`, `server.py`)**:
  - Cold read fetches `GET /contents/{path}?ref={ref}` with `Accept: application/vnd.github.object+json` (**1** `GET` for `<= 1 MiB` including `0`-byte files; **2** `GET`s via `/git/blobs/{sha}` for `1 MiB < size <= max_file_bytes`), caching `(lines, byte_size, blob_sha)` under `(token_digest, api_base, owner.lower(), repo.lower(), ref, normalized_path)`.
  - Page 1 pins `cursor.rev = entry.blob_sha` in `next_cursor` (alongside `(end_line, line_no, char_offset)`).
  - On `cursor` continuation, `read_repo_file` checks `FileCache` first (**0** upstream `GET`s on a cache hit; upstream fetch only on cache miss/expiry) and **always compares `entry.blob_sha == cursor.rev` regardless of whether `entry` came from `FileCache` or a fresh upstream fetch**:
    - While `FileCache` still holds the original `blob_sha` A, continuation serves A coherently with **0** upstream `GET`s even if a mutable branch moved upstream during the cache TTL.
    - If `entry.blob_sha != cursor.rev` (whether re-fetched after TTL expiry/eviction OR repopulated into `FileCache` under the same `(PAT, ref, path)` key by another request after eviction), `read_repo_file` immediately returns `error_code="file_revision_changed"`, `action="restart_from_page_1"`, `current_revision=entry.blob_sha`—never splicing two blobs together.
- **Intra-call multi-page stability & two-stage `(hunk_char_offset, body_char_offset)` slicing on `get_pr_comments`**:
  - **Intra-call stability check:** For each active feed (`issue` and/or `review`), fetch pages (`per_page=100`, up to `config.max_scan_pages = 30`). Whenever a feed required `>= 2` upstream pages (`pages_fetched >= 2`), record the **unfiltered** ordered sequence `[(item["id"], item["updated_at"]), ...]` and `last_page_had_next`, then re-fetch pages `1..pages_fetched` of that feed before trusting the scan. If the unfiltered `(id, updated_at)` list or `last_page_had_next` differs (catching front-page deletions that shift item #101 onto page 1 mid-scan!), fail immediately with `error_code="comments_changed"`, `action="restart_from_page_1"`, `retryable=True`. Compute `comments_snapshot` over the **unfiltered** scanned `[(kind, id, updated_at), ...]` sequence + truncation flags and bind it into `next_cursor` so cross-call continuations verify the exact same snapshot.
  - **Two-stage `(comment_index, hunk_char_offset, body_char_offset)` lossless slicing:** Inline review comments carry both `diff_hunk` and `body`, either of which can exceed `max_chars` (or expand past `15,000` under JSON quote escaping). When a comment does not fit whole on a fresh page:
    1. While `hunk_char_offset < len(diff_hunk)`: binary-search the largest slice `diff_hunk[hunk_char_offset : hunk_char_offset + k]` (`k >= 1`) that fits within serialized `max_chars` with `body=""`, emit slice coordinates (`hunk_char_offset`, `hunk_char_end`, `hunk_total_chars`, `body_char_offset=0`, `body_char_end=0`, `body_total_chars=len(body)`), and advance `next_cursor` to `(comment_index, hunk_char_offset + k, 0)` (or `(comment_index + 1, 0, 0)` if `hunk_char_offset + k == len(diff_hunk)` and `len(body) == 0`).
    2. Once `hunk_char_offset == len(diff_hunk)`: set `diff_hunk=""` (`hunk_char_offset=len(diff_hunk)`, `hunk_char_end=len(diff_hunk)`, `hunk_total_chars=len(diff_hunk)` so already-delivered giant hunks are not repeated) and binary-search the largest slice `body[body_char_offset : body_char_offset + m]` (`m >= 1`) fitting serialized `max_chars`, advancing to `(comment_index, len(diff_hunk), body_char_offset + m)` or `(comment_index + 1, 0, 0)` when `body_char_offset + m == len(body)`.
- **Uniform scan-completeness reporting**:
  - `get_pr_overview` & `get_pr_diff`: `upstream_truncated = (scanned_files < total_pr_files) or last_page_had_next`, `coverage_complete = not upstream_truncated`.
  - `get_pr_commits`: `upstream_truncated = total_pr_commits > 250`, `coverage_complete = not upstream_truncated`.
  - `get_pr_comments`: `scan_limit_reached = any_feed_had_next_at_max_scan_pages`, `coverage_complete = not scan_limit_reached`; `kind="issue"` + non-empty `path_prefixes` returns `error_code="invalid_argument"`.
  - `list_repo_tree`: `upstream_truncated = bool(tree_payload.get("truncated"))`, `coverage_complete = not upstream_truncated`.

## Risks / Trade-offs

- **[External Integration Dependencies for `GRM-10` in AgentOS Slim]**:
  1. **`RunSessions` mid-call HTTP `401` propagation** (`src/agentos/mcp_connections.py:126-137, 207-215`): Propagating background session-owner `HTTPStatusError(401)` exceptions to awaiting `call_tool` callers without waiting 30s for `RPC_TIMEOUT`.
  2. **Selective forwarding of recoverable MCP structured error fields** (`src/agentos/mcp_connections.py:627-642` & `src/agentos/deep_execution.py:439-450`): Forwarding safe `CallToolResult.structuredContent` error fields (`error_code`, `action`, `retry_after_seconds`, `rate_limit_reset`, `current_revision`, `message`) into `RecoverableToolError.payload()`.
  - **Mitigation:** Tracked separately in AgentOS Slim so `mcp-servers/github-custom-mcp/` remains 100% standalone; verified directly at the MCP wire level in `GRM-02`–`GRM-09` and end-to-end in `GRM-10`.
- **[Trade-off] Re-verifying multi-page comment feeds (`pages_fetched >= 2`) doubles upstream comment GETs only on PRs with `> 100` comments** → **Mitigation:** Single-page PRs (`<= 100` comments per feed, the common case) require 0 extra comment GETs because 1 HTTP page is atomic, while `> 100`-comment PRs gain strict protection against silent page-shift omissions.

## Migration Plan

1. Create standalone package files under `mcp-servers/github-custom-mcp/` (including `tests/mock_github.py`) and lock dependencies via `uv lock`.
2. Run standalone quality gates (`uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/`, `uv run pytest tests/ --cov=src/github_custom_mcp --cov-report=term-missing`, `uv build`) inside `mcp-servers/github-custom-mcp/`.
3. Run manual cases `GRM-01`–`GRM-09` against `tests.mock_github` and `GRM-10` against AgentOS (with the two tracked Slim prerequisites).
4. Rollback requires only removing the MCP server registration in AgentOS and stopping `github-custom-mcp`.
