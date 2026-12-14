# GitHub Custom Review MCP Server (`github-custom-mcp`)

Standalone, read-only Streamable HTTP Model Context Protocol (MCP) server for pull request and repository code review. It forwards each incoming request's `Authorization: Bearer <PAT>` header directly to the configured GitHub REST API (`GET` requests only), never persists or logs tokens, bounds every serialized JSON response below `16,000` characters (`default = 12,000`, ceiling `15,000`), and marks every tool with `readOnlyHint: true` and `destructiveHint: false`.

It is completely independent of AgentOS's API, Worker, database, and UI (`zero` imports from `agentos`).

## Quick Start

```zsh
uv sync --directory mcp-servers/github-custom-mcp --locked
uv run --directory mcp-servers/github-custom-mcp \
  github-custom-mcp --host 127.0.0.1 --port 8765
```

- **MCP Streamable HTTP endpoint**: `POST http://127.0.0.1:8765/mcp` (requires `Authorization: Bearer <PAT>`)
- **Health check endpoint**: `GET http://127.0.0.1:8765/healthz` (unauthenticated, returns `{"status":"ok"}`)

## CLI Flags and Environment Variables

CLI flags override environment variables when both are supplied:

| CLI Flag | Environment Variable | Default | Description |
| --- | --- | --- | --- |
| `--github-api-base` | `GITHUB_API_BASE` | `https://api.github.com` | Upstream GitHub REST API base URL (supports GitHub Enterprise `/api/v3` or local mocks) |
| `--host` | `GITHUB_REVIEW_MCP_HOST` | `127.0.0.1` | Bind host |
| `--port` | `GITHUB_REVIEW_MCP_PORT` | `8765` | Bind port (`1..65535`) |
| `--timeout` | `GITHUB_REVIEW_MCP_TIMEOUT` | `25.0` | Upstream HTTP request timeout in seconds |
| `--cache-max-entries` | `GITHUB_REVIEW_MCP_CACHE_MAX_ENTRIES` | `256` | Maximum cached files in the in-memory LRU cache |
| `--cache-max-bytes` | `GITHUB_REVIEW_MCP_CACHE_MAX_BYTES` | `33554432` | Maximum cached UTF-8 bytes (`32 MiB`) |
| `--cache-ttl-seconds` | `GITHUB_REVIEW_MCP_CACHE_TTL_SECONDS` | `300.0` | In-memory file cache TTL in seconds |
| `--max-file-bytes` | `GITHUB_REVIEW_MCP_MAX_FILE_BYTES` | `2097152` | Maximum single-file size read by `read_repo_file` (`2 MiB`) |
| `--max-scan-pages` | `GITHUB_REVIEW_MCP_MAX_SCAN_PAGES` | `30` | Maximum upstream comment pages (`100` items/page) scanned per feed |
| `--max-chars` | `GITHUB_REVIEW_MCP_MAX_CHARS` | `12000` | Default serialized JSON character budget, clamped to `[1000, 15000]` |

## Read-Only Tool Catalog (6 Tools)

Every tool publishes `annotations: {readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: true}` and `inputSchema.additionalProperties: false`. Raw `tools/call` arguments are validated with `strict=True` before SDK coercion or field stripping, rejecting undeclared fields (such as legacy `page=2`) and coercible wrong types (such as `pull_number: true`) with `0` upstream GitHub requests.

1. **`get_pr_overview`**: Pull request metadata (`base_sha`, `head_sha`, `pr_revision = "<base_sha>:<head_sha>"`), completeness flags (`coverage_complete`, `upstream_truncated`, `scanned_files`, `total_pr_files`), and changed files filterable by `languages`, `path_prefixes`, and `exclude_prefixes` with revision- and filter-bound `cursor` pagination.
2. **`get_pr_diff`**: Line-numbered unified diffs (`[old:new]` per hunk line) filterable by `files`, `languages`, `path_prefixes`, and `exclude_prefixes`, with unconditional post-`/files` SHA re-verification, lossless serialized-budget `cursor` pagination (including intra-line `char_offset` slicing for oversized lines), and explicit notices for binary/patchless files.
3. **`read_repo_file`**: 1-based inclusive line-sliced UTF-8 file reads at `ref` (`Accept: application/vnd.github.object+json` with Git Blob fallback for `1 MiB < size <= max_file_bytes`), backed by an in-memory LRU + TTL cache isolated per `sha256(PAT)` and `blob_sha`-pinned lossless single-line cursor continuation.
4. **`list_repo_tree`**: Repository file tree at `ref` (supporting commit SHAs, tags, and slash-containing branch refs via `resolved_tree_sha`), filterable by `path_prefix`, `max_depth`, and `languages`, with snapshot-bound cursor pagination and `upstream_truncated` / `coverage_complete` flags.
5. **`get_pr_comments`**: Chronologically merged PR issue comments and inline diff review comments, filterable by `kind` (`all`, `issue`, `review`) and `path_prefixes`, with intra-call multi-page stability verification, two-stage `(hunk_char_offset, body_char_offset)` lossless slicing for oversized `diff_hunk` and `body` fields, and `scan_limit_reached` / `coverage_complete` flags.
6. **`get_pr_commits`**: PR commit list paginated via `pr_revision`-bound cursors (with unconditional pre/post-`/commits` SHA verification) and explicit `upstream_truncated` / `coverage_complete` reporting against GitHub's 250-commit REST ceiling.

## Structured Error Codes

Missing/blank Bearer tokens and upstream GitHub HTTP `401` responses return **HTTP `401`** (`WWW-Authenticate: Bearer`). All other tool errors return `CallToolResult(isError=true)` carrying both JSON text in `content` and `structuredContent` with:

- `error_code`: `forbidden` | `rate_limited` | `not_found` | `pr_revision_changed` | `tree_revision_changed` | `file_revision_changed` | `comments_changed` | `cursor_mismatch` | `invalid_argument` | `unsupported_file` | `file_too_large` | `redirect_blocked` | `upstream_error`
- `action`: `wait_and_retry` | `restart_from_page_1` | `fix_arguments` | `check_permissions_or_target`
- `retryable` (`bool`), `message` (`str`), `retry_after_seconds` (`int | null`), `rate_limit_reset` (`str | null`), `current_revision` (`str | null`).

## Registering in AgentOS

1. Open **Platform → MCP Servers** as an administrator (`owner`).
2. Register `http://127.0.0.1:8765/mcp` (or your HTTPS endpoint):
   - **System-level shared PAT (recommended)**: Choose `workspace_bearer` and enter a read-only GitHub PAT. Click **Discover tools** and bind the 6 read-only tools to your Review Agent. Workspace members can immediately run PR reviews without personal GitHub setup.
   - **Personal PAT mode**: Choose `bearer`. If switching an existing server from `workspace_bearer` to `bearer`, AgentOS deactivates previously discovered tools—first save a valid personal PAT under the administrator's **Personal Settings** (`#settings`) and click **Discover tools** on **Platform → MCP Servers** to reactivate all 6 tools (or bind the newly discovered tools if registering a new server).
3. **External AgentOS Slim Prerequisites for Full Worker Integration (`GRM-10`)**:
   - AgentOS Slim's `RunSessions` (`src/agentos/mcp_connections.py`) must propagate mid-session background transport HTTP `401` exceptions to in-flight `call_tool` callers so post-`initialize` tool-call `401`s surface immediately as `mcp_shared_auth_failed` / personal reconnect rather than waiting for RPC timeout.
   - AgentOS Slim's recoverable MCP error path should selectively forward `CallToolResult.structuredContent` fields (`error_code`, `action`, `retry_after_seconds`, `current_revision`, `message`) into model-visible `ToolMessage` payloads.

## Local Mock GitHub Fixture and Quality Gates

Start the deterministic mock GitHub REST API server for manual testing:

```zsh
uv run --directory mcp-servers/github-custom-mcp \
  python -m tests.mock_github --host 127.0.0.1 --port 18080
```

Run automated checks inside `mcp-servers/github-custom-mcp/`:

```zsh
uv sync --locked
uv run ruff check src/ tests/
uv run mypy --strict src/
uv run pytest tests/ --cov=src/github_custom_mcp --cov-report=term-missing
uv build
```
