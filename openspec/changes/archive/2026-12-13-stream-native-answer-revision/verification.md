# Verification report for stream-native-answer-revision

Verified on 2026-12-13. Archive remains on hold for owner testing.

| Dimension | Result |
| --- | --- |
| Completeness | All four tasks and the five scenarios of one added requirement passed. |
| Correctness | Controlled failures reproduced the missing streaming flag, the missing timeout recovery and a permission change during admission. The revised Worker met the deadline, isolation, accounting and recovery expectations. |
| Coherence | Deep Agents RubricMiddleware still requests the correction and controls the rubric criteria. The existing LangChain retry primitive wraps only one tool-free send. The shared stream reader, usage ledger, deadline and lease remain authoritative. No new tool, role, dependency, database migration or workflow branch was introduced. |

## Stream and recover one tool-free answer revision

The [manual casebook](testcases.md) ran against disposable databases with separate API and Worker processes. A loopback Chat Completions fixture and a local read-only MCP lookup controlled the responses. The isolated Worker used 0.5-second first-output and stall limits and a 3-second overall bound. The production streaming limits are 30, 30 and 300 seconds respectively, capped at the remaining task time. Chrome checked final conversations, warnings and the execution log in 31 variants and an additional permission race. The service checks also inspected request counts, receipts and SQLite events.

- **RV-01 Stream a revision and recheck only its completed answer** passed. The pending stream exposed no assistant answer. A passing check published seven. A failed recheck kept eight and stopped. A passing initial verdict skipped correction. Complete JSON and a connection that had negotiated JSON-only mode both worked. The correction had no tools. The regression for frozen criteria passed. See `src/agentos/answer_verification.py:817-948`, `tests/test_streaming_verification.py` and `tests/test_native_revision.py`.
- **RV-02 Replace one timed-out revision attempt** passed. Heartbeats did not extend the first deadline. Private text and reasoning stalls each allowed one replacement with identical input, a new ID and a link to the failed request. Two stalls produced one grading request, two revision requests and the original unverified answer. A completed lookup ran once. Socket and application timeouts both discarded unfinished output. See `src/agentos/model_stream.py:43-199`, `src/agentos/answer_verification.py:614-640` and `tests/test_streaming_revision.py`.
- **RV-03 Keep terminal revision failures closed** passed. A continuing stream reached the three-second total deadline without a retry. A stop or length signal followed by a stall, refusal, tool attempt, incomplete stream, partial JSON and malformed or filtered responses never reopened revision. An invalid replacement never reached recheck. The deterministic cancellation case propagated cancellation. No rejected tool executed and no private marker appeared in the UI or logs.
- **RV-04 Meter each revision attempt under current admission** passed. Two reported attempts charged 123 plus 40 input tokens and 7 plus 3 output tokens. An unknown input kept the 508-token estimate in the isolated fixture, including when only output usage was reported. Run and shared input limits, turn exhaustion, time, model binding, changed observations, cooldown and lost access blocked replacement. The isolated race test paused before the replacement acquired the reservation lock and revoked the test account through the API. Only the initial lookup, grade and original revision ran. The task failed with `source_unavailable` and no replacement reservation. See `src/agentos/answer_verification.py:484-590` and `tests/test_revision_admission.py`.
- **RV-05 Preserve the revision boundary across Worker replacement** passed. In separate runs the isolated Worker was terminated after reservation of the original or the replacement. After 121 seconds the new Worker recovered the original run, retained eight, recorded an unverified result and made no further model request. The two cases retained 594 and 717 input tokens respectively, including the outstanding estimate. Committed answer recovery and protected drafts passed in `tests/test_native_revision.py`.

## Checks and scope

- `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/` and `uv build` passed. Strict typing checked 50 source files.
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` passed all 1,052 tests with 93% total coverage, 95% for answer verification and 96% for the stream reader. The focused regression run passed 96 tests.
- `openspec validate stream-native-answer-revision --strict` passed. All planned cases ran. Cancellation, selected authorization and budget boundaries, protected drafts and committed recovery used deterministic tests. The revocation race used an automated pause at the same point as the documented debugger step.
- `uv run python tests/acceptance.py` ran on a fresh temporary loopback port to avoid the existing workspace. A real `glm-5.4` READY response recorded 4,479 input tokens, 4 output tokens and zero tool calls. This confirmed connectivity and accounting only. Revision, failover between Workers and timeout behavior used controlled providers. No live PR was rerun and the existing service and Workers were left running without a restart.

## Archive verification on 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | 4/4 tasks, 1 requirements and 5 scenarios reviewed. OpenSpec strict validation passed. |
| Correctness | Pass | RV-01 through RV-05 reviewed against the current code, controlled regressions and applicable prior records. |
| Coherence | Pass | Only one logical revision is admitted. Eligible stalled attempts can be replaced once under the later shared progress policy. |

Implementation inspected in `src/agentos/answer_verification.py`, `src/agentos/model_stream.py`. Regression coverage includes `tests/test_streaming_revision.py`, `tests/test_revision_admission.py`.

At revision `153dcb3`, locked dependency sync, Ruff, strict mypy and package build passed. The complete suite passed 1,240 tests with 94% coverage. All 121 cases in `tests/acceptance_ui.py` passed. Isolated `tests/acceptance.py` ran on port 62527 with a fresh API, Worker and database. One real glm-5.4 receipt recorded 4,484 input tokens, 3 output tokens and zero tool calls.

The manual casebook was checked against the current implementation. The checks above were automated. The original manual journeys were not individually repeated during this pass. Earlier measurements remain historical. No blocking implementation findings for archive. This decision does not authorize production promotion.
