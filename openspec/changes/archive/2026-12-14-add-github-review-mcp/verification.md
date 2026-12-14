# Verification — add-github-review-mcp

## 2026-12-14 — pass (verified after `mcpreview.md` post-implementation fixes)

Using change: `add-github-review-mcp` (override with `openspec-verify-change <other>`).

Verified against the repository checkout (`codex/redesign-built-in-agent-harness`, `9fdecfa`) and the standalone package under `mcp-servers/github-custom-mcp/`. The schema is `spec-driven`. All 13 tracked tasks (`1.1`–`5.2`) and all four planning artifacts (`proposal.md`, `specs/github-review-mcp/spec.md`, `design.md`, `tasks.md`) plus the manual casebook (`testcases.md`) are complete. All 7 ADDED requirements (0 MODIFIED, 0 REMOVED, 0 RENAMED) and all 17 scenarios are implemented, mapped to concrete code locations, and covered across 45 automated unit/protocol/E2E tests (92% statement coverage), live Uvicorn TCP E2E execution, a live multi-process `GRM-01`–`GRM-10` acceptance run (including AgentOS Slim `f61f1f1` API/unpooled verification), and independent re-verification of all 4 `mcpreview.md` implementation review fixes. Zero critical issues and zero warnings remain.

### Summary

| Dimension | Status |
| --- | --- |
| Completeness | 13/13 tasks complete, 7/7 ADDED reqs implemented (0 MODIFIED, 0 REMOVED, 0 RENAMED) |
| Correctness | 7/7 reqs and 17/17 scenarios covered (45 pytest, 92% coverage; live TCP Uvicorn E2E; live multi-process `GRM-01`–`GRM-10`) |
| Coherence | Design decisions followed (100% standalone package with 0 `src/agentos/` imports/edits, outer ASGI lifespan + `ReviewFastMCP` raw strict validation bypassing `pre_parse_json`, centralized serialized JSON `<= 15,000 < 16,000` budget across success & error responses, Git-aligned LF splitting, content-digest comment snapshots, PAT-isolated pinned-blob LRU+TTL cache) |

### Requirement Implementation Mapping

| Capability | Requirement | Delta | Implementation Evidence |
| --- | --- | --- | --- |
| `github-review-mcp` | Serve read-only tools over stateless Streamable HTTP with PAT passthrough | ADDED | `mcp-servers/github-custom-mcp/src/github_custom_mcp/auth.py:1-180`, `errors.py:1-145`, `github_client.py:1-348`, `server.py:85-160`, `config.py:1-140`, `cli.py:1-20` |
| `github-review-mcp` | Retrieve pull request overview with cursor-bound revision consistency and truncation flags | ADDED | `mcp-servers/github-custom-mcp/src/github_custom_mcp/server.py:210-275`, `server.py:425-605`, `filters.py:1-140`, `cursors.py:1-148` |
| `github-review-mcp` | Return line-numbered, serialized-budgeted, lossless pull request diffs | ADDED | `mcp-servers/github-custom-mcp/src/github_custom_mcp/server.py:610-765`, `diff_format.py:1-230`, `cursors.py:105-148` |
| `github-review-mcp` | Read line-sliced repository files with PAT-isolated caching and pinned-blob continuation | ADDED | `mcp-servers/github-custom-mcp/src/github_custom_mcp/server.py:320-326`, `server.py:770-1120`, `cache.py:1-100`, `cursors.py:105-148` |
| `github-review-mcp` | List filtered repository file trees with snapshot-bound cursor pagination | ADDED | `mcp-servers/github-custom-mcp/src/github_custom_mcp/server.py:1125-1330`, `filters.py:1-140`, `cursors.py:13-95` |
| `github-review-mcp` | Retrieve pull request comments with stable scans and lossless hunk-and-body slicing | ADDED | `mcp-servers/github-custom-mcp/src/github_custom_mcp/server.py:328-385`, `server.py:1335-1660`, `cursors.py:105-148` |
| `github-review-mcp` | Retrieve pull request commits with revision-bound cursors and 250-commit truncation flags | ADDED | `mcp-servers/github-custom-mcp/src/github_custom_mcp/server.py:1665-1855`, `cursors.py:13-95` |

### Manual Casebook Execution and Coverage (`GRM-01` through `GRM-10`)

Executed live subprocesses of `python -m tests.mock_github` and `github-custom-mcp --cache-max-entries 2` over loopback TCP alongside an isolated temporary SQLite AgentOS Slim instance (commit `f61f1f1`), plus all 45 automated tests.

| Case ID | Scope | Observed Results & Evidence | Outcome |
| --- | --- | --- | --- |
| `GRM-01` | Unauthenticated `GET /healthz`; zero-upstream `initialize` + `tools/list` returning 6 read-only tools with `additionalProperties: false` | `/healthz` returned HTTP `200` (`{"status": "ok"}`); `instructions` = `452` chars (`< 600`); 6 tools (`get_pr_overview`, `get_pr_diff`, `read_repo_file`, `list_repo_tree`, `get_pr_comments`, `get_pr_commits`) all verified `readOnlyHint=true`, `destructiveHint=false`, `idempotentHint=true`, `openWorldHint=true`, `additionalProperties=false`; upstream calls = `0`. Automated: `tests/test_pr_tools.py`, `tests/test_e2e_streamable_http.py`. | Pass (live multi-process & automated) |
| `GRM-02` | Missing/blank Bearer `401`, post-`initialize` tool-call GitHub `401` promotion, same-origin `301` vs cross-origin `302` block, zero PAT leakage | Missing and raw `Authorization: Bearer    ` returned HTTP `401` (`WWW-Authenticate: Bearer`) with `0` upstream calls; `PAT_BAD` `initialize` `200` -> `tools/call` HTTP `401`; `old-payments` followed `301` to PR `#42`; `evil-redirect` returned `redirect_blocked`; `0` raw PAT strings in HTTP responses or live server logs. Automated: `tests/test_auth.py`, `tests/test_github_client.py`, `tests/test_e2e_streamable_http.py`. | Pass (live multi-process & automated) |
| `GRM-03` | Strict raw argument validation (missing field, string `"xyz"`, boolean `true` with 0 upstream calls), `403` forbidden, `403`/`429` rate limit, `404` not found, bounded error JSON | Calls 0a/0b/0c returned structured `invalid_argument` with `0` upstream requests; `PAT_B` returned `forbidden` (`"Forbidden: resource not accessible"`); `throttled` returned `rate_limited` (`retry_after_seconds: 20`, non-null `rate_limit_reset`); `#9999` returned `not_found`; follow-up succeeded. Automated: `tests/test_pr_tools.py`, `tests/test_review_regressions.py`. | Pass (live multi-process & automated) |
| `GRM-04` | Filtered PR overview, cursor pagination across 6 files, single-page `/files` race, mid-page push, changed filter, malformed cursor, undeclared `page=2` (0 upstream calls), PR `#3001` truncation | Filtered match returned `["src/billing/calc.py", "src/billing/quotes_heavy.py"]` (`< 16,000` chars); 3 cursor pages enumerated all 6 files; races returned `pr_revision_changed`; filter change returned `cursor_mismatch`; malformed cursor and `page=2` returned `invalid_argument` (`0` upstream calls on `page=2`); PR `#3001` returned `total_pr_files: 3001, scanned_files: 3000, upstream_truncated: true, coverage_complete: false`. Automated: `tests/test_pr_tools.py`, `tests/test_review_regressions.py`. | Pass (live multi-process & automated) |
| `GRM-05` | Quote-dense diff serialized `< 16,000` budget, `2,500`-char line under `max_chars=1500` with `old:new` numbering, single-page race & filter/push checks, patchless notices, `#3001` truncation | Quote-dense pages maxed at `11,965 <= 12,000 < 16,000` chars reconstructing `QUOTE_DIFF_TAIL_552` once; `calc.py` maxed at `1,500` chars with `10:10` / `11:-` / `-:11` annotations reconstructing `TAIL_SENTINEL_END_991` once; races/mismatches returned `pr_revision_changed` / `cursor_mismatch`; patchless files emitted `read_repo_file` notices; `#3001` flagged `upstream_truncated: true, coverage_complete: false`. Automated: `tests/test_diff_format.py`, `tests/test_pr_tools.py`. | Pass (live multi-process & automated) |
| `GRM-06` | Inline (`<= 1 MiB`), large (`1.5 MiB`), `30,000`-char single-line (incl. `U+2028` / `\f` Git-aligned LF splitting), pinned-blob Mutable Branch Scenarios A & B (`--cache-max-entries 2`), `0`-byte file + 5 error cases | `calc.py` cold=`1` GET / warm=`0` GETs (`250..400` clamped to `260`, `300..350` empty); `1.5 MiB` cold=`2` GETs / warm=`0` GETs; `30,000`-char single line maxed at `12,000` chars (`1` total GET, `SINGLE_LINE_TAIL_773` intact); Scenario A served coherent `blob_calc_v1` with `0` GETs; Scenario B rejected old cursor on repopulated `blob_calc_v2` cache hit (`0` GETs) with `file_revision_changed`; `0`-byte `total_lines: 0` and 5 structured error codes verified. Automated: `tests/test_cache.py`, `tests/test_repo_tools.py`, `tests/test_review_regressions.py`. | Pass (live multi-process & automated) |
| `GRM-07` | Cross-PAT file cache isolation (`PAT_A` warms cache, `PAT_B` denied `403` misses cache) | `PAT_B` missed `PAT_A`'s cache partition, issued `1` fresh upstream GitHub request with `PAT_B`, and received `forbidden` with zero cached content leaked. Automated: `tests/test_cache.py`, `tests/test_repo_tools.py`, `tests/test_e2e_streamable_http.py`. | Pass (live multi-process & automated) |
| `GRM-08` | Filtered `list_repo_tree` on slash-containing `feature/review`, mid-pagination branch mutation, `truncated-ref`, literal `path_prefix="null"` | Resolved 40-hex `resolved_tree_sha` and paginated `["src/billing/b.py", "src/billing/c.py", "src/billing/calc.py"]`; branch mutation before page 2 returned `tree_revision_changed`; `truncated-ref` flagged `upstream_truncated: true, coverage_complete: false`. Automated: `tests/test_repo_tools.py`, `tests/test_review_regressions.py`. | Pass (live multi-process & automated) |
| `GRM-09` | `get_pr_comments` two-stage `(hunk_char_offset, body_char_offset)` slicing, PR `#102` intra-call deletion race, same-timestamp content edit detection, contradictory filter, 31-page cap; `get_pr_commits` force-push & 251-commit ceiling | Comment pages stayed `<= 12,000` and `<= 1,500` serialized chars, reconstructed `COMMENT_TAIL_882` and full `diff_hunk`, and reached `"FINAL_COMMENT_AFTER_LONG_HUNK_441"`; PR `#102` intra-call shift and same-timestamp edits returned `comments_changed`; contradictory filter returned `invalid_argument`; 31-page cap set `scan_limit_reached: true, coverage_complete: false`; 5-commit pagination, force-push (`pr_revision_changed`), and 251-commit ceiling (`250` returned, `upstream_truncated: true, coverage_complete: false`) verified. Automated: `tests/test_pr_activity_tools.py`, `tests/test_review_regressions.py`. | Pass (live multi-process & automated) |
| `GRM-10` | AgentOS Slim (`f61f1f1`) `workspace_bearer` discovery, Review Agent binding, `teammate` inline cursor reads (`< 16,000` chars), unpooled `401` checks, and `bearer` switch + `owner` personal token + **Discover tools** reactivation | **Verified**: `workspace_bearer` discovered 6 read-only tools; `teammate` (0 personal tokens) reconstructed `QUOTE_DIFF_TAIL_552` and `SINGLE_LINE_TAIL_773` with `max_slim_serialized_chars = 12,000 < 16,000` (0 `/large_tool_results/` evictions); unpooled rotated `PAT_BAD` raised `mcp_shared_auth_failed` in `53.2 ms`; switching to `bearer` deactivated tools (`0`), saving `owner` personal `PAT_A` + refresh reactivated all 6 original tool IDs, and `teammate`'s `PAT_BAD` reached `github-custom-mcp` (`request_count = 1`) raising `mcp_connection_required` in `82.2 ms`.<br>**Tracked External Slim Prerequisites (Outside Scope)**: Full pooled `RunSessions` Worker mid-session HTTP `401` propagation and model-visible forwarding of recoverable `CallToolResult.structuredContent` error fields are separately tracked AgentOS Slim enhancements in `src/agentos/mcp_connections.py` and `src/agentos/deep_execution.py`. | Pass (standalone & unpooled Slim API/invoke); 2 Worker sub-steps tracked externally in AgentOS Slim |

### Post-Review Fixes Verified (`mcpreview.md` — 4/4 Fixed & Re-verified)

1. **Git-aligned LF line splitting (`server.py:_split_git_lines`)**: Replaced `str.splitlines()` with explicit LF splitting (`removesuffix("\n")` + per-line `removesuffix("\r")`) so `U+2028` / `U+2029` / `\f` never split lines or drop characters.
2. **Content-aware comment snapshot signatures (`server.py:_comment_item_signature`)**: Shared a SHA-256 content-and-metadata digest across both `_fetch_stable_comment_feed` and cross-call `comments_snapshot` (zero extra upstream calls), catching same-timestamp `body` and `diff_hunk` edits with `comments_changed`.
3. **Bypassing MCP SDK `FuncMetadata.pre_parse_json` (`server.py:ReviewFastMCP.call_tool`)**: Invoked `tool.fn(**call_kwargs)` directly with strictly validated Pydantic model values so literal `"null"` (and `"[]"`, `"{}"`, `"true"`) are preserved as strings instead of coerced to `None`.
4. **Unified serialized length enforcement (`errors.py`, `github_client.py`, `cursors.py`, `server.py`)**: Bounded error JSON payloads (`<= 950` chars while preserving all structured fields and `content[0].text == json.dumps(structuredContent)`), truncated upstream JSON `message` and echoed `expected_pr_revision`, enforced `serialized_len <= max_chars` in `cursors.fit_text_slice` for empty lines (`start >= total`), and enforced `max_chars=budget` in `build_success_result` across every tool response path.

### Issues by Priority

- **CRITICAL**: None.
- **WARNING**: None.
- **SUGGESTION**: None.

### Integrated Check Summary and Unexecuted External Steps

- **Executed local & standalone checks**:
  - `openspec validate add-github-review-mcp --strict`: valid
  - `uv sync --directory mcp-servers/github-custom-mcp --locked --offline`: exit `0`
  - `uv run --directory mcp-servers/github-custom-mcp ruff check src/ tests/`: all checks passed
  - `uv run --directory mcp-servers/github-custom-mcp mypy --strict src/`: 0 issues across 11 source files
  - `uv run --directory mcp-servers/github-custom-mcp pytest tests/ --cov=src/github_custom_mcp --cov-report=term-missing`: 45 passed, 92% total statement coverage (`__init__.py` 100%, `auth.py` 95%, `cache.py` 96%, `cli.py` 100%, `config.py` 98%, `cursors.py` 93%, `diff_format.py` 92%, `errors.py` 94%, `filters.py` 95%, `github_client.py` 88%, `server.py` 90%)
  - Live TCP Uvicorn E2E: `uv run --directory mcp-servers/github-custom-mcp pytest tests/test_e2e_streamable_http.py -v`: 1 passed
  - `uv build --directory mcp-servers/github-custom-mcp --offline`: built `github_custom_mcp-0.1.0.tar.gz` and `github_custom_mcp-0.1.0-py3-none-any.whl`
  - CLI help & zero-`agentos`-import check: `github-custom-mcp --help` and `python -m tests.mock_github --help` verified against `README.md`; 0 imports from `agentos`
  - Live multi-process `GRM-01`–`GRM-10` acceptance runner: passed (`zero_pat_in_live_server_logs: true`)
  - Casebook parity: `cmp -s openspec/changes/add-github-review-mcp/testcases.md testcases/add-github-review-mcp.md` confirmed byte-for-byte identical
- **Unexecuted external steps**:
  - Live GitHub.com API calls against a production personal access token were not executed in this offline local verification environment (all GitHub REST contracts were exercised against the deterministic local `tests.mock_github` server).
  - Full pooled AgentOS Slim Worker execution for the two `GRM-10` external prerequisites (`RunSessions` mid-call `401` propagation and selective model-visible forwarding of recoverable MCP structured error fields) awaits those separately tracked AgentOS Slim changes in `src/agentos/`.

### Final Assessment

All checks passed. Ready for archive.
