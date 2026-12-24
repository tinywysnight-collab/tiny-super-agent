# Proposal

## Why

Across 47 archived OpenSpec changes, every verified change published a point-in-time `testcases/<change-name>.md` copy while leaving older guides in `testcases/` untouched. Even though all 47 historical originals are already preserved byte-for-byte in `openspec/changes/archive/YYYY-MM-DD-<change>/testcases.md`, top-level `testcases/` now mixes active PostgreSQL and capability-group guides with retired SQLite `.sqlite3` scripts, removed `agentos import-sqlite` steps, deleted demo tools (`github_readme`, `weather_lookup`), retired workspace specialist subagents, retired `visible_system_tools`/`api_compatibility`/`watchdog_mode` controls, and retired personal GitHub PR Sync flows—making post-change manual and E2E verification slow and error-prone.

## What Changes

- Keep all 47 historical change casebooks in `openspec/changes/archive/YYYY-MM-DD-<change>/testcases.md` completely untouched as immutable point-in-time records.
- Remove 17 fully superseded or one-off migration/micro-fix duplicates from top-level `testcases/` (`build-agent-workspace-mvp.md`, `complete-readme-followups.md`, `fix-worker-and-tool-followups.md`, `integrate-deep-agents-worker.md`, `recover-worker-runs.md`, `delegate-to-workspace-agents.md`, `retire-demo-tools.md`, `remove-agent-tool-count-limit.md`, `redesign-mcp-connections.md`, `configure-model-connections-per-turn.md`, `configure-reasoning-and-api-compatibility.md`, `slim-native-deep-agent.md`, `migrate-to-postgresql.md`, `consolidate-current-specs.md`, `close-successful-thread-invite.md`, `show-thread-members.md`, `fix-narrow-router-panels.md`), plus move or update Change 1's own `reorganize-domain-testcases.md` cleanly within the domain index.
- Refresh stale prerequisites and retired instructions across the retained active guides in `testcases/` (`add-http-mcp-connections.md`, `add-multi-agent-threads.md`, `add-observability.md`, `add-sandbox-workspaces.md`, `add-watchdog.md`, `align-ui-with-super-agent-brand.md`, `decouple-agent-display-names.md`, `deploy-agentos-to-kubernetes.md`, `distribute-tool-wheels.md`, `improve-general-agent-tools.md`, `read-pdf-text-and-simplify-tool-selection.md`, `scope-github-tool-instructions.md`, `share-workspace-messages.md`) so every active guide targets PostgreSQL `agentos_test` disposable schemas, the five `capability_groups` (22 system tools), built-in `general-purpose` (`task`) + multi-Agent `mention_agent` peers, active `AGENTOS_WATCHDOG_MODE=enforce|observe`, `#connections` / `#settings` navigation, and current CLI entrypoints—while keeping intentional negative assertions for retired fields intact and preserving external references (`docs/KUBERNETES.md` and `tests/test_image_generation.py`).
- Rewrite `testcases/README.md` around the **8 Product Domains** (`workspace`, `models`, `tools`, `multi_agent`, `mcp_channels`, `sandbox`, `observability`, `k8s`), explicitly marking automated test/E2E coverage vs manual/live verification boundaries for every retained guide, replacing retired `README planner` / `github_readme` examples in the manual model fixture table with current tools (`web_search`, `current_time`, `ask_user`, `tests.protocol_stub`, `tests/mcp_fixture.py`), and noting where historical archived casebooks live.
- Update the manual casebook lifecycle rule in `AGENTS.md` (`### Manual end-to-end cases`) so Verify continues publishing `testcases/<change-name>.md` (`cmp -s` byte-identical at Verify time) while defining top-level `testcases/` as the living domain-organized QA catalog whose guides are refreshed or retired when later changes supersede them.

## Capabilities

### New Capabilities

<!-- None: documentation and manual acceptance casebook reorganization only (`skip_specs: true`). -->

### Modified Capabilities

<!-- None: zero product runtime, API, schema, or deployment behavior changes (`skip_specs: true`). -->

## Impact

- **Documentation & manual QA guides**: Prunes 17 obsolete duplicate files from `testcases/`, refreshes 13 retained active guides in `testcases/`, reorganizes `testcases/README.md` by 8 product domains, and clarifies living vs archived casebook lifecycle in `AGENTS.md`.
- **Archives, runtime & tests**: Zero edits to `openspec/changes/archive/**`, `openspec/specs/**`, `src/**`, `deploy/**`, or `tests/**` (preserving `testcases/add-image-generation.md` for `tests/test_image_generation.py` and `testcases/deploy-agentos-to-kubernetes.md` for `docs/KUBERNETES.md`).
