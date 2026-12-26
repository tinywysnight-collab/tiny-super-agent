# Verification Report: `harden-eval-reproducibility-and-guardrails`

### Summary

| Dimension | Status |
| --- | --- |
| Completeness | 6/6 tasks complete, 3/3 modified requirements covered |
| Correctness | 3/3 modified requirements and 6/6 scenarios verified |
| Coherence | Design decisions followed, zero third-party dependency changes |

### Automated & E2E Evidence

- `ruff check src/ tests/ scripts/`: `All checks passed!`
- `mypy --strict src/`: `Success: no issues found in 70 source files`
- `openspec validate --all --strict`: `27 passed, 0 failed`
- `uv build --wheel --offline`: built `dist/agentos_workspace-0.1.0-py3-none-any.whl`
- `python scripts/qa.py full`: **`969/969 passed, 0 failed` in `205.99s` (`87%` coverage across `28,914` statements)**

### Requirement & Manual Case Coverage (`EVR-01` .. `EVR-04`)

1. **`EVR-01` — Frozen Case Snapshots & Post-Delete Thread-ACL Preservation (`src/agentos/schema.sql`, `src/agentos/evals.py`, `tests/test_eval_reproducibility_and_guardrails.py::test_evr01_frozen_case_snapshots_survive_mid_run_edits_deletes_and_preserve_member_acl`, `tests/test_e2e_browser.py`)**:
   - Verified `start_eval_run` snapshots selected cases with SHA-256 `case_digest` and `suite_digest` into `eval_runs.case_snapshots`, `execute_claimed_eval_run` executes all `k` trials from frozen snapshots even after concurrent `PUT /api/evals/cases/{id}` mutations and `DELETE /api/evals/cases/{id}` deletions, and non-admin member reads (`GET /api/evals`, `GET /api/evals/runs/{id}`) preserve private harvested thread-ACL exclusions after source case deletion.
2. **`EVR-02` — Pinned Model Connection Revisions Across Explicit and Bound Targets (`src/agentos/evals.py`, `tests/test_eval_reproducibility_and_guardrails.py::test_evr02_pinned_model_connection_revisions_across_explicit_and_bound_targets`)**:
   - Verified `_normalize_eval_target` pins `model_revision`, `model_revision_pinned = True`, `protocol`, `context_window`, and `resolved_connection` for both explicit `model_connection` overrides and Agent-bound or workspace-default connections, trials invoke the exact pinned revision despite concurrent `PUT /api/model-connections/{id}` updates, and removed pinned revisions fail explicitly with `pinned_model_revision_unavailable`.
3. **`EVR-03` — Calibrated Decision Judge Confidence & Fail-Closed `inconclusive` Rubric Verdicts (`src/agentos/evals.py`, `src/agentos/static/evals.js`, `src/agentos/static/strings.js`, `tests/test_eval_reproducibility_and_guardrails.py::test_evr03_low_confidence_decision_escalation_and_fail_closed_inconclusive_rubric`)**:
   - Verified `Gemini Decision` rubric scores with `confidence < min_judge_confidence` (`0.60` default) escalate automatically to `_chat_fallback_rubric_score`, stop-word-only rubrics return `0.0` instead of `1.0` in `_heuristic_rubric_fallback`, unjudged rubric trials record `judge_source = "inconclusive"` and `passed = False`, and `compute_eval_summary` + `#evals` surface `trials_inconclusive` and localized `Inconclusive` badges.
4. **`EVR-04` — Agent Editor External-Write Approval Advisory (`src/agentos/static/workspace.js`, `src/agentos/static/strings.js`, `src/agentos/static/workspace.css`, `tests/test_e2e_browser.py::test_e2e_mcp_discovery_and_live_tool_call`)**:
   - Verified `#new` and `#edit/{id}` keep `[data-approval-write-warning]` hidden for read-only MCP tools, reveal the localized EN/`zh-CN` risk banner without losing unsaved drafts when non-read-only external tools are selected under `approval_policy = "none"`, and switch `approval_policy` to `"external_writes"` in one click via `[data-apply-external-writes-approval]`.

### Issues by Priority

- **CRITICAL**: None.
- **WARNING**: None.
- **SUGGESTION**: None.

### Final Assessment

All checks passed. Ready for archive.
