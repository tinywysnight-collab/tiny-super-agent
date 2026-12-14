# Proposal

## Why

Code review Agents connected to the general-purpose GitHub MCP server inherit dozens of tool schemas (including write operations), duplicate long server instructions, and receive unfiltered whole-file or unnumbered diff payloads that quickly exhaust model context budgets. A dedicated, lightweight, read-only Streamable HTTP GitHub Review MCP server that forwards `Authorization: Bearer <PAT>` directly to the GitHub REST API lets administrators attach it once to AgentOS's system-level `workspace_bearer` MCP configuration for zero-setup team reuse while giving review Agents compact, line-numbered, revision-consistent, filterable evidence tools.

## What Changes

- Add a standalone, independently runnable Streamable HTTP MCP server package under `mcp-servers/github-custom-mcp/` (separate from AgentOS's API, Worker, and UI, with no runtime import of `src/agentos/`).
- Implement stateless Streamable HTTP transport (`POST /mcp`, plus unauthenticated `GET /healthz`) that reads `Authorization: Bearer <PAT>` per request, forwards it exclusively on same-origin GitHub REST `GET` calls (defaulting to `https://api.github.com`, configurable via `GITHUB_API_BASE`), never persists or logs tokens, returns HTTP `401` whenever the Bearer token is missing/blank or GitHub rejects a tool call with HTTP `401`, intercepts raw `tools/call` arguments before SDK stripping/coercion (rejecting unknown parameters such as `page=2` as well as missing/mistyped fields), and returns explicit structured error payloads (`structuredContent` + `content`) with stable `error_code`, `action`, `retry_after_seconds`, and `current_revision` fields.
- Budget every tool response against its **complete serialized JSON character length** (`default = 12,000`, hard ceiling `15,000 < 16,000` characters, reserving metadata and `next_cursor` space upfront) so responses stay inline inside AgentOS Slim without single-line JSON file eviction hiding tail markers or continuation cursors.
- Expose six focused Phase-1 read-only MCP tools—all annotated with `readOnlyHint: true`, `destructiveHint: false`, `idempotentHint: true`, `openWorldHint: true` and `"additionalProperties": false`—using snapshot- and filter-bound `cursor` pagination across all multi-page reads:
  - `get_pr_overview`: Pull request metadata (including `pr_revision = "<base_sha>:<head_sha>"`), changed file list filterable by language, path prefixes, and excluded prefixes, unconditional post-`/files` SHA re-verification (including single-page PRs), cursor-only continuation bound to `(pr_revision, filter_hash)`, and `upstream_truncated` / `coverage_complete` reporting.
  - `get_pr_diff`: Line-numbered unified diffs (`[old:new]` annotations per hunk) filterable by language, path prefixes, excluded prefixes, and explicit file paths, unconditional post-`/files` SHA re-verification, lossless serialized-budget cursor pagination with intra-line `char_offset` slicing, and explicit upstream truncation / patchless file notices.
  - `read_repo_file`: Line-sliced repository file contents at `ref` (`start_line`..`end_line`, with line numbers and lossless intra-line `char_offset` cursor continuation for oversized single-line files) using `application/vnd.github.object+json` (with Git Blob fallback for >1 MiB text files up to `max_file_bytes`), backed by a bounded in-memory LRU/TTL cache partitioned by `sha256(PAT)` where continuations pin the initial `blob_sha` (serving 0-GET cache hits coherently while rejecting any mismatched `blob_sha` on cache repopulation or re-fetch with `file_revision_changed`).
  - `list_repo_tree`: Repository file tree at `ref` (returning `resolved_tree_sha` and verifying snapshot continuity across cursor pages even on mutable slash-containing branch refs), filterable by `path_prefix`, `max_depth`, and `languages`, with `upstream_truncated` / `coverage_complete` flags.
  - `get_pr_comments`: Pull request discussion (issue) comments and inline code review comments, filterable by `kind` (`all`, `issue`, `review`) and `path_prefixes`, with intra-call multi-page stability verification on unfiltered `(id, updated_at)` sequences, lossless two-stage `(hunk_char_offset, body_char_offset)` cursor slicing for oversized `diff_hunk` and `body` fields, cross-call snapshot checks, and `scan_limit_reached` / `coverage_complete` flags.
  - `get_pr_commits`: Pull request commit list paginated via `pr_revision`-bound cursors (with unconditional pre/post-`/commits` SHA verification) and `upstream_truncated` / `coverage_complete` reporting when a PR exceeds GitHub's 250-commit REST cap.
- Provide a CLI entrypoint (`github-custom-mcp`), a deterministic mock GitHub REST fixture (`tests/mock_github.py`), standalone automated tests, and manual end-to-end acceptance cases.

## Capabilities

### New Capabilities

- `github-review-mcp`: Standalone read-only Streamable HTTP GitHub Review MCP server with per-request PAT passthrough, serialized-budget inline responses, raw-input and upstream structured error metadata, snapshot-consistent cursor pagination across PR metadata/diffs/files/trees/comments/commits, and PAT-isolated in-memory file caching.

### Modified Capabilities

<!-- None. Existing AgentOS API, Worker, UI, and http-mcp-connections requirements are unchanged. -->

## Impact

- **New standalone directory (`mcp-servers/github-custom-mcp/`)**: Independent `pyproject.toml`, Python package `src/github_custom_mcp/`, standalone `tests/` (including `mock_github.py`), and `README.md`. No changes to `src/agentos/` API, Worker, database schema, or static UI.
- **Dependencies**: Uses Python 3.12+ with `mcp>=1.22,<2`, `httpx>=0.28,<1`, `starlette` (via `mcp`), and `uvicorn>=0.34,<1`, managed independently inside `mcp-servers/github-custom-mcp/`.
- **Integration & External Prerequisites**: Registers in AgentOS under **Platform → MCP Servers** using `workspace_bearer` or personal `bearer` auth. End-to-end AgentOS Worker acceptance (`GRM-10`) depends on two separately tracked AgentOS Slim changes in `src/agentos/`: (1) `RunSessions` mid-call HTTP `401` propagation to awaiting `call_tool` callers, and (2) selective forwarding of recoverable MCP structured error fields (`error_code`, `action`, `retry_after_seconds`, `current_revision`, `message`) into model-visible `ToolMessage` payloads.
- **Documentation & Acceptance**: Adds manual acceptance casebook in `openspec/changes/add-github-review-mcp/testcases.md` (published to `testcases/add-github-review-mcp.md` after verification).
