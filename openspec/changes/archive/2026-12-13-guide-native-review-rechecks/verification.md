# Verification report for guide-native-review-rechecks

Verified on 2026-12-13.

| Dimension | Outcome |
| --- | --- |
| Completeness | 3/3 tasks complete, one modified requirement and one added requirement. No removals or renames. |
| Correctness | Both requirements covered by automated checks. Controlled end-to-end delivery and live evaluator checks passed. The manual variants below were not all replayed in a browser. |
| Coherence | Uses the existing coverage events, scoped guards and delivery policy, Deep Agents RubricMiddleware and its public grader middleware hook. No dependency, credential, schema, pricing or model setting change. |

## Cases and evidence

- NR-01 passed in the Worker and controlled product checks. In an isolated API and Worker with local MCP, a scripted model produced three missed saved-result lookups. Streaks were 0, 1, 2, 3. The next normal request had tools and the decision prompt. An ordinary answer passed with one original MCP call and no forced event. Chrome displayed the English and Simplified Chinese logs. The Worker tests also covered a plan update followed by fresh evidence, a normal answer after an inconclusive fourth batch and an eligible correction followed by a passing recheck. See `src/agentos/evidence_harness.py:264`, `:768` and `tests/test_native_context.py:121`.
- NR-02 passed in controlled tests. The excess operation was never dispatched. The recorded streak at forced synthesis was four, followed by a tool-free request. Legacy, lease, rate-limit, turn and cycle controls were checked in the regression suite. See `src/agentos/evidence_harness.py:822`, `tests/test_review_harness.py` and `tests/test_harness_review_followups.py`. The combined native lease replacement and 429 path was not separately replayed in a running browser.
- NR-03 passed with real GLM-5.4 in temporary databases and synthetic evidence. A single-section answer used 1,031/165 and 1,705/1,205 input/output tokens in 19.08 seconds. A four-section answer used 1,077/365 and 2,245/9,057 in 112.70 seconds. Both offered search alone first and the structured verdict alone second. Both delivered complete excerpts, checked receipt 1 and passed. Optional direct verdicts and fresh searches after correction ran with scripted providers. See `src/agentos/verification_search.py:37`, `src/agentos/answer_verification.py:480` and `tests/test_native_revision.py:106`.
- NR-04 passed with controlled provider responses. Incomplete queries spent one request. Mixed and parallel calls and repeated searches remained unverified. Access changes, lost leases, changed source data and exhausted budgets could not authorize another send. See `tests/test_large_answer_verification.py` and `tests/test_counterevidence_search.py`. Failure injection used HTTP transports and isolated stores instead of a live credential revocation or an external provider fault.

## Verification process

- Before implementation, 12 targeted tests failed. Subsequent live probes exposed speculative alternative terms and confusion between criterion and answer numbers. Additional failing checks drove explicit section IDs, literal-match guidance and short-circuiting an unusable verdict request. Regression caught a premature delivery flag on blocked requests. Delivery is now recognized after a successful exchange.
- Locked sync, Ruff, strict mypy, full pytest with coverage and package build passed. 762 tests passed with 93% coverage. OpenSpec strict validation passed.
- `tests/acceptance.py` passed against a temporary API and Worker on a free loopback port. A real GLM receipt recorded 4,389 input and 3 output tokens, with no tool calls for the smoke question. The NR-01 fixture supplied separate MCP evidence.

## Assessment

No critical issues or warnings were found in the checked scope. Suggested follow-up is a matched real PR replay. Live synthetic samples demonstrate successful retrieval and grading, without establishing speed or accuracy on PR #2. The existing pilot processes were left running unchanged during this change. The change remains active for owner testing.

## Archive verification on 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | 3/3 tasks, 2 requirements and 8 scenarios reviewed. OpenSpec strict validation passed. |
| Correctness | Pass | NR-01 through NR-04 reviewed against the current code, controlled regressions and applicable prior records. |
| Coherence | Pass | The focused recheck remains available. Native file inspection and frozen round allowances supersede the two-request lookup protocol. |

Implementation inspected in `src/agentos/evidence_harness.py`, `src/agentos/answer_verification.py`. Regression coverage includes `tests/test_harness_review_followups.py`, `tests/test_native_context.py`, `tests/test_grader_budget.py`.

At revision `153dcb3`, locked dependency sync, Ruff, strict mypy and package build passed. The complete suite passed 1,240 tests with 94% coverage. All 121 cases in `tests/acceptance_ui.py` passed. Isolated `tests/acceptance.py` ran on port 62527 with a fresh API, Worker and database. One real glm-5.4 receipt recorded 4,484 input tokens, 3 output tokens and zero tool calls.

The manual casebook was checked against the current implementation. The checks above were automated. The original manual journeys were not individually repeated during this pass. Earlier measurements remain historical. No blocking implementation findings for archive. This decision does not authorize production promotion.
