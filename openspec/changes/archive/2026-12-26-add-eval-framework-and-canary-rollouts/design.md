# Design

## Context

See `proposal.md` for motivation and `specs/` for behavioral contracts. In deployed Kubernetes environments (`minikube` `dev`), `AGENTOS_WEB_DNS_MODE=google_doh`, `AGENTOS_MODEL_KEY`, `WorkerPlugins`, and OpenSandbox credentials exist exclusively on stateless Worker pods (`deploy/helm/agentos/templates/_helpers.tpl`), and the PostgreSQL application role operates within its assigned `AGENTOS_DB_SCHEMA` (`agentos`) without `CREATE SCHEMA` database privileges. Every Agent save currently publishes `v(N+1)` and `CURRENT_AGENTS` (`src/agentos/store_types.py`) switches 100% of new tasks immediately to `MAX(version)`.

## Goals / Non-Goals

**Goals:**
- Provide a Day-1 cold-start evaluation dataset flywheel (5 idempotent built-in seed suites + thread-ACL-enforced redacted trace harvesting + automatic failure/correction candidate inbox) and an authentic Worker-executed `pass@k` / `pass^k` (`k=1..5`) A/B evaluation engine requiring zero `CREATE SCHEMA` privileges and zero new third-party dependencies.
- Deliver sticky per-thread Agent version rollouts (`agent_rollouts`: `100%` instant promote default, `0%` candidate draft, `1..99%` canary, one-click historical rollback, and automatic error-spike canary pause) seamlessly integrated across `#edit/<id>`, `#agent/<id>`, and `#evals`.
- Preserve 100% backward compatibility with all 956 existing QA tests (`SYSTEM_TOOL_NAMES` stays at 22 tools; default `save_agent` keeps `stable_version == MAX(version)`).

**Non-Goals:**
- Introducing third-party eval frameworks or new packages in `pyproject.toml`.
- Altering existing pinned versions on already-created threads when an administrator adjusts canary weights or rolls back `stable_version`.

## Decisions

1. **Worker-Claimed `eval_runs` Executing Authentic `is_eval = TRUE` Ephemeral Trials**
   - *Decision*:
     - Store `eval_suites`, `eval_cases`, `eval_runs` (with `lease` and `lease_until`), and `eval_case_results` in PostgreSQL (`src/agentos/schema.sql`) with `pg_notify` workspace triggers so connected browsers stream live progress.
     - In `Worker.once()` (`src/agentos/runtime.py`), Workers always try `self.store.claim(worker=worker)` for live user runs first; only when no user run is queued does an idle Worker call `evals.claim_eval_run(self.store)` (`FOR UPDATE SKIP LOCKED`) and execute remaining `(case_id, variant, trial_index)` tuples while renewing `eval_runs.lease_until` every 30s.
     - Each trial creates an ephemeral `tasks` row (`is_eval = TRUE`) + `runs` row bound to the target Agent `version` (and optional `model_connection` override) and runs through `store.claim(..., specific_run_id=trial_run_id)` + `worker._run_claimed(...)`. Regular `store.claim()`, user `#tasks` queries, `index_thread_messages`, `_load_accessible_task_ids_sync`, `trace_explorer`, `observability_api` 24h counters, and `agent_rollouts` health queries filter `NOT COALESCE(t.is_eval, FALSE)`.
     - Inside `is_eval` runs, `/memory/user/` is disabled, `/memory/agent/` and `/memory/workspace/` mount read-only (with optional trial-scoped `eval_trial:<task_id>` `seed_files` overlays), interrupts (`ask_user` / `tool_approval`) settle immediately as `waiting` without blocking on human input, `tool_mode="recorded"` intercepts external tool calls against `case.recorded_tools` (failing closed on unrecorded mutating external writes), and a `finally` block deletes the ephemeral `tasks` row, `eval_trial:<task_id>%` store entries, and trial checkpoints after recording redacted `eval_case_results`.
   - *Alternatives considered*:
     - Running evals inside the FastAPI API process: Rejected because API pods lack `AGENTOS_WEB_DNS_MODE=google_doh` and Worker plugin/model credentials in Kubernetes.
     - Creating per-trial PostgreSQL schemas (`CREATE SCHEMA`): Rejected because production/dev application DB roles lack `CREATE SCHEMA` privileges outside `AGENTOS_DB_SCHEMA`.

2. **Thread-ACL-Enforced Redacted Trace Harvesting & 3-Layer Grading**
   - *Decision*:
     - `POST /api/evals/harvest` and `GET /api/evals/candidates` require `workspace_admin` AND verify `store._can_access_task_row(db, user, task_id, ws, owner)`, returning HTTP `404` on uninvited private threads of other members. Harvested prompts, titles, rubrics, and `recorded_tools` payloads pass through `redact_text` / `redact_value`, and any tool call touching `/memory/user/` or cross-thread `search_history(scope != "thread")` is excluded.
     - Trial scoring combines: (a) deterministic zero-token hard assertions (`expected_status`, `must_call_tools`, `forbid_tools`, `must_contain`, `must_not_contain`, `require_export`, `max_tool_failures`), (b) zero-output Gemini Decision `score` (`[0, 1]`) via `evaluate_workspace_decisions` whenever `case.rubric` is non-empty and a workspace `kind="decision"` connection is active, and (c) bounded single-turn read-only chat rubric fallback (or deterministic keyword-rubric fallback if chat judging errors) so scoring never crashes an eval run. Aggregates compute `pass@k` (`any(trials)`) and `pass^k` (`all(trials)`).

3. **Sticky `RolloutGate` (`agent_rollouts`) & Effective Model Resolution**
   - *Decision*:
     - Add `agent_rollouts(ws, agent, stable_version, candidate_version, canary_bps, auto_rollback, last_rollback_reason, last_rollback_version, last_rollback_at, updated)`.
     - `CURRENT_AGENTS` (`src/agentos/store_types.py`) resolves each Agent's `stable_version` (`COALESCE((SELECT ar.stable_version FROM agent_rollouts ar WHERE ar.ws = a.ws AND ar.agent = a.id), (SELECT MAX(version) FROM versions WHERE agent = a.id))`), while `LATEST_EDITOR_AGENTS` resolves `COALESCE(ar.candidate_version, ar.stable_version, MAX(version))` for `#edit/<id>` and `save_agent` field inheritance.
     - `save_agent` accepts optional `rollout_mode` (`"promote"` default, `"draft"`, or `"canary"`) and `canary_percent` (`0..100`): default `"promote"` sets `stable_version = new_version, candidate_version = NULL, canary_bps = 0`; `"draft"` keeps prior `stable_version` and sets `candidate_version = new_version, canary_bps = 0`; `"canary"` sets `candidate_version = new_version, canary_bps = canary_percent * 100`.
     - New thread creation (`store_submission.py`), `invite_thread_agent` (`store_threads.py`), and GitHub Channel task creation (`channels.py`) call `resolve_rollout_version(db, ws, agent_id, user_id=..., bucket_key=...)` (`SHA-256` modulo `10000` < `canary_bps`) and persist the chosen `version` into `tasks.version` and `task_agents.version`.
     - In `model_connections.resolve(db, ws, default, agent, version=None)`: when `version` matches `agent_rollouts.candidate_version` (or `exact_version=True` during Eval), resolve that exact version's model connection; otherwise resolve `stable_version`'s model connection—preserving existing `agent-configuration` behavior where historical threads inherit newly promoted `stable_version` model connections while preventing `0%` drafts from hijacking live threads.
     - In `Store.finish`, when a non-eval candidate-version Run queued at or after `agent_rollouts.updated` finishes in `('completed', 'failed')` and `auto_rollback = TRUE` and `canary_bps > 0`: if `cand_total >= 3`, `cand_failed >= 2`, `cand_fail_rate >= 0.5`, and (when `stable_total >= 2`) `cand_fail_rate > stable_fail_rate + 0.2`, atomically set `canary_bps = 0`, `last_rollback_reason = 'error_spike'`, `last_rollback_version = candidate_version`, `last_rollback_at = now`, and bump `agent_catalog_changed`.

## Risks / Trade-offs

- **[Risk] Long multi-trial (`k=5`) A/B evaluation runs occupying all Workers** → *Mitigation*: `Worker.once` always checks live user runs before claiming an eval run, and `evals.execute_claimed_eval_run` checks for newly queued live user runs between individual trials—yielding back to the user queue after committing the current trial if all sibling Workers are busy or in single-Worker mode!
- **[Risk] Pre-upload media check (`POST /api/files/check`) before `request_id` is assigned during an active canary** → *Mitigation*: When `canary_bps > 0` and `candidate_version` is active, preflight `check_selection` requires media compatibility on `stable_version` (and also `candidate_version` when `canary_bps == 10000`), while submission validates the exact bucketed version before creating the task.

## Migration Plan

1. Additive idempotent DDL in `src/agentos/schema.sql` (`ALTER TABLE tasks ADD COLUMN IF NOT EXISTS is_eval`, `CREATE TABLE IF NOT EXISTS agent_rollouts`, `eval_suites`, `eval_cases`, `eval_runs`, `eval_case_results`, and `pg_notify` triggers) runs automatically during `Store.initialize()` / Helm upgrade `--require-ready` within Schema Generation 2.
2. Existing workspaces without `agent_rollouts` rows fall back seamlessly via `COALESCE(..., MAX(version))` (`100%` stable traffic, zero behavior change).
