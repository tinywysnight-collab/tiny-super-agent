# Verification — slim-native-deep-agent

## 2026-12-14 — pass (re-verified after 4,000-token eviction & deferred tool_not_enabled recovery)

Verified against the isolated worktree `slim/native-deep-agent` (`.worktrees/AgentOS-slim`). The schema is `spec-driven`. All 11 tracked tasks (`1.1` through `6.1`) and all four planning artifacts (`proposal.md`, five delta `specs/**/*.md`, `design.md`, and `tasks.md`) are complete. Twenty ADDED/MODIFIED requirements (11 ADDED, 9 MODIFIED) are implemented and mapped to automated checks; both REMOVED cross-queue delegation requirements are confirmed removed from runtime execution while keeping read-only backward compatibility for legacy rows. Zero critical issues and zero warnings remain.

### Verification Scorecard

| Dimension | Status |
| --- | --- |
| Completeness | 11/11 tasks complete; 20/20 ADDED/MODIFIED requirements implemented; 2/2 REMOVED requirements confirmed removed |
| Correctness | 20/20 ADDED/MODIFIED requirements mapped and covered across 215 backend tests (90% coverage), 71 Playwright UI tests, and 2 live multi-process acceptance scripts |
| Coherence | Design decisions followed (4 new tables, 5 new columns on pre-existing tables, stock `deepagents==0.7.46` middleware); 2 minor suggestions |

### Automated and Casebook Coverage (`SLM-01` through `SLM-09`)

| Case ID | Scope | Automated / Fixture Evidence | Outcome |
| --- | --- | --- | --- |
| SLM-01 | Model `context_window`, fallback failover, shared `model_cooldowns` (including auto-router `ChatModel.route`), reasoning policy, `harness_limits`, partial `PUT` primary preservation | `src/agentos/model_connections.py`, `src/agentos/api.py`, `src/agentos/store.py`, `src/agentos/model_recovery.py`, `src/agentos/runtime.py`, `src/agentos/static/models.js`, `src/agentos/static/workspace.js`; verified by `tests/test_reasoning_policy.py` (4 passed), `tests/test_model_connections.py` (7 passed), and `tests/test_slim_review_regressions.py` (48 passed) | Pass (automated equivalent) |
| SLM-02 | SSE streaming & JSON refusal usage recording, per-attempt physical `RunBudget` (including missing-`usage` and pre-receipt reclaim estimated-input retention, 400/422 downgrade, lease-takeover call count & elapsed deadline preservation, post-`reserve_write` deadline cleanup, and MCP post-init `GraphBubbleUp` deadline propagation), tail budget notices, `finish_reason=length` truncation guard, explicit `ask_user` | `src/agentos/model_stream.py`, `src/agentos/deep_model.py`, `src/agentos/deep_graph.py`, `src/agentos/deep_execution.py`, `src/agentos/mcp_connections.py`; verified by `tests/test_deep_meter.py` (8 passed), `tests/test_deep_graph.py` (8 passed), `tests/test_tool_history.py` (4 passed), and `tests/test_slim_review_regressions.py` (48 passed) | Pass (automated equivalent) |
| SLM-03 | Per-agent `/skills/<scope>/` read isolation, `write_todos`, stock `SummarizationMiddleware` | `src/agentos/skill_backend.py`, `src/agentos/deep_graph.py`; verified by `tests/test_skills.py` (6 passed), `tests/test_deep_graph.py` (8 passed), and live multi-process `tests/acceptance_mcp_skills.py` (`PASS`) | Pass |
| SLM-04 | Version-pinned in-process specialist `SubAgent` (including pinned `subagent_name` across renames, env provider isolation, current fallback resolution, subagent batch rerun after recoverable first-tool errors across saver namespaces, concurrent reservation cache reuse, and true concurrent overlap), concurrent interrupts, Worker restart | `src/agentos/deep_graph.py`, `src/agentos/deep_execution.py`, `src/agentos/store.py` (`task_delegate_versions`); verified by `tests/test_delegate_configuration.py` (3 passed), `tests/test_delegation_runtime.py` (3 passed), `tests/test_deep_worker.py` (8 passed), `tests/test_slim_review_regressions.py`, and live multi-process `tests/acceptance_delegation.py` (`PASS`) | Pass |
| SLM-05 | Stock `RubricMiddleware` `/verify` (including PR auto-routing per-run rubric, `ask_user` inheritance, and idempotent no-verify PR retry), `/tool_receipts/` (including cached-write receipt reconciliation after superseded attempt), `/final_answer.md`, `FatalRunError(GraphBubbleUp)` including in-flight `run_deadline` timeout | `src/agentos/deep_graph.py`, `src/agentos/deep_execution.py`, `src/agentos/deep_model.py`, `src/agentos/pending_writes.py`, `src/agentos/store.py`; verified by `tests/test_rubric_verification.py` (4 passed) and `tests/test_slim_review_regressions.py` | Pass (automated equivalent) |
| SLM-06 | Lazy `/mcp-tools/<scope>/` (`>= 8` tools) across summarization, recoverable `tool_not_enabled` feedback on premature authorized deferred calls (with unauthorized calls still fail-closed), 4,000-token (~16 KB) tool-result offloading to `/large_tool_results/`, session reuse, single-copy guidance, 3-way write safety (concurrent `reserve_write` cache reuse, post-reservation deadline release, persisted & backfilled `args_hash`, legacy unhashed fallback, MCP free-text `isError=true` treated as `definite=False` on writes, PR publication lock release on definite rejection, MCP HTTP 400/422 definite rejection, `execution_client` `GraphBubbleUp` passthrough) | `src/agentos/mcp_connections.py`, `src/agentos/pending_writes.py`, `src/agentos/skill_backend.py`, `src/agentos/deep_graph.py`, `src/agentos/deep_model.py`, `tests/mcp_fixture.py`; verified by `tests/test_mcp_connections.py` (12 passed), `tests/test_scoped_instructions.py` (4 passed), `tests/test_deep_graph.py` (8 passed), and `tests/test_slim_review_regressions.py` (50 passed) | Pass (automated equivalent) |
| SLM-07 | Preserved GitHub PR tracking and retired `weather` / `github_readme` demo adapters | `src/agentos/pr_tracking.py`, `src/agentos/pr_actions.py`, `src/agentos/readme.py` deleted; verified by `tests/test_retired_demo_tools.py` (2 passed) and `tests/test_pr_tracking.py` (5 passed) | Pass (automated equivalent) |
| SLM-08 | Safe Markdown rendering (`markdown-it.min.js`) with raw HTML and unsafe schemes inert | `src/agentos/static/markdown-it.min.js`, `src/agentos/static/workspace.js`; verified in Chromium via `tests/acceptance_ui.py::test_markdown_rendering_unverified_report_and_checkpoint_rerun_controls` | Pass (Playwright Chromium) |
| SLM-09 | In-place checkpoint rerun (`POST /api/tasks/{task}/rerun`), partial batch second-tool resume (both root and subagent namespaces), reused `call_id` turn isolation, current primary + fallback connection resolution, bidirectional normal/rerun and multi-question `request_id` 409 conflict, PR `approval_scope` 403/preservation & pub-lock cleanup, unverified draft preservation, `tool_outcome_unknown` / `write_replay_ambiguous` / checkpointless completed-write (`run_attempts_exhausted`) rerun block | `src/agentos/api.py`, `src/agentos/store.py`, `src/agentos/deep_execution.py`, `src/agentos/deep_graph.py`, `src/agentos/static/workspace.js`; verified by `tests/test_checkpoint_rerun.py` (3 passed), `tests/test_slim_review_regressions.py` (48 passed), and `tests/acceptance_ui.py` (71 passed) | Pass (automated equivalent) |

### Round-4 Post-Review Fixes Verified (`slimreview.md` 01–09)

- **01 (Checkpointless completed-write rerun block)**: Added `Store._rerun_blocked_by_writes` shared by `Store.rerun` and `Store.thread` so a failed run (such as `run_attempts_exhausted`) with a completed `pending_tool_writes` row and no persisted `failed_checkpoint_ref` blocks rerun (`rerun_write_outcome_unknown`) instead of replaying the write under a new run ID.
- **02 (Post-reservation deadline enforcement)**: Re-checked `budget.deadline` immediately after `reserve_write` in `deep_execution.py` and released the pending ledger row before raising `BusinessToolError("run_deadline")` when SQLite lock wait exhausts the deadline prior to dispatch.
- **03 (Subagent batch rerun recovery)**: Extended `_checkpoint_finished_calls` to scan latest checkpoints and `pending_writes` across all `saver.alist` namespaces (root and dynamic subagent namespaces) so rerunning a subagent batch after a recoverable first-tool error never deadlocks on `batch_events`.
- **04 (Cached-write receipt reconciliation)**: Added `reconcile_cached_write_receipt` in `pending_writes.py` so exact cache hits under a valid lease promote a prior `superseded` `tool_calls` row (or insert the missing completed row) without double-counting, keeping grader `/tool_receipts/` evidence intact.
- **05–09 (Reclaim budget estimate, router cooldowns, JSON refusal usage, MCP deadline passthrough, question-scoped idempotency)**: Reconciled unaccounted `model_request` `estimated_input` on reclaim in `RunBudget.from_run` (excluding `model_attempt_failed` attempts); wired shared `model_cooldowns` checks and quota cooldown opening around `ChatModel.route` in `Worker.execute`; copied JSON refusal `usage`/`model` into `stream_receipt` before raising `StreamFailure("model_content_rejected")`; allowed `GraphBubbleUp` through `mcp_connections.execution_client` without translating to `mcp_request_failed`; compared `run_question_id` on `Store.enqueue` `request_id` reuse so answering a different `question_id` returns `409 request_conflict`.

### Findings

- **CRITICAL**: None.
- **WARNING**: None.
- **SUGGESTION** (2):
  - `tests/acceptance_ui.py`: Add a dedicated Chromium test exercising the bilingual composer `#turn-reasoning-effort` selector (`SLM-01` step 3).
  - `tests/test_deep_worker.py` / `tests/test_tool_history.py`: Consider renaming legacy `test_legacy_readme_*` / `test_readme_receipt_*` test functions in a follow-up cleanup.

### Integrated Check Summary and Unexecuted Manual Steps

- `openspec validate slim-native-deep-agent --strict`: valid
- `ruff check src/ tests/`: all checks passed
- `mypy --strict src/`: 0 issues across 26 source files
- `pytest tests/ --cov=src/agentos --cov-report=term-missing`: 215 passed, 90% total statement coverage
- `pytest tests/acceptance_ui.py`: 71 passed in Chromium
- `uv build --offline`: built `dist/agentos_workspace-0.1.0.tar.gz` and `dist/agentos_workspace-0.1.0-py3-none-any.whl`
- `python tests/acceptance_mcp_skills.py`: PASS
- `python tests/acceptance_delegation.py`: PASS
- Casebook verification: `openspec/changes/slim-native-deep-agent/testcases.md` and `testcases/slim-native-deep-agent.md` confirmed byte-for-byte identical via `cmp`.
- Backend source size (`src/agentos/*.py`): 8,710 lines (-45.7% vs 16,053 lines on `main`); source fingerprint: `1bba86610437c3d43ef6a7334d8f3c906afb43d78def804ca3c43835f87a3999`.
- **Unexecuted steps**: No live paid external LLM endpoint or production GitHub PR replay was executed during this automated verification pass; all model and MCP interactions ran against deterministic local HTTP/Streamable-HTTP fixtures in disposable SQLite workspaces. Live A/B PR review testing against real providers remains available before archive.
