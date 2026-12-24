# Tasks: Reorganize Manual Test Cases by Product Domain

Manual end-to-end verification cases live beside this task list in [testcases.md](testcases.md) (`RDT-01` through `RDT-03`).

## 1. Prune Superseded Duplicate Casebooks (`RDT-01`)

- [x] 1.1 Remove the 17 completely superseded or one-off historical duplicate guides from top-level `testcases/` (`build-agent-workspace-mvp.md`, `complete-readme-followups.md`, `fix-worker-and-tool-followups.md`, `integrate-deep-agents-worker.md`, `recover-worker-runs.md`, `delegate-to-workspace-agents.md`, `retire-demo-tools.md`, `remove-agent-tool-count-limit.md`, `redesign-mcp-connections.md`, `configure-model-connections-per-turn.md`, `configure-reasoning-and-api-compatibility.md`, `slim-native-deep-agent.md`, `migrate-to-postgresql.md`, `consolidate-current-specs.md`, `close-successful-thread-invite.md`, `show-thread-members.md`, `fix-narrow-router-panels.md`) while verifying all 47 archived originals under `openspec/changes/archive/YYYY-MM-DD-<change>/testcases.md` remain untouched (`git status -- openspec/changes/archive/` empty). (`RDT-01`)

## 2. Refresh Retained Active Casebooks (`RDT-02`)

- [x] 2.1 Refresh workspace, wheel, and Kubernetes setup/commands across `share-workspace-messages.md`, `decouple-agent-display-names.md`, `align-ui-with-super-agent-brand.md`, `distribute-tool-wheels.md`, `scope-github-tool-instructions.md`, and `deploy-agentos-to-kubernetes.md` so all database checks use PostgreSQL `agentos_test` disposable schemas (`psql "$AGENTOS_DB"`), tool grants use the five `capability_groups` and `web_search`, and retired `sh "$QA" check-import` / `agentos import-sqlite` instructions in `deploy-agentos-to-kubernetes.md` are replaced with ready historical `origin = 'import'` admission verification matching `docs/KUBERNETES.md`. (`RDT-02`)
- [x] 2.2 Refresh MCP, tools, multi-Agent, sandbox, observability, and Watchdog instructions across `add-http-mcp-connections.md`, `read-pdf-text-and-simplify-tool-selection.md`, `improve-general-agent-tools.md`, `add-multi-agent-threads.md`, `add-sandbox-workspaces.md`, `add-observability.md`, and `add-watchdog.md` to remove retired `MCP-09`..`MCP-12` personal PR Sync steps, replace workspace specialist subagent steps with the built-in `general-purpose` (`task`) helper and `mention_agent` peers, replace positive 17-tool `visible_system_tools` and per-Agent `watchdog_mode` / `AGENTOS_WATCHDOG_MODE=nudge` usage with the five `capability_groups` and `AGENTOS_WATCHDOG_MODE=enforce|observe`, and align `SW-02` sandbox configuration notes with `simplify-sandbox-controls.md`, while preserving intentional negative rejection assertions (`GPC-05`, `MP-02`, `ND-08`, `ND-09`, `PW-*`, `SL-04`). (`RDT-02`)

## 3. Reorganize Domain Index and Update Development Guide (`RDT-03`)

- [x] 3.1 Rewrite `testcases/README.md` into the eight product domains (`workspace`, `models`, `tools`, `multi_agent`, `mcp_channels`, `sandbox`, `observability`, `k8s`), documenting automated test/E2E coverage vs manual/live verification focus for every retained guide, replacing retired `README planner` / `github_readme` examples in the manual fixture table with current `web_search`, `current_time`, `ask_user`, `tests.protocol_stub`, and `tests/mcp_fixture.py` usage, and pointing historical queries to `openspec/changes/archive/*/testcases.md`. (`RDT-03`)
- [x] 3.2 Update `AGENTS.md` (`### Manual end-to-end cases`) to keep Verify `cp` + `cmp -s` publication to `testcases/<change-name>.md` under its product domain in `testcases/README.md` while specifying that superseded top-level guides in `testcases/` are refreshed or retired without modifying archived originals in `openspec/changes/archive/`, and verify all relative Markdown links, prohibited-pattern hygiene checks, `tests/test_image_generation.py`, and `openspec validate reorganize-domain-testcases --strict`. (`RDT-01`, `RDT-02`, `RDT-03`)

## Workflow follow-up

- Record `openspec/changes/reorganize-domain-testcases/verification.md`, publish `testcases/reorganize-domain-testcases.md` (`cmp -s`), and link it in `testcases/README.md`.
- Archive `reorganize-domain-testcases` and verify post-archive repository links and OpenSpec validation.
