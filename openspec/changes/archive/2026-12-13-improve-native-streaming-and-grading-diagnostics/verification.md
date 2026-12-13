# Verification report for improve-native-streaming-and-grading-diagnostics

Verified on 2026-12-13. Archive remains on hold for owner testing.

| Dimension | Result |
| --- | --- |
| Completeness | Five tasks, four requirements and six scenarios covered. Each case in the [manual casebook](testcases.md) has results below. |
| Correctness | A healthy revision crossed 300 seconds and completed a fresh grade. Silence, loss of ownership, task deadlines and exhausted allowances prevented unauthorized delivery or replay. The initial decision remained available after recheck and interruption. |
| Coherence | The native RubricMiddleware still owns criteria, feedback and the recheck. Existing model transport, native structured output, budget helpers, execution log, language catalog and retry limits remain in use. No new dependency, business role, tool, permission, database migration or scheduler was added. |

## Bound native streams by progress and remaining task time

### SG-01 Continue a progressing response beyond five minutes

Passed. A disposable API and CLI Worker used an isolated SQLite database and a scripted HTTP provider. Real elapsed time was 306.74 seconds. The revision in run `9f01e1ce493041519811bf67a7b57f76` lasted 305,329 ms with 2,399.54 seconds left at admission. Reasoning arrived from 5 to 300,044 ms at 15-second intervals and text from 305,246 to 305,328 ms. The 60/120 second timers held. Four model requests used 157 input and 30 output tokens in the fixture, with zero retries and zero business calls. No answer appeared before the passing recheck. Only seven was delivered.

A simulated 301-second main Agent stream preserved interleaved offsets. A separate simulated grader stream after a file inspection used the 600-second remaining allowance and attributed its single assessment to the second call. See `src/agentos/model_stream.py`, `src/agentos/deep_model.py`, `src/agentos/answer_verification.py` and `tests/test_stalled_collection.py`.

### SG-02 Stop a silent stream or an expired task

Passed. In separate short-clock Workers a heartbeat-only request hit the 500 ms first-output timer at 501 ms. A stalled private fragment allowed a single replacement. Two stalls retained the draft. A shortened outer deadline stopped a progressing request after 378 ms, with last progress at 333 ms, one receipt of 123 input and 7 output tokens and no replacement. Socket resets, cancellation, finish markers, refusals, proposed tools, truncated data, partial JSON, changed access, exhausted budgets and JSON-only negotiation were covered by `tests/test_streaming_revision.py`, `tests/test_streaming_verification.py`, `tests/test_stalled_collection.py` and `tests/test_revision_admission.py`. Negotiated JSON retains its 300-second bound. The separate semantic summary limits remain intact.

## Preserve safe native grading decisions before revision

### SG-03 Explain a revision after interruption or recheck

Passed. The initial conflict was visible before the first revision fragment. Passing and failing rechecks produced two distinct assessments. Only a passing recheck replaced the draft. A separate Worker stopped after reserving a revision in run `a5343464f43741d8a5bd7348b56cc619`. After 121 seconds a replacement retained the initial conflict, three physical reservations and the original eight with an unverified status. No second revision or new assessment appeared. The outstanding estimate of 574 input tokens remained charged.

### SG-04 Reject untrusted feedback in diagnostics

Passed. Authorized viewers could inspect assessments. A user without access received HTTP 404 before and after completion. A controlled read-only policy source exercised delivered lines 31 and 70,000. Both rounds inspected the source. Four grading requests produced two assessments linked to requests two and four. The initial conflict preserved section 1 and receipt 1. Unavailable locations were omitted. Unrecognized gap prefixes used the neutral fallback. The UI and durable diagnostics excluded the private marker and raw feedback.

`tests/test_native_grading_diagnostics.py`, `tests/test_native_revision.py` and `tests/acceptance_ui.py` cover incomplete and invalid decisions, a stale lease, frozen criteria, legacy tasks and localized summaries and details. A plain text response to the rubric-only tool was initially missing its diagnostic. A regression test reproduced this before the fix. Final short runs verified both JSON and streamed omissions. Both recorded a zero-call receipt, then only the native successful retry received an assessment. No additional retry policy was introduced.

## Guide each revision within its live allowance

### SG-05 Refresh the revision notice without replaying the task

Passed. The first revision reported 123 input and 7 output tokens. The replacement reported 40 and 3. Input remaining changed from 1,499,914 to 1,499,791, time from 2,399 to 2,398 seconds and the notice showed estimated context headroom. The fixture verified the serialized request estimate of 574. The fixed prefix, evidence, draft, feedback and model stayed unchanged. A follow-up saw only the delivered correction. Shared input, exact admission including the suffix, retry eligibility and exhaustion are covered by `tests/test_revision_admission.py`. The projection reuses `src/agentos/grading_context.py` and the existing context helpers.

## Distinguish reasoning and answer stream timings

### SG-06 Inspect interleaved or interrupted stream output

Passed. A controlled response showed overlapping reasoning offsets of 1 to 244 ms and text offsets of 122 to 367 ms. Reasoning-only, text-only, cancellation and stalled attempts retained the observed channels. Tool-only, buffered JSON and older records did not acquire fictitious channels. The English and Simplified Chinese UI validated numeric ranges, preserved zero and excluded private fields. See `src/agentos/static/workspace.js`, `src/agentos/static/strings.js` and `tests/test_model_stream_progress.py`.

## Live provider observations

- A separate clean workspace ran the browser acceptance in `tests/acceptance.py` on a free loopback port with a real API and Worker. GLM-5.4 returned READY with a receipt of 4,479 input and 3 output tokens. The General Agent had no tools and used none.
- Three disposable grading probes used an intentionally incorrect numeric draft, eight instead of seven. The first exhausted the four-request allowance without a usable assessment and remained unverified. Its receipts alone cannot establish the exact provider response format. The second returned structured conflicts, revised the number and passed recheck. The Worker now explicitly names the native tool and diagnoses a missing call even without file tools.
- The final probe on the updated code took 29.022 seconds. The first grade flagged conflicts in Fulfillment and Contradiction, unsupported Evidence and a missing Task requirement. The tool-free revision returned seven and the second grade passed. The three GLM-5.4 input/output receipts were 1,561/1,512, 571/59 and 1,777/422. Revision reasoning spanned 3,229 to 3,848 ms and text was observed at 3,848 ms.
- These samples establish that the diagnostic and correction paths can work on a real model. They do not establish a success rate or eliminate model variability. Earlier tasks have no recoverable raw feedback. The live PR and the user's existing services were left untouched.

## Repository and acceptance checks

- `openspec validate improve-native-streaming-and-grading-diagnostics --strict`, `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/`, `uv build` and `git diff --check` passed. The built wheel contains the current runtime modules and UI files. The asset hashes match.
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` passed with 1,092 tests and 94% coverage.
- Eighteen targeted Chrome checks in `tests/acceptance_ui.py` passed with isolated data. They exercised localization, history, validation, recovery, request grouping, privacy and asset refresh. No external credentials were embedded in the fixtures.
- The first isolated service run covered 24 variants including real-clock duration and takeover, short clocks and a controlled read-only MCP receipt. A first test setup accidentally delayed an unrelated recheck beyond its shortened first-output limit. It correctly timed out. Reducing only the fixture delay yielded the intended passing recheck. The final short regression passed 22 variants, including two plain response omissions.
- The shared setup used an authenticated task API for repeatable controlled cases. Browser checks covered the UI separately. The change-local casebook and the published copy were compared byte for byte.

## Assessment

No critical implementation issue or untested case remains for this change. The long stream and takeover used a scripted provider with real clocks before the final wording and missing-call diagnostic adjustment. The final code reran the short variants and a real grading probe. External-provider long-stream duration, an actual PR rerun and performance comparisons were outside this verification. Reasons and suggested actions use controlled labels. A location confirms a valid coordinate. Claim accuracy still requires judgment.

## Archive verification on 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | 5/5 tasks, 4 requirements and 6 scenarios reviewed. OpenSpec strict validation passed. |
| Correctness | Pass | SG-01 through SG-06 reviewed against the current code, controlled regressions and applicable prior records. |
| Coherence | Pass | Evaluation diagnostics exclude private output. Tests cover progress, timings and revision guidance. |

Implementation inspected in `src/agentos/model_stream.py`, `src/agentos/answer_verification.py`. Regression coverage includes `tests/test_native_grading_diagnostics.py`, `tests/test_model_stream_progress.py`, `tests/test_streaming_revision.py`.

At revision `153dcb3`, locked dependency sync, Ruff, strict mypy and package build passed. The complete suite passed 1,240 tests with 94% coverage. All 121 cases in `tests/acceptance_ui.py` passed. Isolated `tests/acceptance.py` ran on port 62527 with a fresh API, Worker and database. One real glm-5.4 receipt recorded 4,484 input tokens, 3 output tokens and zero tool calls.

The manual casebook was checked against the current implementation. The checks above were automated. The original manual journeys were not individually repeated during this pass. Earlier measurements remain historical. No blocking implementation findings for archive. This decision does not authorize production promotion.
