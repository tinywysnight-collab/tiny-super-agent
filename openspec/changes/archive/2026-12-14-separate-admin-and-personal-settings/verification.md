# Verification — separate-admin-and-personal-settings

## 2026-12-14 — pass (re-verified after Round-2 `adminreview.md` P2/P3 fixes)

Using change: `separate-admin-and-personal-settings` (override with `openspec-verify-change <other>`).

Verified against the isolated worktree `slim/native-deep-agent` (`.worktrees/AgentOS-slim`). The schema is `spec-driven`. All 5 tracked tasks (`1.1`, `2.1`, `2.2`, `3.1`, `4.1`) and all four planning artifacts (`proposal.md`, seven delta `specs/**/*.md`, `design.md`, and `tasks.md`) are complete. All 17 ADDED/MODIFIED requirements (4 ADDED, 13 MODIFIED) and 37 scenarios are implemented, mapped to concrete code locations, and covered across 221 automated backend tests (90% coverage), 72 Chromium Playwright UI tests, and 2 live multi-process acceptance scripts, including dedicated regression coverage for all Round-1 (5 P1 + 1 P2) and Round-2 (1 P2 + 1 P3) findings from `adminreview.md`. Zero critical issues and zero warnings remain.

### Summary

| Dimension | Status |
| --- | --- |
| Completeness | 5/5 tasks complete, 17/17 ADDED/MODIFIED reqs implemented (0 REMOVED, 0 RENAMED) |
| Correctness | 17/17 reqs and 37/37 scenarios covered (221 pytest, 90% coverage; 72 Playwright UI tests; 2 multi-process acceptance scripts) |
| Coherence | Design decisions followed (0 new tables, two-flag `admin`/`plugin_admin` boundary, single-transaction server/credential TOCTOU checks, pre-upgrade + execution-time receipt name snapshots, 409/404 OAuth state invalidation, grouped bilingual UI) |

### Requirement Implementation Mapping

| Capability | Requirement | Delta | Implementation Evidence |
| --- | --- | --- | --- |
| `workspace-access` | Separate workspace administrator authority from member read-only visibility | ADDED | `src/agentos/api.py:108-118`, `src/agentos/api.py:130-137`, `src/agentos/plugin_api.py:104-169`, `src/agentos/static/workspace.js:1382-1435` |
| `workspace-access` | Sign in and sign out | MODIFIED | `src/agentos/api.py:140-169`, `src/agentos/static/workspace.js:2260-2270` |
| `agent-configuration` | Create an executable Agent definition in the web interface | MODIFIED | `src/agentos/api.py:181-193`, `src/agentos/static/workspace.js:1425-1440` |
| `agent-configuration` | Edit an Agent's display name independently | MODIFIED | `src/agentos/api.py:195-200`, `src/agentos/store.py:1162-1204` |
| `workspace-skills` | Preview and publish text skills | MODIFIED | `src/agentos/skills.py:160-184`, `src/agentos/static/skills.js:1-15` |
| `workspace-skills` | Select skills on Agent versions | MODIFIED | `src/agentos/api.py:181-193`, `src/agentos/skills.py:134-143`, `src/agentos/static/skills.js:17-31` |
| `http-mcp-connections` | Configure system-level shared bearer MCP credentials | ADDED | `src/agentos/mcp_api.py:141-196`, `src/agentos/mcp_connections.py:475-655`, `src/agentos/deep_execution.py:58-76`, `src/agentos/store.py:2045-2080` |
| `http-mcp-connections` | Update and soft-delete MCP servers without leaking credentials or stranding waiting threads | ADDED | `src/agentos/mcp_api.py:79-139`, `src/agentos/mcp_api.py:201-394`, `src/agentos/mcp_connections.py:235-266`, `src/agentos/mcp_connections.py:390-450`, `src/agentos/mcp_connections.py:490-605`, `src/agentos/mcp_oauth.py:76-268`, `src/agentos/store.py:235-310`, `src/agentos/store.py:375-402`, `src/agentos/store.py:1552-1599`, `src/agentos/store.py:1854-1889`, `src/agentos/store.py:1949-2124` |
| `http-mcp-connections` | Register and discover remote tools | MODIFIED | `src/agentos/mcp_api.py:137-196`, `src/agentos/mcp_api.py:384-394`, `src/agentos/mcp_connections.py:539-559` |
| `http-mcp-connections` | Choose how to enter a GitHub-enabled thread | MODIFIED | `src/agentos/store.py:2045-2124`, `src/agentos/static/mcp.js:94-102`, `src/agentos/static/mcp.js:126-131`, `src/agentos/static/mcp-callback.js:1-18`, `src/agentos/static/workspace.js:2145-2155` |
| `http-mcp-connections` | Configure credentials by purpose | MODIFIED | `src/agentos/mcp_connections.py:588-598`, `src/agentos/static/mcp.js:63-92` |
| `http-mcp-connections` | Approve work requested by an external comment | MODIFIED | `src/agentos/pr_actions.py:72-135`, `src/agentos/mcp_connections.py:588-630` |
| `http-mcp-connections` | Manage connections from a responsive server list | MODIFIED | `src/agentos/static/mcp.js:15-92`, `src/agentos/static/workspace.css:908-1002` |
| `model-connections` | Manage workspace model connections | MODIFIED | `src/agentos/model_connections.py:155-234`, `src/agentos/static/models.js:36-82` |
| `tool-plugin-management` | Plugin administrator uploads tool packages | MODIFIED | `src/agentos/plugin_api.py:104-169`, `src/agentos/rollouts.py:140-175`, `src/agentos/static/workspace.js:1382-1415`, `src/agentos/static/workspace.js:1698-1745` |
| `workspace-branding` | Group sidebar navigation into Workspace, Platform, and Personal sections | ADDED | `src/agentos/static/index.html:45-64`, `src/agentos/static/workspace.js:1364-1380`, `src/agentos/static/workspace.js:1555-1580`, `src/agentos/static/strings.js:55-95` |
| `workspace-branding` | Keep the account menu provider-neutral | MODIFIED | `src/agentos/static/index.html:72-86`, `src/agentos/static/workspace.js:1650-1665`, `src/agentos/static/workspace.css:195-245` |

### Automated and Casebook Coverage (`APS-01` through `APS-05`)

| Case ID | Scope | Automated / Fixture Evidence | Outcome |
| --- | --- | --- | --- |
| APS-01 | `admin` vs `plugin_admin` permissions (`owner` retains `admin=true` when `AGENTOS_PLUGIN_ADMIN` is unset or delegated; `.whl` upload/retry stays gated on `plugin_admin`), grouped bilingual navigation, read-only member views with zero secret or raw Worker diagnostic leakage, `403 access_denied` on member mutations | Verified by `tests/test_plugin_api.py:114` (`test_workspace_admin_boundaries_and_sanitized_plugin_summaries`), `tests/test_scoped_instructions.py`, and Chromium Playwright `tests/acceptance_ui.py:2193` (`test_grouped_nav_readonly_member_views_and_personal_settings`) and `tests/acceptance_ui.py` (`test_connections_layout_on_phone_and_member_access`) | Pass (local automated & Playwright Chromium) |
| APS-02 | Administrator creates/edits/renames Agents, manages concurrent Model connections, previews/publishes Skills, and uploads multi-Worker Plugin wheels across locales | Verified by `tests/test_model_connections.py`, `tests/test_skills.py`, `tests/test_plugin_api.py`, `tests/test_workspace.py:656` (`test_rename_by_id_is_scoped_and_idempotent`), `tests/test_workspace.py:708` (`test_rename_dispatch_and_historical_labels`), and `tests/acceptance_ui.py` (`test_published_tool_reaches_open_forms_and_reconnecting_editor`) | Pass (local automated & Playwright Chromium) |
| APS-03 | System-level `workspace_bearer` (`credential_scope: "system"`) discovery and session-pooled execution (`pool_member="__workspace__"`), zero personal prompts on `workspace_bearer` threads, shared PR diff reads + personal Execution PR comment publication (both `workspace_bearer` and `anonymous` fail closed with `mcp_personal_execution_required` and zero `pr_publications` rows), distinct fatal `mcp_shared_auth_failed` / `mcp_shared_credential_invalid` errors without `mcp_waits` or secret wipe | Verified by `tests/test_mcp_connections.py:957` (`test_workspace_bearer_execution_rotation_and_approval_publish`) and `tests/test_mcp_connections.py:1467` (`test_adminreview_mcp_isolation_concurrency_anonymous_publish_and_receipt_snapshots`) against local `tests/mcp_fixture.py` | Pass (local automated against HTTP MCP fixture) |
| APS-04 | Legacy SQLite `mcp_servers` table rebuild & partial unique index `WHERE deleted = 0`, pre-upgrade `tool_calls` name backfill + execution-time `server_name`/`remote_name` snapshots across rename + soft deletion, atomic `BEGIN IMMEDIATE` `PUT /api/mcp/servers/{id}` preserving rotated `shared_token` across concurrent renames, mandatory `url` on `PUT /api/mcp/servers/{id}/credential`, single-transaction `stored_grant` + `server_fingerprint` TOCTOU protection (`409 mcp_server_changed`, zero leaks to old endpoint A), `409 mcp_server_changed` on both pre-callback and mid-exchange URL changes (while unknown/expired/other-user states return `404`), live DB tool/URL/auth verification in `mcp.invoke` (zero calls to endpoint B from in-flight tasks while preserving same-URL token rotation), and `skip_only` manual wait recovery | Verified by `tests/test_mcp_connections.py:881` (`test_legacy_mcp_servers_migration_and_name_reuse`), `tests/test_mcp_connections.py:1212` (`test_same_mode_url_change_rejects_stale_credential_and_discovery`), `tests/test_mcp_connections.py:1365` (`test_open_wait_retains_manual_skip_after_mode_switch_or_delete`), and `tests/test_mcp_connections.py:1467` (`test_adminreview_mcp_isolation_concurrency_anonymous_publish_and_receipt_snapshots`) | Pass (local automated against HTTP MCP fixture) |
| APS-05 | Provider-neutral 3-tier account menu, `#settings` Personal Settings page (language selector, personal `bearer`/`oauth` credentials, personal GitHub Sync polling settings, sign-out cleanup), and OAuth callback return routing to `/#settings` or `/#thread/<id>` on both completion and cancel/error | Verified in Chromium via `tests/acceptance_ui.py:2193` (`test_grouped_nav_readonly_member_views_and_personal_settings`), `tests/acceptance_ui.py` (`test_mcp_management_and_personal_thread_choices`), `tests/acceptance_ui.py:2073` (`test_workspace_static_urls_change_with_asset_content`), and live multi-process `tests/acceptance_mcp_skills.py` (`PASS`) | Pass (Playwright Chromium & multi-process acceptance) |

### Post-Review Fixes Verified (`adminreview.md` Rounds 1 and 2)

- **Round 1 (`P1-1` through `P1-5` and `P2-1`)**:
  - `stored_grant` and `mcp_oauth.refresh` verify `assert_server_unchanged` inside the same SQLite transaction as reading/updating `mcp_credentials`, preventing stale discovery or Worker calls from sending endpoint B's new credential to endpoint A.
  - `PUT /api/mcp/servers/{id}/credential` enforces `require_url=True`, rejecting missing, blank, or mismatched `url` values with `409 mcp_server_changed`.
  - `PUT /api/mcp/servers/{id}` reads the current row, computes retained ciphertexts/revisions, updates `mcp_servers`, and clears invalidated state inside one `BEGIN IMMEDIATE` write transaction so concurrent renames never revert a rotated `shared_token`.
  - `_live_invocation_server` checks live `mcp_tools.active`, `NOT mcp_servers.deleted`, and matching `(url, auth)` against the run's bound catalog entry in one DB read snapshot (`409 mcp_server_changed`), blocking in-flight calls to reconfigured servers while allowing same-URL token rotation.
  - `mcp.invoke` requires `credential_scope(srv["auth"]) == "personal"` on `add_issue_comment` and `post_comment` under `approval_scope`, rejecting both `anonymous` and `workspace_bearer` with `403 mcp_personal_execution_required` and zero `pr_publications` writes.
  - `tool_calls` snapshots `server_name` and `remote_name` at execution time.
- **Round 2 (`P2` pre-upgrade receipt backfill & `P3` `409` on configuration-invalidated OAuth callbacks)**:
  - **Pre-upgrade receipt backfill**: `Store._migrate` (`src/agentos/store.py:377-402`) backfills `server_name` and `remote_name` on pre-upgrade `tool_calls` rows (`WHERE NOT framework AND (server_name IS NULL OR remote_name IS NULL)`) by matching `runs.ws` and `mcp_tools.id` without overwriting existing snapshots, keeping pre-upgrade historical receipts immutable across subsequent server renames and soft deletions.
  - **Configuration-invalidated OAuth callbacks**: `PUT /api/mcp/servers/{id}` and `DELETE /api/mcp/servers/{id}` (`src/agentos/mcp_api.py:316-360`) wipe PKCE authorization material (`verifier=X'', token_url='', resource=''`) on unexpired `mcp_consents` rows while purging expired rows, and `mcp_oauth.complete` (`src/agentos/mcp_oauth.py:139-165`) returns `409 mcp_server_changed` to the original initiating member before expiry (with zero token exchange) while returning `404 not_found` for unknown, expired, or other-user states.
  - **Task 4.1 scoping**: Scoped tracked task `4.1` in `tasks.md` strictly to the executed local static, coverage, Playwright Chromium, build, and multi-process acceptance suites, moving optional live external-provider `tests/acceptance.py` smoke under `Workflow follow-up`.

### Issues by Priority

- **CRITICAL**: None.
- **WARNING**: None.
- **SUGGESTION**: None.

### Integrated Check Summary and Unexecuted External Steps

- **Executed local checks**:
  - `openspec validate --all --strict`: 10 passed, 0 failed
  - `ruff check src/ tests/`: all checks passed
  - `mypy --strict src/`: 0 issues across 26 source files
  - `pytest tests/ --cov=src/agentos --cov-report=term-missing`: 221 passed, 90% total statement coverage (`api.py` 92%, `deep_execution.py` 92%, `mcp_api.py` 95%, `mcp_connections.py` 91%, `mcp_oauth.py` 80%, `model_connections.py` 97%, `plugin_api.py` 96%, `pr_actions.py` 92%, `rollouts.py` 97%, `skills.py` 91%, `store.py` 97%)
  - `pytest tests/acceptance_ui.py`: 72 passed in Chromium
  - `uv build --offline`: built `agentos_workspace-0.1.0.tar.gz` and `agentos_workspace-0.1.0-py3-none-any.whl`
  - `python tests/acceptance_mcp_skills.py`: PASS
  - `python tests/acceptance_delegation.py`: PASS
  - `cmp -s openspec/changes/separate-admin-and-personal-settings/testcases.md testcases/separate-admin-and-personal-settings.md`: byte-for-byte identical
- **Unexecuted external steps**:
  - Live external-provider smoke `uv run python tests/acceptance.py http://127.0.0.1:5184` against a remote paid LLM endpoint and production GitHub credentials was not executed in this offline local environment, and manual interactive walkthroughs against production providers were not run separately from the local automated/Chromium/multi-process suites.

### Final Assessment

All checks passed. Ready for archive.
