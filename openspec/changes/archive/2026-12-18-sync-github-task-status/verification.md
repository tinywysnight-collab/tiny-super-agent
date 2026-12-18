# Verification report for sync-github-task-status

Date 2026-12-18

## Summary

| Dimension | Result |
| --- | --- |
| Completeness | 6 of 6 tasks complete across three added requirements and six scenarios |
| Correctness | All three requirements covered by automated checks. See the case evidence below for the limits of live testing. |
| Coherence | Additive schema migration, authorized queries, existing channel lease and billing logic, bilingual workspace and existing task comparison preserved |

## Evidence by case

| Case | Result | Checks and limits |
| --- | --- | --- |
| GH-01 | Pass with controlled data | `tests/test_channels.py::test_github_lifecycle` exercises ambiguous closure, expiry before commit, a pending question, repeated polls and one notice. `tests/acceptance_ui.py::test_channels_admin_crud_yaml_member_view_and_channel_thread_ui` checks the list, Router, tree and bilingual thread state. A new remote PR and live model clarification were not created. |
| GH-02 | Pass | The same poller test upgrades a populated schema twice, retries a missing PR, reconciles an older issue and checks stable activity timestamps and IDs. Live polling resolved the three existing PRs. No unrelated history was imported. |
| GH-03 | Pass with controlled data | The lifecycle test exercises close, reopen and stale input for a PR and an issue. Access tests in `tests/test_channels.py` and `tests/test_trace_explorer.py` verify revocation. No remote repository was modified. Draft preservation during a live remote change was not separately exercised. |
| GH-04 | Pass | `tests/test_trace_explorer.py::test_run_report_is_ordered_scoped_and_distinguishes_partial_usage` covers selection order, one and multiple tasks, partial usage, private data and unauthorized access. `tests/acceptance_ui.py::test_execution_report_and_step_table` checks the run report, status, locale and link. The existing comparison suite also exercises the aggregate view. No additional paid model comparison was run. |
| GH-05 | Pass | The browser test checks two steps, tool failure, missing data and a 390 px viewport. `tests/test_trace_explorer.py::test_legacy_steps_use_matching_receipts_without_payloads` checks single-attempt fallback and excludes ambiguous history. A separate Chrome run verified the localized historical display and independent horizontal scrolling. |

## Live reconciliation

The Worker read the configured GitHub channel. PRs #7, #8 and #9 each displayed a stored GitHub state of `merged` and an unchanged Agent status of `completed`. The three execution counts stayed at 1, 0 and 0 respectively. Each thread gained one merge notice, with no duplicate after further polls and a Worker restart. The existing PR #7 receipts reproduced 11 model calls, 501,790 tokens, 34 tools, 4 tool failures and an estimated USD 0.3917594. No model execution was submitted for verification.

## Implementation and checks

The channel lease guards the state and message write in `src/agentos/channels.py`. The mapping is upgraded by `src/agentos/schema.sql` and `src/agentos/store.py`. Report queries reuse the authorization and billing logic in `src/agentos/trace_explorer.py` and `src/agentos/metering.py`. The step view consumes the current attempt in `src/agentos/static/observability.js`.

- `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/` and `uv build` passed.
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` passed 309 tests with 89% coverage. A PostgreSQL regression test emitted a Pydantic field attribute warning.
- `uv run pytest tests/acceptance_ui.py` passed 78 Chrome cases.
- `openspec validate sync-github-task-status --strict` and `openspec validate --all --strict` passed all 17 items (15 main specifications and both active changes) with zero failures or warnings after tightening requirement lengths in `add-watchdog` and enforcing ascending key order on `retry_details` updates in `src/agentos/channels.py`.
- The general live model test `tests/acceptance.py` was not run. The scoped verification used existing PRs, controlled transports and isolated database fixtures.

## Conclusion

Pass for the scoped change. No critical issues or open defects were found in these checks. Polling records observed changes. Intermediate transitions between observations and missing historical measurements cannot be reconstructed reliably.
