# Verification report for share-agent-context-guidance

Verified on 2026-12-13. The change remains open for owner testing.

| Dimension | Status |
| --- | --- |
| Completeness | Five implementation tasks, two requirements and six scenarios covered |
| Correctness | All six cases passed across 15 isolated service scenarios and deterministic regression tests |
| Coherence | Shared resource policy, native execution and grading, existing authorization, accounting and recovery paths |

## Share context and budget guidance across native task stages

- **CG-01 Preserve the stable prefix on successive decisions** passed. Two execution and two grading requests used a single MCP receipt. Within each stage the system message, unchanged schemas and original task prefix matched. Only the current notice appeared at the tail. Saved conversation data contained none. Forced synthesis retained explicit gap instructions and tool closure. See `src/agentos/context_budget.py:14`, `src/agentos/evidence_harness.py:580`, `tests/test_main_context_guidance.py` and `tests/test_context_guidance.py`.
- **CG-02 Recalculate context for the actual request** passed. The pressure fixture progressed through 19,882, 23,328 and 26,277 estimated input tokens in a 32,000 window before native summarization brought the next request down to 13,940. The main tool list remained available. Three 503 responses and fallback from a 128,000 to a 32,000 window refreshed the displayed balances from 5,000,000 through 4,993,252 and 4,986,503 to 4,979,754. Retry tests also verified elapsed time, one durable crossing warning and updated warning amounts. See `src/agentos/deep_model.py:527`, `src/agentos/native_history.py:352` and `tests/test_main_context_guidance.py`.
- **CG-03 Share input across execution and verification** passed. A synthetic 4,000,000-token receipt left 1,000,000. The draft used 55 more and grading started with 999,945. A cheaper run left 4,999,900. After interrupting an admitted grade and waiting for the actual 120-second lease expiry, a replacement Worker saw three remaining steps and 995,545 tokens. It retained the outstanding 4,400-token estimate and completed with one business lookup overall. Delegated children saw shared balances of 750,000 and 749,945. The parent and its check used their respective existing stage ceilings. See `src/agentos/batch_budget.py`, `src/agentos/answer_verification.py:430`, `tests/test_grader_budget.py` and `tests/test_delegation_budget.py`.

## Preserve grading evidence under context pressure

- **CG-04 Reduce old inspection history by complete batches** passed. The listing-only case reduced a 34,440-token projection to 17,559, removed one parallel batch and reported zero checked sources and an unverified result. A separate case reduced 34,383 to 17,587 and retained only the recent West passage for correction. Fresh grading then passed. A controlled regression confirmed that omitted batches stay out of future pressure estimates. Full transcript validation remains ahead of projection. See `src/agentos/grading_context.py:25`, `src/agentos/verification_search.py:236`, `tests/test_context_guidance.py` and `tests/test_evidence_overflow.py`.
- **CG-05 Reserve the last affordable verdict** passed. A near-full window triggered a verdict on request two of four. A separate 5,900-token balance also left only the verdict. An attempted extra inspection was rejected without dispatch. With adequate resources the Grader could finish after one read or take three inspection steps followed by one verdict. See `src/agentos/grading_context.py:47`, `src/agentos/verification_search.py:167`, `tests/test_grader_budget.py` and `tests/test_lookup_retry.py`.
- **CG-06 Fail closed when protected inputs cannot fit** passed. Oversized protected input, exhausted run input and exhausted shared input produced distinct details. Revoking access produced `source_unavailable`. No rejected request reached the provider or gained credit. The controlled tests also cover stale ownership, timeouts and altered native histories. See `src/agentos/answer_verification.py:446`, `src/agentos/static/strings.js`, `tests/test_native_verifier_boundaries.py` and `tests/test_lookup_retry_limits.py`.

## Checks and scope

- `openspec validate share-agent-context-guidance --strict`, `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/` and `uv build` passed.
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` passed with 940 tests and 93% coverage. After fixing an old workflow assertion that expected a tool result at the end of the request, the regression now checks both the paired result and the separate trailing notice.
- The 15 service scenarios used isolated API and Worker processes, fresh SQLite databases, a local scripted model and a local MCP fixture. The controlled variants of the cases ran through pytest. No manual case was skipped. No third-party PR or real provider stress test ran.
- The independent browser check ran `uv run python tests/acceptance.py` at an unused loopback port on a fresh native workspace. The real `glm-5.4` READY request completed with 4,479 input tokens, 3 output tokens and zero tool calls as expected for that task. This checks live connectivity and receipts. It does not measure cache hit rate or grading accuracy.
- Temporary services were stopped. No active workspace database or running development Worker was changed. Archive remains on hold.

## Archive verification on 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | 5/5 tasks, 2 requirements and 6 scenarios reviewed. OpenSpec strict validation passed. |
| Correctness | Pass | CG-01 through CG-06 reviewed against the current code, controlled regressions and applicable prior records. |
| Coherence | Pass | Tail status, shared input balances, history trimming and evidence retention use the current context projection. |

Implementation inspected in `src/agentos/context_budget.py`, `src/agentos/grading_context.py`. Regression coverage includes `tests/test_context_guidance.py`, `tests/test_main_context_guidance.py`.

At revision `153dcb3`, locked dependency sync, Ruff, strict mypy and package build passed. The complete suite passed 1,240 tests with 94% coverage. All 121 cases in `tests/acceptance_ui.py` passed. Isolated `tests/acceptance.py` ran on port 62527 with a fresh API, Worker and database. One real glm-5.4 receipt recorded 4,484 input tokens, 3 output tokens and zero tool calls.

The manual casebook was checked against the current implementation. The checks above were automated. The original manual journeys were not individually repeated during this pass. Earlier measurements remain historical. No blocking implementation findings for archive. This decision does not authorize production promotion.
