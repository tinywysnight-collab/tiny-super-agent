# Verification of renewable evidence and rejected proposal correction

Date: 2026-12-13

## Completeness

All five implementation tasks are complete. OpenSpec strict validation and `git diff --check` passed. The operator notes in `README.md` describe the retry link, authorization continuity and the narrow recovery procedure. Archive remains on hold for user testing.

## Correctness and case coverage

| Case | Spec scenarios | Executed checks and result |
| --- | --- | --- |
| CT-01 | Access expires during an assessment | Passed. The isolated Worker renewed during collection, initial grading, revision and recheck without replay. A fresh transport replaced the previous session while the grant revision stayed constant. The pilot renewed an expired grant. |
| CT-02 | Renewal cannot establish continuity | Passed. Mock exchanges covered rejected, changed-scope, disconnected and replaced grants, a concurrent refresh winner and a stale rejection. A different member could not request recovery of the original receipt. |
| CT-03 | Replace a rejected proposal | Passed. Scripted native parent and child graphs rejected a mixed batch or malformed JSON before dispatch, metered both requests and ran only the accepted replacement. The transient notice contained the position and reason without echoing arguments. |
| CT-04 | Preserve hard stops | Passed. Duplicate and missing IDs, a repeated rejection and the turn ceiling stopped further correction. Existing access, summary, pending-effect and stalled-stream suites passed. |
| CT-05 | Resume only an identical assessment / Stop when identity cannot be established | Passed. Controlled recovery reused the original allowance and skipped collection. Changed draft, digest, evidence, criteria or grant, absent checking receipt or checkpoint, missing renewal, non-initiator and repeated requests were blocked. See the pilot receipts below. |

The casebook journeys used controlled provider responses, temporary databases and the real Worker and framework through `tests/test_native_continuity.py` (27 passing tests) and the related suites. The failing tests preceded the fixes. Manual browser injection of each fault and a manual inspection of every variant in the UI were not performed. No live permission revocation, malformed model output or external write was induced.

## Coherence

LangChain ModelRetryMiddleware applies to a typed pre-dispatch rejection only. The decision reuses the existing tail status, time window, reservation and receipt mechanisms. LangGraph `get_state()` on a compiled read-only projection materializes messages and todos without invoking collection nodes. Candidate preparation, verification digest, private handoff, native rubric, source checks and publication are shared with ordinary verification. No task-specific routing, dependency additions, schema migrations or user-facing recovery bypass were introduced.

## Repository validation

- `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/` and `uv build` passed.
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` passed all 1,237 tests with 94% coverage.
- The isolated API and Worker shared a fresh database on port 57701 to avoid the pilot on 5184. `uv run python tests/acceptance.py http://127.0.0.1:57701` passed. The clean General Agent produced one real glm-5.4 receipt (4,484 input and 3 output tokens) and zero tool calls as required by that journey.

## Pilot recovery

Five idle native Workers were replaced with PIDs 27840, 27851, 27863, 27875 and 27885. All five reported fresh heartbeats. The API initially stayed at PID 98483.

The owner explicitly requested recovery of run `6ac39522b6bd4ea8ad061872c431dcf0` on thread `140521faac3240c99f987455734cbc81`. Its single failed initial assessment had used 33 main requests and 13 grading requests. The original authorization was renewed. The original LangGraph draft, model receipt, evidence and task checks matched the initial checking digest. Linked run `22396d882ec54fa3be281eb8f7c74247` started at the beginning of initial grading on MiniMax-M4 revision 7 with 2,913,221 of 5,000,000 input tokens remaining. The original run and usage were retained. Private checkpoint data and credential contents are omitted.

Recovery passed. The report itself remained **unverified**. The linked run finished in 788.9 seconds with 27 model requests, 788,300 input and 71,499 output tokens. It used no main Agent turns or external tool calls. The two runs had identical initial checking digests. All 14 original MCP receipts still had matching authority. Cumulative input was 2,875,079, leaving 2,124,921.

- Initial grading took 21 requests and 354.8 seconds. The native rubric requested revision for unsupported evidence, a conflict and a missing task requirement.
- One revision completed in 417.5 seconds. The recheck made five requests. It had received evidence from all 14 sources when it proposed 18 file operations in one response. The existing 16-operation single-batch guard rejected that proposal at position 17 with `batch_limit`, `grader_can_retry=false` and `invalid_search`. No operations from the rejected batch were dispatched. This is the existing terminal rule in `openspec/changes/archive/2026-12-13-recover-native-grader-calls/specs/task-conversations/spec.md`. The new collection retry does not alter grading rules. The draft remained visible and the correction stayed private.
- The old API did not offer the new linked retry. Reloading the idle API with its original configuration (PID 34881) restored eligibility. Three Workers exited during the reload and were relaunched under their existing registrations. Final PIDs were 27840, 35298, 35299, 27875 and 35300. All five heartbeats were confirmed. The live owner API returned stage `recheck` and a separate browser session verified that **Retry recheck** was visible and enabled. No additional retry was submitted.

## Verification decision

Pass for the scoped continuity, correction and recovery behavior. The user-requested pilot is recorded separately from product acceptance. A retry after an oversized grading batch would require a separate change to its acceptance rule.

## Archive verification on 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | 5/5 tasks, 3 requirements and 6 scenarios reviewed. OpenSpec strict validation passed. |
| Correctness | Pass | CT-01 through CT-05 reviewed against the current code, controlled regressions and applicable prior records. |
| Coherence | Pass | Renewable grants, pre-dispatch correction and digest-matched initial recovery retain current authority and cumulative accounting. |

Implementation inspected in `src/agentos/evidence_access.py`, `src/agentos/verification_retry.py`, `src/agentos/deep_model.py`. Regression coverage includes `tests/test_native_continuity.py`, `tests/test_verification_retry.py`.

At revision `153dcb3`, locked dependency sync, Ruff, strict mypy and package build passed. The complete suite passed 1,240 tests with 94% coverage. All 121 cases in `tests/acceptance_ui.py` passed. Isolated `tests/acceptance.py` ran on port 62527 with a fresh API, Worker and database. One real glm-5.4 receipt recorded 4,484 input tokens, 3 output tokens and zero tool calls.

The manual casebook was checked against the current implementation. The checks above were automated. The original manual journeys were not individually repeated during this pass. Earlier measurements remain historical. No blocking implementation findings for archive. This decision does not authorize production promotion.
