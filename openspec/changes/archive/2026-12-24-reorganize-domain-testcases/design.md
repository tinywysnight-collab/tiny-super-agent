# Design

## Context

See `proposal.md` — Why. Every one of the 47 archived changes already stores its unmodified point-in-time `testcases.md` under `openspec/changes/archive/YYYY-MM-DD-<change>/testcases.md`. Meanwhile, two tracked files outside `testcases/` reference specific top-level paths:
- `docs/KUBERNETES.md` links to `../testcases/deploy-agentos-to-kubernetes.md`.
- `tests/test_image_generation.py` compiles the three `<<'PY'` setup blocks directly from `testcases/add-image-generation.md`.

## Goals / Non-Goals

**Goals:**
- Separate immutable historical change records (`openspec/changes/archive/*/testcases.md`) from the living QA catalog (`testcases/*.md`).
- Eliminate retired runtime instructions (`sqlite3` CLI / `.sqlite3` DSNs, removed `agentos import-sqlite` / `check-import`, deleted `github_readme` / `weather_lookup` demo tools, configurable workspace specialist subagents, `visible_system_tools` / `read_todos` UI toggles, per-Agent `watchdog_mode` / `nudge` mode, and retired personal GitHub PR Sync) from active guides while preserving intentional negative/rejection assertions.
- Organize `testcases/README.md` into eight stable product domains (`workspace`, `models`, `tools`, `multi_agent`, `mcp_channels`, `sandbox`, `observability`, `k8s`) shared with automated regression tooling, with explicit **Automated coverage** vs **Manual / live focus** columns.
- Preserve the fast `cp openspec/changes/<change>/testcases.md testcases/<change>.md` (`cmp -s`) publication step at OpenSpec `Verify`.

**Non-Goals:**
- Editing any file under `openspec/changes/archive/`.
- Rewriting or merging retained guides into monolithic multi-thousand-line files (which would break stable case IDs, external references, and `cmp -s` verification for active changes).
- Modifying application runtime code (`src/`) or automated pytest harnesses (deferred to the dedicated visual tiered QA runner change).

## Decisions

### 1. Keep flat active filenames under an 8-domain index rather than merging files
- **Choice**: Prune the 17 completely superseded/one-off top-level files from `testcases/`, refresh the 13 partially stale active files in place, keep the 17 already-current active files untouched, and group all retained guides under the 8 product domains in `testcases/README.md`:
  1. `workspace`: `separate-admin-and-personal-settings.md`, `share-workspace-messages.md`, `decouple-agent-display-names.md`, `align-ui-with-super-agent-brand.md`, `refine-workspace-ui.md`
  2. `models`: `add-native-model-protocols.md`, `configure-model-pricing-and-cache-usage.md`, `add-image-generation.md`
  3. `tools`: `refactor-native-deepagent-runtime.md`, `improve-general-agent-tools.md`, `read-pdf-text-and-simplify-tool-selection.md`, `add-web-search.md`, `publish-agent-skills.md`, `distribute-tool-wheels.md`, `scope-github-tool-instructions.md`
  4. `multi_agent`: `add-multi-agent-threads.md`, `replace-specialist-delegation-with-mention-wait.md`, `slim-model-fenced-saver-and-store-modules.md`
  5. `mcp_channels`: `add-http-mcp-connections.md`, `add-github-review-mcp.md`, `add-github-polling-channel.md`, `sync-github-task-status.md`
  6. `sandbox`: `add-sandbox-workspaces.md`, `simplify-sandbox-controls.md`, `enable-approved-sandbox-https.md`
  7. `observability`: `add-observability.md`, `add-trace-explorer.md`, `add-watchdog.md`
  8. `k8s`: `deploy-agentos-to-kubernetes.md`, `enable-persistent-test-ingress.md` (plus `reorganize-domain-testcases.md` upon Verify publication)
- **Alternatives considered**:
  - *Merge all 30 guides into 8 domain files*: Rejected because guides like `add-image-generation.md` (545 lines, compiled by `tests/test_image_generation.py`) and `add-sandbox-workspaces.md` (338 lines) carry self-contained bootstrap scripts and stable case IDs (`IG-01`..`IG-07`, `SW-01`..`SW-14`), and breaking `cp` + `cmp -s` publication at `Verify` adds unnecessary friction to future OpenSpec changes.
  - *Keep all 47 files and only edit `README.md`*: Rejected because dead SQLite/demo-tool guides remaining in `testcases/` continue to mislead engineers and grep/search tooling.

### 2. Distinguish stale execution instructions from intentional retirement assertions
- **Choice**: Remove or update steps that instruct a tester to *use* a retired feature (such as `sqlite3 "$AGENTOS_DB"`, `sh "$QA" check-import`, `MCP-09`..`MCP-12` personal PR Sync, `MCP-07` child-Agent specialist setup, `MP-07` 17-checkbox system tool form, per-Agent `watchdog_mode`, or pre-simplification `SW-02` profile pickers), while keeping negative checks that *verify rejection or historical compatibility* of retired contracts (`GPC-05` retired PR Sync routes returning 404, `MP-02` retired `api_compatibility`, `ND-08`/`ND-09` HTTP 422 on `visible_system_tools`/`read_todos`/`watchdog_mode` and startup rejection on `AGENTOS_WATCHDOG_MODE=nudge`, `PW-*` specialist retirement, and `SL-04` retired `import-sqlite` with `origin = 'import'` ready-schema admission).

### 3. Update `AGENTS.md` to codify living `testcases/` maintenance
- **Choice**: Keep the Verify requirement that `openspec/changes/<change-name>/testcases.md` is copied verbatim to `testcases/<change-name>.md` (`cmp -s`) and linked under its product domain in `testcases/README.md`, and add one sentence clarifying that when a change supersedes or retires behavior covered by an older published guide in `testcases/`, the change refreshes or removes that older top-level copy while leaving archived originals in `openspec/changes/archive/` untouched.

## Risks / Trade-offs

- **[Risk] Broken cross-references from `docs/`, `README.md`, or `tests/`** → Validate every relative Markdown link across `README.md`, `AGENTS.md`, `GUIDELINE.md`, `docs/*.md`, and `testcases/*.md`, and run `tests/test_image_generation.py` to confirm `testcases/add-image-generation.md` stays untouched and green.
- **[Risk] Over-broad grep checks flagging intentional negative assertions** → Scope automated hygiene checks in `reorganize-domain-testcases/testcases.md` to distinguish prohibited positive commands (`sqlite3 "$AGENTOS_DB"`, `sh "$QA" check-import`, `README planner decision`, `"name":"github_readme"`, `PR tracking setup`) from documented negative regression checks, and assert 100% unchanged file count and digests under `openspec/changes/archive/`.
