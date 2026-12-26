# Tasks

Manual end-to-end acceptance cases for this change are documented in [testcases.md](testcases.md) (`EVR-01` through `EVR-04`).

## 1. Frozen Case Snapshots & Pinned Model Revisions (`EV-01`, `EV-02`)

- [x] 1.1 Add idempotent `eval_runs.case_snapshots JSONB NOT NULL DEFAULT '[]'::jsonb` and `eval_case_results.case_digest TEXT NOT NULL DEFAULT ''` DDL in `src/agentos/schema.sql`, snapshot selected cases with canonical SHA-256 `case_digest` and `suite_digest` at `start_eval_run`, execute trials strictly from frozen `case_snapshots` across Worker preemption and recovery while preserving non-admin harvested thread-ACL checks after source `eval_cases` deletion, and verify via `tests/test_eval_reproducibility_and_guardrails.py` (manual case `EVR-01`).
- [x] 1.2 Pin `model_revision`, `model_revision_pinned`, `protocol`, `context_window`, and `resolved_connection` in `_normalize_eval_target` across both explicit `model_connection` selections and Agent-bound or workspace-default connections, bind trials in `_create_ephemeral_eval_trial_sync` strictly to the pinned revision (failing explicitly with `pinned_model_revision_unavailable` when a pinned revision is removed), and verify via `tests/test_eval_reproducibility_and_guardrails.py` (manual case `EVR-02`).

## 2. Calibrated Rubric Confidence & Fail-Closed `inconclusive` Grading (`EV-03`)

- [x] 2.1 Gate `Gemini Decision` rubric scores on `min_judge_confidence` (default `0.60`), escalating low-confidence Decision scores to `_chat_fallback_rubric_score`, remove the empty-term `1.0` floor in `_heuristic_rubric_fallback`, mark unjudged rubric trials `judge_source = "inconclusive"` with `passed = False`, aggregate `trials_inconclusive` and `judge_sources` in `compute_eval_summary`, and verify via `tests/test_eval_reproducibility_and_guardrails.py` (manual case `EVR-03`).
- [x] 2.2 Render localized `Inconclusive` verdict badges (`is-inconclusive`), `trials_inconclusive` KPI telemetry, pinned target revision badges, and suite digest labels in `src/agentos/static/evals.js`, `src/agentos/static/strings.js`, and `src/agentos/static/workspace.css`, and verify EN/`zh-CN` rendering in `tests/test_e2e_browser.py` (manual case `EVR-03`).

## 3. Agent Editor External-Write Approval Advisory & Full Verification

- [x] 3.1 Add a non-intrusive DOM-synced localized risk advisory (`data-approval-write-warning`) with a one-click `external_writes` button (`data-apply-external-writes-approval`) in `src/agentos/static/workspace.js` and `src/agentos/static/strings.js` whenever `approval_policy` is `"none"` and any non-read-only external MCP or plugin tool is checked in `#new` or `#edit/{id}`, refresh static cache-busting asset hashes in `src/agentos/static/index.html`, and verify via Playwright E2E in `tests/test_e2e_browser.py` (manual case `EVR-04`).
- [x] 3.2 Run `ruff check`, `mypy --strict src/`, `openspec validate --all --strict`, `scripts/qa.py full`, and `uv build` to verify zero regressions across all 8 product domains (`EVR-01` through `EVR-04`).

## Workflow follow-up

- Record verification outcomes in `verification.md`, publish `testcases.md` to `testcases/harden-eval-reproducibility-and-guardrails.md`, and link it in `testcases/README.md`.
- Sync delta specs into `openspec/specs/`, archive the change, update `DISCUSSIONS.md`, and deploy the verified release to `minikube` `dev`.
