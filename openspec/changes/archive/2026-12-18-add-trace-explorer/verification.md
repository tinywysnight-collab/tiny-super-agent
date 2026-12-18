# Trace explorer verification

2026-12-18 · `feat/add-observability` · `spec-driven`

## Summary

| Dimension | Result |
| --- | --- |
| Completeness | 6 of 6 implementation tasks complete. Two added requirements and six scenarios have supporting evidence. |
| Correctness | Both requirements and all six scenarios passed with controlled fixtures. No requirements were renamed or removed. |
| Coherence | The task view and comparison share one summary function. The explorer and existing conversation inspector share the historical wait label. Both endpoints reuse workspace and conversation access rules. |

## Evidence

- **TE-01** — `src/agentos/trace_explorer.py:27-140` groups authorized matches by task before applying the page limit. The cursor uses the latest matching sequence. `tests/test_trace_explorer.py:66-166` covers title, Agent, receipt model, literal wildcard characters, IDs, state, time and pagination. One fixture places the oldest and newest runs in one task separated by ten other tasks. The first page contains ten distinct tasks and the second contains the remaining task. `tests/acceptance_ui.py:2658-2740` checks search, an empty result, reset, automatic expansion, navigation to an older trace and reload. The link uses the W3C trace ID and `src/agentos/static/workspace.js:1983-1991` locates the matching card.
- **TE-02** — `tests/test_trace_explorer.py:66-105` exercises anonymous and cross-workspace requests, a private task before and after invitation, a Channel grant and its revocation, and a mixed-access comparison. The dashboard privacy test also passed. The queries omit messages and diagnostic payloads. The API omits internal run IDs from the task and run metadata.
- **TE-03** — `src/agentos/trace_explorer.py:143-249` summarizes each task in selection order. `tests/test_trace_explorer.py:168-228` checks canonical timing, superseded attempts, unavailable spans, receipts, ingestion exclusion and price gaps. `src/agentos/static/trace_explorer.js:62-168` renders task controls and comparison columns. Chrome verified selection across searches and pages, a three-task comparison, language switching, removal, refresh, clearing and horizontal scrolling at 390 CSS pixels.
- **TE-04** — `tests/test_trace_explorer.py:107-130` submits an answer against the pending question, verifies the completed task leaves the waiting filter and checks that the list and comparison agree even when only the first trace matched. Same-title tasks remain separate. `tests/acceptance_ui.py:2658-2761` verifies that the expanded task updates when the answer is processed and the two runs appear in chronological order. The inspector displays the current task state above its history and distinguishes past waits from a pending question with `src/agentos/static/observability.js:440-510`. The status pills remain visible on a narrow screen.

## Original verification on 2026-12-17

The original implementation failed the new regressions for waiting tasks, duplicate rows and cross-page runs. Mobile testing exposed a clipped status column. After the fixes, dependency sync, Ruff, strict mypy, 306 tests with 89% overall coverage, 77 Chrome cases, the package build, asset checks and strict OpenSpec validation passed. The existing Pydantic field warning appeared once during the PostgreSQL storage suite. The trace explorer module reached 100% statement coverage. The published `testcases/add-trace-explorer.md` matches the change-local original. After the API restart the application served the verified assets, required authentication on both endpoints and reported a live Worker heartbeat.

The cases used isolated PostgreSQL schemas in `agentos_test` and controlled model events. The manual steps using a live model or an external repository were not performed. Test mappings simulated permission changes. A separate read-only metadata check of an existing development conversation confirmed that a completed task with two runs appears once, the historical wait is excluded by the current waiting filter, and totals match the comparison. No development conversation was submitted.

## Pre-archive verification on 2026-12-18

The spec-driven task tracker reported six completed tasks and no unavailable tracking files. Review mapped the two added requirements to the implementation and all six scenarios to TE-01 through TE-04. The new read routes use the existing authenticated workspace and synchronous store. The frontend reuses the conversation inspector and the existing localization and asset conventions. There were no modifications, removals, renames or unverified design checks.

| Case | Outcome and evidence |
| --- | --- |
| TE-01 | Passed. Chrome opened the older run by trace ID, including after a reload, and recovered from an empty result. An extra isolated API check returned 21 matching tasks on pages of 10, 10 and 1 in the expected order. |
| TE-02 | Passed. The isolated mapping tests covered invitation and revocation. An additional check removed a parent Channel grant and confirmed that a delegated child's previously visible trace disappeared from search and a mixed comparison returned 404 despite ordinary membership. |
| TE-03 | Passed. The three-task and cross-page browser comparisons retained their selections, order and language. The additional API check accepted 20 distinct tasks and rejected 21. The parent and child totals contained only their own runs. |
| TE-04 | Passed. The controlled reply used the pending question ID. The expanded task updated to completed, the old run showed a past wait, and the narrow viewport retained the status. List and comparison totals agreed. |

Dependency sync, Ruff, strict mypy, 306 tests, 77 Chrome cases, `tests/acceptance_retry.py`, build and strict OpenSpec validation passed. The suite reported 89% statement coverage and 100% for `src/agentos/trace_explorer.py`. The packaged files and versioned assets matched the checkout. The two additional API checks used disposable test schemas and are separate from the 306 tests.

The live check ran `uv run python tests/acceptance.py` against a separate loopback API and Worker sharing a temporary schema in `agentos_test`. The configured real model completed the fixed readiness request with one receipt, 3,989 input tokens and 3 output tokens. There were zero tool receipts, as expected for the empty tool selection. The explorer reported 3,992 tokens and its trace ID matched the thread trace. The test processes and temporary schema were removed.

The multi-run clarification, historical retention and access scenarios used controlled fixtures. We did not manually change external repository membership, ask a live model to recreate each scripted conversation or run an external tool. No development or UAT workspace was used for this pass.

## Assessment

No critical findings, warnings or suggestions remain for the two requirements. All implementation checks passed. The change is ready for archive.
