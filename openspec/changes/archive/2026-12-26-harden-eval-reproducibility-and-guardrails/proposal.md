# Proposal

## Why

An independent post-`24fa3b3` code and harness review identified three evaluation reproducibility and release-gate trustworthiness gaps (`EV-01`, `EV-02`, `EV-03`) plus an Agent editor policy-visibility gap when granting external write tools under the default `approval_policy="none"`. Resolving these before using `#evals` as an automated release gate ensures A/B trials never drift across mid-run case edits, model connection updates, or unverified heuristic fallback scores.

## What Changes

- **Freeze immutable evaluation case snapshots per run (`EV-01`)**: Add an additive `case_snapshots JSONB NOT NULL DEFAULT '[]'::jsonb` column on `eval_runs` (and `case_digest` metadata on `eval_case_results` / `eval_runs.summary`). Snapshot selected cases and their SHA-256 digests at `start_eval_run` so Worker preemption, recovery, or concurrent case edits and deletions never alter an in-flight evaluation run's inputs or preserve stale thread-ACL checks after source case deletion.
- **Pin model connection revisions across explicit and bound evaluation targets (`EV-02`)**: Record the resolved `model_revision`, `protocol`, and `context_window` on `target_a` and `target_b` at `start_eval_run` for both explicit `model_connection` overrides and Agent-bound or workspace-default connections. Bind each trial strictly to its pinned revision and fail explicitly (`pinned_model_revision_unavailable`) if a pinned revision becomes unusable rather than drifting to `current_revision`.
- **Enforce calibrated Decision judge confidence and fail-closed `inconclusive` rubric semantics (`EV-03`)**: Escalate low-confidence `Gemini Decision` rubric scores (`confidence < min_judge_confidence`, default `0.60`) to the non-closing multi-protocol chat judge fallback (`openai`, `anthropic`, `gemini`). When all model judges are unavailable on a rubric-enabled case, record diagnostic heuristic coverage with `judge_source = "inconclusive"` and `passed = False` (removing the empty-term `1.0` floor) and surface localized `Inconclusive` badges and counts in `#evals`.
- **Surface an external-write approval advisory in the Agent editor**: Display a localized inline risk notice (`data-approval-write-warning`) with a one-click switch to `external_writes` in `#new` and `#edit/{id}` whenever `approval_policy` is `"none"` and one or more non-read-only external MCP or plugin tools are selected, preserving existing API defaults and unsaved form edits.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `agent-evaluations`: Freeze per-run case snapshots and SHA-256 digests, pin target `model_revision` across explicit and bound connections, escalate low-confidence Decision rubric scores to the secondary chat judge, and mark unjudged rubric trials `inconclusive` (`passed = False`).
- `agent-configuration`: Display a localized inline risk advisory and one-click `external_writes` recommendation in the Agent editor whenever non-read-only external tools are selected while `approval_policy` is `"none"`.

## Impact

- **Database & Schema**: Additive idempotent `ALTER TABLE eval_runs ADD COLUMN IF NOT EXISTS case_snapshots JSONB NOT NULL DEFAULT '[]'::jsonb` and `ALTER TABLE eval_case_results ADD COLUMN IF NOT EXISTS case_digest TEXT NOT NULL DEFAULT ''` in `src/agentos/schema.sql`.
- **Backend Runtime**: `src/agentos/evals.py` (`start_eval_run`, `_normalize_eval_target`, `_create_ephemeral_eval_trial_sync`, `score_eval_trial`, `_chat_fallback_rubric_score`, `_heuristic_rubric_fallback`, `compute_eval_summary`, `execute_claimed_eval_run`, `get_eval_run_detail`, `list_eval_runs`).
- **Workspace UI & Localization**: `src/agentos/static/evals.js`, `src/agentos/static/workspace.js`, `src/agentos/static/strings.js`, `src/agentos/static/style.css`, and `src/agentos/static/index.html` asset fingerprints.
- **Dependencies**: Zero changes to `pyproject.toml`, `uv.lock`, or `SYSTEM_TOOL_NAMES` (22 tools).
