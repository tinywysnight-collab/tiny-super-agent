## Verification Report: add-eval-framework-and-canary-rollouts

### Summary
| Dimension    | Status                                      |
|--------------|---------------------------------------------|
| Completeness | 4/4 tasks, 5/5 reqs (5 ADDED)               |
| Correctness  | 5/5 reqs covered (7/7 scenarios verified)   |
| Coherence    | Followed (all 3 design decisions adhered)   |

### Completeness

- **Task Completion**: `4/4` tracked tasks in `openspec/changes/add-eval-framework-and-canary-rollouts/tasks.md` are marked `- [x]` (`progress: {total: 4, complete: 4, remaining: 0}`, `state: "all_done"`).
- **Spec Coverage**:
  - `agent-evaluations` (3 ADDED requirements):
    - *Seed cold-start benchmark suites and harvest redacted trace cases* — Implemented in `src/agentos/evals.py:56-248` (`BUILTIN_SEED_SUITES`), `src/agentos/evals.py:251-399` (`validate_seed_files`, `validate_assertions`, `validate_recorded_tools`), `src/agentos/evals.py:493-565` (`seed_builtin_suites`), `src/agentos/evals.py:744-1052` (`list_eval_candidates`, `harvest_task_to_eval_case` enforcing `store._can_access_task_row`, `redact_text`/`redact_value`, and `/memory/user/` exclusion), and `src/agentos/eval_api.py:90-198`.
    - *Execute hermetic multi-trial A/B evaluations on Workers* — Implemented in `src/agentos/schema.sql:1286-1380` (`tasks.is_eval`, `eval_suites`, `eval_cases`, `eval_runs`, `eval_case_results`), `src/agentos/runtime.py:745-775` (`Worker.once` prioritizing live user runs first), `src/agentos/evals.py:1244-1400` (`claim_eval_run`, `has_queued_live_user_run`, `build_recorded_tool_interceptor`), `src/agentos/evals.py:1723-2560` (`execute_claimed_eval_run` and `_cleanup_ephemeral_eval_trial_sync`), `src/agentos/deep_execution.py` (`eval_state_seed_files`, read-only `/memory/` `overlay_files`, `eval_tool_interceptor`, and skipping `index_thread_messages`), and `NOT COALESCE(t.is_eval, FALSE)` filtering across `store_execution.py`, `store_threads.py`, `store_auth_agents.py`, `trace_explorer.py`, `observability_api.py`, `memory.py`, and `context_tools.py`.
    - *Score trials with deterministic assertions and rubric judges* — Implemented in `src/agentos/evals.py:1402-1721` (`evaluate_hard_assertions`, zero-output `gemini_decision` `ScoreQuestion` via `decision_model.evaluate_workspace_decisions`, `_chat_fallback_rubric_score`, and `_heuristic_rubric_fallback`) and `src/agentos/evals.py:2065-2158` (`compute_eval_summary` computing `pass_at_k`, `pass_pow_k`, cache hit ratio, latency, and estimated USD).
  - `agent-configuration` (1 ADDED requirement):
    - *Roll out Agent versions gradually with sticky thread bucketing and rollback* — Implemented in `src/agentos/schema.sql:1289-1305` (`agent_rollouts`), `src/agentos/store_types.py:126-206` (`CURRENT_AGENTS`, `LATEST_EDITOR_AGENTS`, `AGENT_BY_EXACT_VERSION`, `resolve_rollout_version`), `src/agentos/store_auth_agents.py:870-1775` (`save_agent` `rollout_mode` in `promote | draft | canary`, `get_agent_rollout`, `update_agent_rollout`, `_maybe_auto_rollback_canary`), `src/agentos/store_submission.py:522-665`, `src/agentos/store_threads.py:227-239`, `src/agentos/channels.py:499-512`, `src/agentos/media_policy.py:175-265`, and `src/agentos/model_connections.py:282-690`.
  - `interface-localization` (1 ADDED requirement):
    - *Localize the evaluation workspace, trace harvesting, and Agent rollout controls* — Implemented in `src/agentos/static/evals.js`, `src/agentos/static/workspace.js`, `src/agentos/static/trace_explorer.js`, `src/agentos/static/strings.js`, `src/agentos/static/workspace.css`, and `src/agentos/static/index.html`.

### Correctness & Manual Casebook Verification (`EV-01`..`EV-06`)

All six manual end-to-end journeys in `testcases.md` (`EV-01` through `EV-06`) were verified against the running FastAPI service, PostgreSQL store, stateless Worker runtime, and headless Chrome Playwright E2E harness:

| Case ID | Domain / Spec Scenarios | Verification Method & Outcome |
|---------|-------------------------|-------------------------------|
| `EV-01` | `agent-evaluations`: idempotent 5-suite seed import, non-admin HTTP 403 enforcement, `/memory/user/` & traversal `seed_files` HTTP 422 rejection | Verified PASS in `tests/test_evals_and_rollouts.py::test_ev01_cold_start_seed_packs_idempotent_acl_and_seed_file_validation` and Chrome E2E `tests/test_e2e_browser.py::test_e2e_evals_and_canary_rollouts_bilingual_flywheel`. |
| `EV-02` | `agent-evaluations`: candidate inbox signals, thread-ACL-enforced `POST /api/evals/harvest` (HTTP 404 on uninvited private threads), bearer-secret `[REDACTED]` scrubbing, `/memory/user/` tool stripping | Verified PASS in `tests/test_evals_and_rollouts.py::test_ev02_trace_harvesting_secret_redaction_thread_acl_and_candidate_inbox` and Chrome E2E `#harvest-thread-eval` flow. |
| `EV-03` | `agent-evaluations`: `k=3` hermetic A/B Worker evaluation, live user-queue priority, `recorded` external tool replay, `plan`-mode forbidden-tool detection, zero-output `gemini_decision` `score` + 503 fallback, `pass@3` vs `pass^3`, post-trial DB cleanup | Verified PASS in `tests/test_evals_and_rollouts.py::test_ev03_hermetic_ab_worker_pass_pow_k_recorded_replay_priority_and_decision_judging`. Live external Google AI Studio `decisions` API calls emulated via local `protocol_stub.py` / `MockTransport`. |
| `EV-04` | `agent-configuration`: `0%` candidate draft isolation (zero model hijack), sticky `50%` per-thread/Channel canary bucketing across follow-up turns, 1-click historical rollback to `v1` without creating `v3`, non-admin HTTP 403 | Verified PASS in `tests/test_evals_and_rollouts.py::test_ev04_sticky_canary_rollout_draft_isolation_and_one_click_rollback` and Chrome E2E `#agent/<id>` promotion/rollback flow. |
| `EV-05` | `agent-configuration`: automatic canary pause (`canary_bps = 0`, `last_rollback_reason = "error_spike"`) after candidate terminal failure spike while stable succeeds | Verified PASS in `tests/test_evals_and_rollouts.py::test_ev05_automatic_error_spike_canary_pause`. |
| `EV-06` | `interface-localization`: bilingual EN/`zh-CN` `#evals`, `#edit/<id>` release-mode selector, and `#agent/<id>` rollout panel preserving unsaved drafts and A/B selections | Verified PASS in real Chrome Playwright `tests/test_e2e_browser.py::test_e2e_evals_and_canary_rollouts_bilingual_flywheel`. |

Full-suite automated checks:
- `ruff check src/ tests/ scripts/` -> `0` issues
- `mypy --strict src/` -> `Success: no issues found in 70 source files`
- `uv run python scripts/qa.py full` -> **`962/962` passed (`87%` total coverage)** across all 8 QA domains
- `openspec validate --all --strict` -> **`26/26` passed**
- `uv build --wheel --offline` -> built `dist/agentos_workspace-0.1.0-py3-none-any.whl`

### Coherence

- **Design Adherence**: All three decisions in `design.md` were followed without deviation: (1) Worker-claimed `eval_runs` executing authentic `is_eval = TRUE` trials without `CREATE SCHEMA` privileges while yielding to live user work and cleaning up ephemeral rows in topological FK order, (2) thread-ACL-enforced redacted trace harvesting + 3-layer assertion/Decision/rubric grading, and (3) sticky `RolloutGate` (`agent_rollouts`) preserving `100%` instant promotion as default `save_agent` behavior and snapshotting bucketed versions at initial submission time.
- **Code Pattern Consistency**: Zero new third-party dependencies (`pyproject.toml` and `uv.lock` untouched), `SYSTEM_TOOL_NAMES` kept at 22 tools, short non-awaiting PostgreSQL transactions, strict mypy annotations, and SHA-256 cache-busted static ES module imports.

### Issues by Priority

1. **CRITICAL**: None.
2. **WARNING**: None.
3. **SUGGESTION**: None.

### Final Assessment

All checks passed. Ready for archive.
