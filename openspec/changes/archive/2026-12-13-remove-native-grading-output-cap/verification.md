# Verification report for remove-native-grading-output-cap

Verified on 2026-12-13. Archive is on hold pending owner testing.

| Dimension | Result |
| --- | --- |
| Completeness | All four tasks and three scenarios passed. |
| Correctness | Serialized requests on the native model path omitted all three maximum generation parameters. Receipt counts, timers, headroom and delivery on length stops passed. |
| Coherence | The installed Deep Agents rubric, existing transport, shared budget and recovery mechanisms remain in use. No new retry, context engine, schema or provider configuration was introduced. |

## Separate verification context headroom from generation limits

### OC-01 Send inspections and corrections without an imposed completion cap

The initial controlled run produced 21 failures against the former cap and notice behavior. The updated `tests/test_streaming_revision.py` and `tests/test_streaming_verification.py` checked serialized initial grading, inspection, correction, eligible correction replacement and recheck requests. Streaming and buffered corrections with reported output of 4,096 tokens passed and delivered the corrected answer. Requests omitted `max_tokens`, `max_completion_tokens` and `max_output_tokens`.

### OC-02 Advise about known constraints only at the request tail

The native transport and `src/agentos/grading_context.py` reuse the transient tail. Tests checked the 60-second stream first-output and 120-second idle settings, the buffered 300-second timeout, refreshed remaining steps, deadline, context, run and shared balances. No unknown generation ceiling appeared in the tail. Dynamic notices stayed out of stable prefixes and persisted history. The 2,048-token context reserve still protected admission. Resource denial tests checked that blocked calls were not sent.

### OC-03 Keep the authorized draft on a provider length stop

The controlled length stop suite covered initial grading, correction and recheck with a valid output receipt of 3,000, a missing count, a negative count and a boolean. Only a valid count was shown. All cases retained the unverified authorized draft, rejected fragments, recorded the affected stage and omitted an unknown ceiling. There was no length-based resend. Existing authorization tests ran as part of the suite. The nonmember step was not repeated manually on a live length stop.

## Checks and deployment

- The six targeted modules passed 132 tests. The full run passed 1,196 tests in 178.34 seconds at 94% coverage. Locked sync, Ruff, strict mypy on 51 files, build, whitespace and strict OpenSpec checks passed.
- The isolated API and Worker passed `uv run python tests/acceptance.py http://127.0.0.1:50455` with a fresh database. A real glm-5.4 receipt recorded 4,484 input tokens and 3 output tokens. The single READY task used zero tools.
- All five pilot Workers restarted after the MiniMax comparison. The API update required restoring two of them. All five registered fresh heartbeats with the new code and unchanged model binding.

## Assessment

Pass. The verification scenarios used controlled transports and temporary databases. The real smoke test exercised ordinary delivery. The earlier High and Max PR measurements predate removal of the cap and were not repeated. Provider length limits, semantic compaction limits and timeouts can still apply.

## Archive verification on 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | 4/4 tasks, 1 requirements and 3 scenarios reviewed. OpenSpec strict validation passed. |
| Correctness | Pass | OC-01 through OC-03 reviewed against the current code, controlled regressions and applicable prior records. |
| Coherence | Pass | Generation headroom is distinct from a fixed output ceiling. Provider truncation remains visible. |

Implementation inspected in `src/agentos/answer_verification.py`, `src/agentos/context_budget.py`. Regression coverage includes `tests/test_streaming_verification.py`, `tests/test_streaming_revision.py`, `tests/test_native_grading_diagnostics.py`.

At revision `153dcb3`, locked dependency sync, Ruff, strict mypy and package build passed. The complete suite passed 1,240 tests with 94% coverage. All 121 cases in `tests/acceptance_ui.py` passed. Isolated `tests/acceptance.py` ran on port 62527 with a fresh API, Worker and database. One real glm-5.4 receipt recorded 4,484 input tokens, 3 output tokens and zero tool calls.

The manual casebook was checked against the current implementation. The checks above were automated. The original manual journeys were not individually repeated during this pass. Earlier measurements remain historical. No blocking implementation findings for archive. This decision does not authorize production promotion.
