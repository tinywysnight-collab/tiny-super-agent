# Verification report for scale-native-grader-budget

Verified on 2026-12-13 in isolated workspaces. The change remains open for owner testing.

| Dimension | Status |
| --- | --- |
| Completeness | Four tasks, two added requirements, five scenarios |
| Correctness | Both requirements and all five scenarios passed |
| Coherence | Matches the design and existing native rubric, ledger and recovery paths |

## Scale native verification to completed main Agent turns

- **GB-01 Count effective main Agent turns** passed. The isolated eight-turn task included a parallel pair and a final answer. Eight business lookups still yielded a five-request ceiling. The real nested graph test in `tests/test_native_parallel_children.py` recorded three root decisions and eight child responses with and without provider compatibility fallback. `tests/test_grader_budget.py` covered failed requests, incomplete output, irrelevant stages and missing usage. See `src/agentos/deep_model.py:765` and `src/agentos/answer_verification.py:366`.
- **GB-02 Scale the inspection allowance and stop early** passed. The local provider observed the numbers below. The last request exposed only the verdict. A tool proposal on the ninth request left the answer unverified and did not issue request ten. A separate early verdict needed only two requests. The 50-turn boundary used seeded receipts in a temporary database. See `src/agentos/verification_search.py:127`, `src/agentos/verification_search.py:160` and `src/agentos/answer_verification.py:454`.
- **GB-03 Keep the frozen allowance across recovery and recheck** passed. In the isolated recovery task the provider paused the eighth request. We terminated that test Worker and advanced the test lease to expiry in the temporary database. The replacement sent only the ninth request. There were nine reservations, eight usage receipts and no inherited evidence credit. A separate revision used two grading sends, one tool-free correction and a fresh nine-send grading round. The revised result passed only after new reads. Additional lease, legacy candidate, retry, authorization, cooldown, deadline, context and budget checks ran through `tests/test_grader_budget.py`, `tests/test_lookup_retry_limits.py`, `tests/test_native_verifier_boundaries.py` and `tests/test_delegation_budget.py`. See `src/agentos/answer_verification.py:384`, `src/agentos/answer_verification.py:585`, `src/agentos/answer_verification.py:772` and `src/agentos/deep_execution.py:226`.

| Main turns | Available inspection steps | Physical requests including verdict | Scripted grader tokens |
| ---: | ---: | ---: | ---: |
| 3 | 3 | 4 | 100 |
| 8 | 4 | 5 | 125 |
| 17 | 8 | 9 | 225 |
| 17 with early verdict | 8 | 2 | 50 |
| 24 | 12 | 13 | 325 |

## Batch native file inspections within the available steps

- **GB-04 Continue inspecting after sixteen native file operations** passed. Sixteen listings and a subsequent read used two steps and one verdict. One receipt received credit. The grader made no external calls. See `src/agentos/verification_search.py:173` and `tests/test_grader_budget.py`.
- **GB-05 Reject an oversized single batch before dispatch** passed. A single batch of seventeen listings recorded one model request, zero executed file operations and no verified source. `tests/test_evidence_overflow.py` checks atomic rejection. Citation, answer section and grep limits are independent of the batch size.

## Checks and scope

- The fail-first run reproduced the old four-send ceiling, cumulative file gate and missing child attribution. All 67 focused tests passed on the final assertions.
- Ten tasks passed on an isolated API and Worker at port 55096 with a scripted model and local read-only MCP server. Chrome confirmed eight reads and nine grading requests in the localized execution log. Request usage in the table is synthetic.
- `uv run python tests/acceptance.py http://127.0.0.1:54816` passed in another fresh workspace with GLM-5.4. Its ordinary conversation reported 4,441 input tokens, 15 output tokens and no tool calls. The real model check covers the application path only. The grading scenarios used controlled responses.
- `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/`, `uv build` and strict OpenSpec validation passed. All four modified runtime modules matched the wheel and source distribution byte for byte.
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` passed 922 tests in 149.37 seconds with 93% coverage. The focused rerun included the final zero-dispatch assertion and recovery test cleanup.
- No critical issues or warnings were found. The ratio is a starting policy. These checks establish budget behavior and do not measure accuracy or latency on an actual pull request. The existing workspace services were left running unchanged.

## Archive verification on 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | 4/4 tasks, 2 requirements and 5 scenarios reviewed. OpenSpec strict validation passed. |
| Correctness | Pass | GB-01 through GB-05 reviewed against the current code, controlled regressions and applicable prior records. |
| Coherence | Pass | Frozen allowances and recovery remain in force. Equal effective turns with a four-request floor supersede the half-turn formula. The single-batch ceiling was removed. |

Implementation inspected in `src/agentos/answer_verification.py`, `src/agentos/verification_search.py`. Regression coverage includes `tests/test_grader_budget.py`, `tests/test_verification_retry_stages.py`.

At revision `153dcb3`, locked dependency sync, Ruff, strict mypy and package build passed. The complete suite passed 1,240 tests with 94% coverage. All 121 cases in `tests/acceptance_ui.py` passed. Isolated `tests/acceptance.py` ran on port 62527 with a fresh API, Worker and database. One real glm-5.4 receipt recorded 4,484 input tokens, 3 output tokens and zero tool calls.

The manual casebook was checked against the current implementation. The checks above were automated. The original manual journeys were not individually repeated during this pass. Earlier measurements remain historical. No blocking implementation findings for archive. This decision does not authorize production promotion.
