# Verification report for recover-native-grader-calls

Verified on 2026-12-13. The change remains open for owner testing.

| Dimension | Result |
| --- | --- |
| Completeness | Five tasks, two requirements and all six manual cases covered |
| Correctness | 35 isolated service variants and two Worker replacement variants passed. Browser and deterministic checks cover localization and controlled admission failures. |
| Coherence | The existing Deep Agents RubricMiddleware runs the installed LangChain ModelRetryMiddleware for an explicitly eligible decision. Native file tools, evidence delivery checks, authorization and the physical request ledger remain authoritative. |

## Diagnose rejected Grader actions safely

- **GR-01 Explain a rejected action in the execution log** passed. A listing and an invalid grep produced `invalid_arguments` at position 2 of 2. Neither operation ran. The second request referenced the rejected request through `grader_retry_for`. Only the subsequent read contributed evidence. In Chrome, synthetic receipts showed eight distinct causes, round, count, position and the separate correction request in English and Simplified Chinese after switching languages and reloading. Rejected values and reasoning were absent from the displayed details. Legacy rows remained readable. See `src/agentos/verification_search.py`, `src/agentos/static/workspace.js` and `tests/acceptance_ui.py::test_grader_action_diagnostics_and_actual_correction_in_both_languages`.
- **GR-02 Preserve integrity failures and refusals** passed. Duplicate identities, unavailable tools, mixed actions, malformed calls, refusal, truncation and an interrupted stream each produced one request, zero file operations and no correction. A forbidden action took precedence over a correctable argument elsewhere in its batch. Two regressions reproduced an unintended second send for invalid arguments when the JSON finish reason was missing or null. Both now stop after one send. Revoking the source grant blocked further delivery with `source_unavailable`. See `JudgeTransport.complete_calls` and `JudgeTransport.handle_async_request` in `src/agentos/answer_verification.py` and `tests/test_grader_call_recovery.py`.

## Correct a recoverable Grader action within its frozen allowance

- **GR-03 Correct an omitted action or bad argument** passed. In JSON and SSE cases the Grader needed three metered sends for the rejected decision, corrected read and passing verdict. The hint appeared only on the corrective request. Valid earlier tool exchanges remained paired and the rejected content was absent. A second invalid action stopped the round. A premature positive grade without delivered text remained unverified. An empty grep allowed a normal follow-up without consuming the correction. See `src/agentos/grading_context.py`, `tests/test_grader_call_recovery.py` and `tests/test_lookup_retry.py`.
- **GR-04 Keep physical limits and verdict-only closure** passed. After two successful inspections and an omission, request four exposed only `GraderResponse`. A verdict could pass. Another inspection was rejected without a fifth send. Critical context pressure closed inspection on request two. Depleted run input and revoked access blocked further requests. Controlled tests also covered shared input, deadline and cooldown denial. See `tests/test_context_guidance.py`, `tests/test_lookup_retry_limits.py` and `tests/test_grader_call_recovery.py`.
- **GR-05 Preserve the correction allowance across retries and recovery** passed. Two isolated Workers were interrupted after the provider received request two, before its receipt returned. Each replacement reclaimed the task after the actual lease expired and retained the reserved input and spent slot. One run read on request three and passed on request four. The other stopped on another invalid call at request three. Only request two was corrective. Deterministic recovery before reservation allowed one pending correction. Native coverage retries shared the original allowance. A revised draft used three sends in each of two independent rounds, with one correction in each. See `JudgeTransport.restore_round` in `src/agentos/answer_verification.py`, `tests/test_grader_call_recovery.py` and `tests/test_native_revision.py`.
- **GR-06 Reject a batch beyond the inspection limit** passed. Seventeen simultaneous listings produced `batch_limit`, position 17 of 17, zero executions and no special retry. Sixteen simultaneous listings followed by one read in a later batch and a verdict passed with one checked receipt. This preserves GB-05. See `src/agentos/verification_search.py` and `tests/test_evidence_overflow.py`.

## Checks and scope

- `openspec validate recover-native-grader-calls --strict`, `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/` and `uv build` passed.
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` passed with 966 tests and 93% coverage. The 27 targeted recovery cases passed. The separate focused browser run passed 10 checks.
- All six cases in [the casebook](testcases.md) ran. Service variants used fresh SQLite workspaces, isolated APIs and native Workers, a local scripted Chat Completions provider and a read-only MCP fixture. Each task performed one business lookup. The browser checks used synthetic event data. Deadline, shared balance, cooldown and pre-reservation interruption were tested deterministically.
- A separate `uv run python tests/acceptance.py` smoke check used an unused loopback port and a fresh API and Worker. The real `glm-5.4` READY receipt recorded 4,479 input tokens, 4 output tokens and zero tool calls. This confirms connectivity and accounting only. Production model recovery frequency and PR accuracy remain unmeasured. Historical `invalid_search` events lack the new fields and cannot establish a specific cause retroactively.
- Temporary services were stopped. The running workspace and its five development Workers were left unchanged. No live PR run or archive was performed.

## Archive verification on 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | 5/5 tasks, 2 requirements and 6 scenarios reviewed. OpenSpec strict validation passed. |
| Correctness | Pass | GR-01 through GR-06 reviewed against the current code, controlled regressions and applicable prior records. |
| Coherence | Pass | Invalid proposals retain precise diagnostics. A batch above sixteen calls is valid when its individual operations and combined proposal are valid. |

Implementation inspected in `src/agentos/answer_verification.py`, `src/agentos/verification_search.py`. Regression coverage includes `tests/test_grader_call_recovery.py`, `tests/test_grader_budget.py`.

At revision `153dcb3`, locked dependency sync, Ruff, strict mypy and package build passed. The complete suite passed 1,240 tests with 94% coverage. All 121 cases in `tests/acceptance_ui.py` passed. Isolated `tests/acceptance.py` ran on port 62527 with a fresh API, Worker and database. One real glm-5.4 receipt recorded 4,484 input tokens, 3 output tokens and zero tool calls.

The manual casebook was checked against the current implementation. The checks above were automated. The original manual journeys were not individually repeated during this pass. Earlier measurements remain historical. No blocking implementation findings for archive. This decision does not authorize production promotion.
