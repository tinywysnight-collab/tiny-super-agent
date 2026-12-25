# Tasks

Manual end-to-end acceptance cases live in [testcases.md](testcases.md) (`P21-01`..`P21-04`).

## 1. Tool Approval Guard & Plan Mode Continuation Barriers

- [x] 1.1 Reject `kind == "tool_approval"` answers in `POST /api/threads/{thread}/messages` (`src/agentos/store_submission.py`, `src/agentos/static/strings.js`) with HTTP 409 (`tool_approval_required`) without consuming the checkpoint, and verify with automated regression tests (`P21-01`).
- [x] 1.2 Inherit `execution_mode` across `ask_user` / Watchdog / MCP replies and `confirm_rename_thread` / `peer_waits` / `rerun` continuations (`src/agentos/api.py`, `src/agentos/store_submission.py`, `src/agentos/store_threads.py`, `src/agentos/store_execution.py`, `src/agentos/peer_waits.py`), gate `stage_plan` `can_mention_peers` and `OperationDiscovery` deferred MCP disclosures in `execution_mode == "plan"` (`src/agentos/deep_graph.py`), clear transient `#router` / `#agents/<id>` `executionModes` in `src/agentos/static/workspace.js`, and verify with automated regression tests (`P21-01`, `P21-02`).

## 2. Compaction Coordinate Space, Anthropic Inline Tools, and Turn-0 `DM-8` Skill Hints

- [x] 2.1 Guard `cutoff >= len(messages)` and map Stage-1 aged `ToolMessage` offloads onto raw `request.messages` in `_AgentOSSummarizationMiddleware`, filter `[Preserved Working State]` mutating receipts strictly to mutating lineage operations (`src/agentos/deep_graph.py`), splice `extra_user_blocks` before trailing `SystemMessage`s on Anthropic (`src/agentos/deep_model.py`), and apply `DM-8` `pre_selected_skills` tail hints when `checkpoint_ref` is `None` (`src/agentos/deep_execution.py`), verifying all four fixes via automated regression tests (`P21-03`).

## 3. Live-Auth Fencing, Diagnostic Scrubbing, and Trace Inspector UI Polish

- [x] 3.1 Resolve default `channel-map.yaml` in `WorkspaceEvents._current_channel_map_stamp`, fence `_latest_run_attempt` updates and `run_end` pops on monotonic attempt numbers, and cap positive live-auth cache TTL by `min(session.expires, run.lease_until)` (`src/agentos/workspace_events.py`), verifying via automated regression tests (`P21-04`).
- [x] 3.2 Scrub scheme-less `[endpoint]?query` parameters and string-valued echoed request payload keys in `src/agentos/redaction.py`, fix duplicate `HTTP <code>` badges in `src/agentos/static/observability.js` and leaf-span priority in `src/agentos/static/workspace.js` (refreshing static asset `?v=` hashes in `workspace.js` and `index.html`), and verify via automated unit and UI tests (`P21-04`).

## 4. Full System Verification

- [x] 4.1 Register `tests/test_post_rev21_bugfixes.py` in `tests/qa_catalog.py`, run `uv sync --locked`, `uv run ruff check src/ tests/ scripts/`, `uv run mypy --strict src/`, `openspec validate fix-post-rev21-runtime-and-trace-bugs --strict`, `uv run python scripts/qa.py full`, and `uv build --wheel --offline` to confirm zero lint/type/spec errors, passing browser E2E smoke tests, and `>= 80%` core coverage across `P21-01`..`P21-04`.

## Workflow follow-up

- Verify implementation against `proposal.md`, `design.md`, delta specs, and `testcases.md`, then publish `testcases/fix-post-rev21-runtime-and-trace-bugs.md` and link it in `testcases/README.md`.
- Sync delta specs into `openspec/specs/`, archive `fix-post-rev21-runtime-and-trace-bugs`, commit cleanly, and deploy to `minikube` `dev` (Helm Revision 22).
