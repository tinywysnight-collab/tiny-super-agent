# Verification report for stabilize-native-rubric-rechecks

Verified on 2026-12-13. Archive remains on hold for owner testing.

| Dimension | Result |
| --- | --- |
| Completeness | 4 of 4 tasks completed. One added requirement and four scenarios covered in the [manual casebook](testcases.md). |
| Correctness | The controlled runs exercised all four scenarios. A live recheck of an existing correction produced a validated second grade and published the correction. |
| Coherence | The Worker uses native RubricMiddleware for iteration, structured verdicts and undercoverage handling. The original task checks, evidence, permission, retry and metering paths remain in use. No task-type branch, storage migration or new dependency was added. |

## Identify frozen rubric criteria consistently on recheck

### RC-01 Evaluate a correction using short identifiers

Passed. Two controlled runs returned a numeric limit of eight and corrected it to seven. Both received one initial grade, one revision and one passing recheck. The first used five checks and the other included a sixth pending-plan check. Both native verdict variants offered the same ordered identifiers and retained the full descriptions as quoted data. Public events carried ordinary labels. See `src/agentos/answer_verification.py:517`, `src/agentos/answer_verification.py:801` and `tests/test_rubric_rechecks.py:29`.

### RC-02 Resume an existing correction on a replacement Worker

Passed. After a controlled HTTP 503 the replacement Worker accepted a complete set of short references or an exact full checklist in separate cases. Each recovery called the model once, charged 31 input and 11 output tokens from the controlled receipt and published seven. Recovery reused iteration two. Tests include `tests/test_rubric_rechecks.py:85`, `tests/test_verification_retry_stages.py:83` and `tests/test_verification_retry.py:50`.

The five pilot Workers were restarted in sequence. Each reported a fresh heartbeat after the code change. The existing API stayed up. The initiating member's retry endpoint resumed the previously saved correction once. The new run continued the original task in the same thread.

| Live observation | Result |
| --- | --- |
| Original / previous / current run prefixes | `c7c137b2` / `7b289735` / `f800957b` |
| Model and operating point | GLM 5.4 Max, bound connection revision 5 |
| Assessment | Iteration two, satisfied. Fulfillment, Evidence, Contradiction, Scope and Task all passed. Final status was `passed` with reason `verified`. |
| Requests | 6 of 11 allowed, with 6 receipts and no new main generation, initial grade, revision, user turn or external tool call |
| Elapsed time | 750.286 seconds in verification, approximately 751 seconds end to end |
| Model usage | 296,541 input tokens including 129,728 cached, and 66,963 output tokens |
| Cumulative input allowance | 2,268,226 charged out of 5,000,000, leaving 2,731,774 |
| Retained evidence | 6 handed-off passages. The grader checked 5 of 7 distinct receipts using the retained filesystem. The two remaining receipts were outside this recheck's measured coverage. |
| Delivery | The original 10,456-character draft remained in history. The published 14,171-character correction matched the accepted checkpoint. Recovery state was cleared and no further retry was offered. |

The two older failures recorded only `criteria_mismatch`. Their precise list differences cannot be reconstructed. This successful run establishes that the saved correction obtained a usable native evaluation. It does not independently establish factual accuracy or exhaustive source coverage. The private provider reply is deliberately absent from the public log, so the exact representation chosen by this live model is unknown. Controlled responses prove both accepted representations.

### RC-03 Reject a changed or ambiguous list

Passed. Seven controlled variants covered reordered, duplicate, extra, missing, unknown, mixed and rewritten names. All retained eight until a valid recheck. Native undercoverage performed its own bounded retry and returned `rubric_incomplete` for a second omission. The other rejections recorded only bounded categories under `criteria_mismatch`. Both a saved revision and a saved recheck with inconsistent labels stopped before any provider request. See `src/agentos/answer_verification.py:786`, `src/agentos/answer_verification.py:1115` and `tests/test_rubric_rechecks.py:64`, `:102` and `:120`.

### RC-04 Retain a negative decision and enforce recovery rights

Passed. The nonmember received HTTP 404. The initiating member received HTTP 200 and a duplicate attempt received HTTP 409. The single second grade returned a contradiction. Eight remained visible without another revision or retry. The negative paths and authorization checks are covered by `tests/test_rubric_rechecks.py:85` and `tests/test_verification_retry.py:83`.

## Verification methods

- Before implementation, all 13 new controlled regression cases failed. A further test exposed a premature revision request on a damaged saved list. All 14 now pass. The targeted grading and recovery selection passed 141 tests.
- All 12 controlled acceptance variants passed using the actual FastAPI routes through ASGI transport, fresh SQLite stores, replacement Worker instances and scripted HTTP responses. The controlled cases used authenticated API calls in place of manual browser clicks. The pilot used separate OS processes and the authenticated API. No UI changes were required.
- The isolated browser check ran `uv run python tests/acceptance.py http://127.0.0.1:57596` on a fresh temporary database while port 5184 remained available for the pilot. The real GLM 5.4 response contained READY with 4,479 input tokens, 4 output tokens and no tool calls.
- `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/`, `uv build`, `git diff --check` and `openspec validate stabilize-native-rubric-rechecks --strict` passed. The wheel contains the exact updated Worker module.
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` passed all 1,151 tests with 94% overall coverage and 95% for `answer_verification.py`.

## Assessment

All four behavior scenarios passed. No critical issues, warnings or suggestions remain in scope. This verification leaves the change active for owner testing.

## Archive verification on 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | 4/4 tasks, 1 requirements and 4 scenarios reviewed. OpenSpec strict validation passed. |
| Correctness | Pass | RC-01 through RC-04 reviewed against the current code, controlled regressions and applicable prior records. |
| Coherence | Pass | Frozen criteria are matched by their trusted identifiers on a recheck. Ambiguous criteria are blocked. |

Implementation inspected in `src/agentos/answer_verification.py`. Regression coverage includes `tests/test_rubric_rechecks.py`.

At revision `153dcb3`, locked dependency sync, Ruff, strict mypy and package build passed. The complete suite passed 1,240 tests with 94% coverage. All 121 cases in `tests/acceptance_ui.py` passed. Isolated `tests/acceptance.py` ran on port 62527 with a fresh API, Worker and database. One real glm-5.4 receipt recorded 4,484 input tokens, 3 output tokens and zero tool calls.

The manual casebook was checked against the current implementation. The checks above were automated. The original manual journeys were not individually repeated during this pass. Earlier measurements remain historical. No blocking implementation findings for archive. This decision does not authorize production promotion.
