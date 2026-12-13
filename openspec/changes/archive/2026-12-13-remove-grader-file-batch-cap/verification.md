# Verification of native grading file batches

Date: 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | All 3 tasks, 1 requirement and 3 scenarios checked. |
| Correctness | Pass | The prompt and admission path have no file-call count guard. Invalid calls still reject the whole batch. |
| Coherence | Pass | Deep Agents and LangGraph still dispatch the native file tools. No new task types, scheduler or retry loop. |

## Scenario checks

- FB-01, Inspect more than sixteen files in one response. Before implementation all four new cases failed. The native graph now accepts 17 and 40 reads during initial assessment and 18 during recheck. Ordered results return with one decision and one verdict. A separate temporary database experiment sent one batch of 18 distinct file paths and verified all 18 distinct receipt IDs at grading. See `src/agentos/verification_search.py:31`, `src/agentos/verification_search.py:335` and `tests/test_grader_budget.py:159`.
- FB-02, Reject invalid operations anywhere in a large batch. An invalid eighteenth call now reports invalid arguments at position 18. Only the independently corrected call executes. Existing duplicate ID, mixed verdict, unavailable tool, invalid grep count, budget and verdict-only tests passed. See `src/agentos/verification_search.py:233`, `tests/test_grader_budget.py:175`, `tests/test_evidence_overflow.py` and `tests/test_grader_call_recovery.py`. Historical translations remain in `src/agentos/static/strings.js`.
- FB-03, Retry a previously interrupted recheck. The original initiator's saved recheck was submitted once through the authenticated API. The linked run started in round two with the original model and remaining allowance. All requests were recheck requests. Access and stale retry controls passed in `tests/test_verification_retry.py` and `tests/test_verification_retry_stages.py`.

The controlled journeys used temporary databases and scripted transports. Manual bilingual replay of historical warnings, viewer interaction in a browser and live authorization revocation were not performed. The controlled batch tests establish the batch sizes. The live run records aggregate operation counts and does not establish its largest individual batch.

## Validation

- OpenSpec strict validation and whitespace checks passed.
- Locked dependency sync, Ruff, strict mypy for 51 files and package build passed.
- 111 focused tests and all 1,240 repository tests passed. Overall coverage was 94% and `verification_search.py` reached 98%.
- Isolated browser acceptance used a fresh database on port 60437 to keep the pilot running on port 5184. The clean General Agent completed with one real glm-5.4 receipt (4,484 input and 3 output tokens) and the expected zero tool calls.

## Pilot outcome

The five replacement Workers reported fresh heartbeats. The API stayed up. The saved recheck from `22396d882ec54fa3be281eb8f7c74247` resumed as `872e68ad92394491a2461f40c9434e0d` with MiniMax-M4 at max effort. It took 327.5 seconds, used 20 of 33 model requests, 674,442 input tokens and 28,976 output tokens. The cumulative input balance was 1,450,479 of 5,000,000. The grader performed 57 reads, 17 literal searches and 7 listings across 14 checked receipts. No external tools, collection, initial assessment or revision were repeated.

The grader completed with `contradicted` and `conflicting_evidence`. Evidence, Contradiction and Task failed with unspecified individual reasons. The public diagnostics do not identify the conflicting claim. The original draft remained visible. The negative assessment is a valid product outcome and does not certify that draft.

## Decision

No critical, warning or suggestion findings for this change. Verification passed. Ready to archive.
