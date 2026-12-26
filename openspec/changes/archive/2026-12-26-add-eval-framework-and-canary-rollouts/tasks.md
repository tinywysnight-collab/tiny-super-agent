# Tasks

Manual end-to-end acceptance cases are documented in [testcases.md](testcases.md) (`EV-01` through `EV-06`).

## 1. Schema, Sticky `RolloutGate` Canary Bucketing, Historical Rollback, and Error-Spike Auto-Pause

- [x] 1.1 Add additive idempotent DDL for `tasks.is_eval`, `agent_rollouts`, `eval_suites`, `eval_cases`, `eval_runs`, `eval_case_results`, and `pg_notify` triggers in `src/agentos/schema.sql` and document them in `docs/DATABASE.md`; implement `resolve_rollout_version`, `CURRENT_AGENTS` / `LATEST_EDITOR_AGENTS`, `save_agent` release-mode (`promote`, `draft`, `canary`) and `PUT /api/agents/{id}/rollout` one-click rollback, sticky thread/Channel bucketing across `store_submission.py`, `store_threads.py`, `channels.py`, `media_policy.py`, and `model_connections.resolve`, `NOT COALESCE(t.is_eval, FALSE)` filtering across user/trace/memory queries, and `Store.finish` automatic error-spike canary pause; verify sticky rollout, rollback, and auto-pause tests in `tests/test_evals_and_rollouts.py` (`EV-04`, `EV-05`).

## 2. Cold-Start Seed Suites, Redacted Trace Harvesting, Hermetic Worker `pass^k` Runner, and 3-Layer Graders

- [x] 2.1 Implement `src/agentos/evals.py` and `src/agentos/eval_api.py` (wired into `src/agentos/api.py`, `src/agentos/runtime.py`, and `src/agentos/deep_execution.py`) providing 5 idempotent cold-start seed benchmark packs, thread-ACL-enforced redacted trace harvesting (`POST /api/evals/harvest`) and failure-candidate inbox (`GET /api/evals/candidates`), hermetic `is_eval = TRUE` Worker trial execution (`live` and `recorded` tool modes, read-only `/memory/` `seed_files` overlays, live user-queue priority yielding, and post-trial cleanup), and 3-layer grading (hard assertions, zero-output `gemini_decision` `score`, and read-only chat rubric fallback with `pass@k` and `pass^k`); verify dataset, harvesting ACL/redaction, A/B execution, and `pass^k` scoring tests in `tests/test_evals_and_rollouts.py` (`EV-01`, `EV-02`, `EV-03`).

## 3. Bilingual `#evals` Workspace View, Trace Harvest Shortcut, and `#agent/<id>` Rollout Controls

- [x] 3.1 Create `src/agentos/static/evals.js` and update `src/agentos/static/workspace.js`, `src/agentos/static/trace_explorer.js`, `src/agentos/static/strings.js`, `src/agentos/static/workspace.css`, and `src/agentos/static/index.html` to deliver the localized EN/`zh-CN` `#evals` benchmark workspace (seed import, candidate inbox, suite/case editor, single and A/B version/model comparison runner, `pass@k` / `pass^k` report, and one-click promote/canary actions), Trace Explorer and thread "Save as Eval Case" controls, `#edit/<id>` release-mode selector, and `#agent/<id>` Version & Rollout panel preserving unsaved drafts across language switches; verify browser E2E coverage in `tests/test_e2e_browser.py` (`EV-06`).

## 4. Full-Suite Integration Verification

- [x] 4.1 Register `tests/test_evals_and_rollouts.py` and `eval*.py` / `evals.js` domain rules in `tests/qa_catalog.py`, run `ruff check`, `mypy --strict src/`, `uv run python scripts/qa.py full`, `openspec validate --all --strict`, and `uv build --wheel --offline`, and confirm zero regressions across all 8 QA domains (`EV-01`..`EV-06`).

## Workflow follow-up

- Verify all completed scenarios against the running product, publish `testcases/add-eval-framework-and-canary-rollouts.md` in `testcases/README.md`, sync delta specs, archive the change, perform a 4-angle post-change codebase rescan and fix any discovered bugs, deploy to `minikube` `dev`, and refresh the HTML code review & benchmark report.
