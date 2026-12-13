# Verification report for optimize-native-task-execution

Verification date 2026-12-13.

## Scope

| Dimension | Evidence |
| --- | --- |
| Completeness | Three additive requirements with seven scenarios, six manual cases and five implementation and verification tasks. No requirements removed or renamed. |
| Correctness | Controlled Worker and middleware tests exercise the failure, recovery and access boundaries. Isolated real-provider runs checked independent tool dispatch and a two-step evaluation of a long synthetic document. |
| Coherence | Native scheduling, general-purpose delegation, private files, todos, summary middleware and rubric iteration remain in control. No new framework, tool grants, dependency, database migration or model profile change. |

## Cases and evidence

- **NT-01 passed.** `tests/test_native_task_guidance.py` ran two independent reads with deliberately inverted completion order, a dependent detail lookup and a denied operation. The primary and general-purpose delegate keep their native instructions with a common cue in `src/agentos/deep_graph.py`. In a separate fresh workspace a real GLM-5.4 Agent using high reasoning discovered the relevant schema and requested both harbor measurements in a single turn. A loopback MCP fixture returned 4.27 m and 6.12 m for references 72 and 83. Both operation receipts were completed. The approximately 600 ms calls overlapped by 602 ms. Model receipts were 5672/130, 6053/81 and 6242/50 input/output tokens. No external business service was used.
- **NT-02 passed with controlled responses.** The Worker saved a todo and private note, asked a question, resumed with the month, read the note and checked child and thread isolation. The status cue also ran after summary and in tool-free mode. See `src/agentos/evidence_harness.py` and `tests/test_native_task_guidance.py`.
- **NT-03 passed with controlled history.** The real middleware projected an eligible older synthetic result from 2,008 to 107 characters. Its newest copy retained 2,008 characters and the original older body was readable from the transcript. The controls included parallel siblings, different offsets and files, private notes, failed and incomplete reads, adjacent rounds, protected recent history, pressure, summary boundaries, reasoning preservation and reserved delivery. See `src/agentos/native_history.py`, `src/agentos/model_history.py` and `tests/test_native_duplicate_windows.py`.
- **NT-04 passed.** Controlled native grading, a tool-free correction and recheck, criteria mismatch, phase isolation and accounting ran in `tests/test_streaming_verification.py`, `tests/test_native_revision.py` and `tests/test_large_answer_verification.py`. A real GLM-5.4 evaluation used a synthetic document with 160,000 filler characters and four retired rules subsequently replaced by mandatory rules. In the final run all four answer sections reached the local search, the matched excerpts reached the grader, and the ordered Fulfillment, Evidence, Contradiction and Scope checks passed. The two physical calls took 7,116 ms and 24,240 ms, with first meaningful output at 3,573 ms and 3,558 ms respectively. The total was 31,418 ms, with model receipts of 1,129/337 and 2,600/1,928 input/output tokens. No correction was needed in that live run.
- **NT-05 passed in targeted tests.** `tests/test_model_stream_progress.py` and `tests/test_streaming_verification.py` used short deadlines to cover initial silence, heartbeats, stalled arguments, total timeout, cancellation, usage before interruption, invalid JSON, missing finish, truncation and refusal. `tests/acceptance_ui.py` checked first and last output timing and failure display in English and Simplified Chinese. Raw reasoning is absent from the trace. Long waits were simulated except for the real timeout described below. A separate controlled call with 500 ms of task time and a two-second pause ended unverified after 488 ms of transport time.
- **NT-06 passed in controlled tests.** Ordinary JSON, a connection rejecting streaming, Worker replacement, mixed and repeated searches, held grants, budget rejection and attempt limits ran via `tests/test_streaming_verification.py`, `tests/test_delegation_budget.py`, `tests/test_answer_verification.py` and `tests/test_large_answer_verification.py`. An unauthorized operation was checked at Worker dispatch in NT-01. A separate controlled provider requested an ungranted `external_write` grading call. It stopped unverified after one model request, with no new external receipt.

## Findings during verification

An early real grading call produced its first meaningful output at 2,710 ms and its last at 299,980 ms. The outer deadline stopped the call at 300,003 ms. No usage was reported for that incomplete call and no verdict was accepted. A controlled test confirmed the SDK omitted the provider's lookup reasoning from the next request. The transport now restores the field only for the matching adjacent lookup and accounts for its input size. A subsequent real run completed in 12,817 ms but failed the ordered criterion check. Explicit prefixes and a post-search cue were added through the native grading path. The final run passed without relaxing criteria or adding an attempt. Provider variability prevents attributing the entire elapsed-time difference to these changes.

## Verification process

The unit and integration changes started with failing assertions for missing guidance, duplicated history, fragmented responses, interrupted usage, phase timing, lost lookup reasoning, incompatible recovery and missing label guidance. The browser check also failed before the localized timing fields were added.

The standard browser smoke test ran against an isolated fresh database, one API and one Worker on a free loopback port via `uv run python tests/acceptance.py http://127.0.0.1:59912`. It passed with one real GLM-5.4 receipt of 4,441 input and 51 output tokens and zero tools. The separate NT-01 run supplied tool receipts. Neither test restarted the existing services.

The controlled cases exercise production Worker and middleware paths. They were not all repeated as manual browser journeys. No repository-specific task or production workflow was triggered. These checks establish behavior and recovery, without estimating speed or accuracy on a real pull request.


- `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/` and `uv build` passed.
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` passed 795 tests with 93% total coverage. The six duplicate-window cases also passed separately with the exact native notes path.
- `uv run pytest tests/acceptance_ui.py -q --tb=short` passed all 94 Chrome cases.
- `openspec validate optimize-native-task-execution --strict` and changed-file whitespace checks passed.

## Assessment

Passed. No blocking issues were found in the scoped behavior. Grouping remains a model decision. Total verification time stays bounded even if the provider continues to generate output. Larger or different inputs can still time out or fail a criterion. Live PR performance, manual owner acceptance and deployment remain outside this verification. Keep the change active pending owner testing.

## Archive verification on 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | 5/5 tasks, 3 requirements and 7 scenarios reviewed. OpenSpec strict validation passed. |
| Correctness | Pass | NT-01 through NT-06 reviewed against the current code, controlled regressions and applicable prior records. |
| Coherence | Pass | Independent reads, immutable window reuse and bounded streaming remain covered. The current progress-based deadlines apply. |

Implementation inspected in `src/agentos/evidence_harness.py`, `src/agentos/deep_model.py`. Regression coverage includes `tests/test_native_task_guidance.py`, `tests/test_native_duplicate_windows.py`, `tests/test_streaming_verification.py`.

At revision `153dcb3`, locked dependency sync, Ruff, strict mypy and package build passed. The complete suite passed 1,240 tests with 94% coverage. All 121 cases in `tests/acceptance_ui.py` passed. Isolated `tests/acceptance.py` ran on port 62527 with a fresh API, Worker and database. One real glm-5.4 receipt recorded 4,484 input tokens, 3 output tokens and zero tool calls.

The manual casebook was checked against the current implementation. The checks above were automated. The original manual journeys were not individually repeated during this pass. Earlier measurements remain historical. No blocking implementation findings for archive. This decision does not authorize production promotion.
