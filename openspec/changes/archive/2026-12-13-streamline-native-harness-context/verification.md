# Verification report for streamline-native-harness-context

Verified on 2026-12-13.

| Dimension | Status |
| --- | --- |
| Completeness | 5/5 tasks checked, 3 added requirements, 5 scenarios. No removals or renames. |
| Correctness | 3/3 requirements covered by automated checks. Real model selection and controlled browser checks passed. Manual replay limits are listed below. |
| Coherence | The graph uses installed Deep Agents middleware and the existing evidence, authorization, history, metering and revision controls. No new dependency or persistence layer. |

## Scenario evidence

| Case | Implementation and observed outcome | Manual limits |
| --- | --- | --- |
| NC-01 | `src/agentos/deep_graph.py:803`, `src/agentos/deep_model.py:202`, `tests/test_native_context.py:41` and `:225`. A fresh API and Worker with real GLM and a local HTTP MCP fixture offered eight selected operations out of nine. Given only a water-level question, the model loaded the correct entry and the fixture received exactly one read_2 call with number 72. The answer was 4.27 m. Bound business schema counts were 0, 1 and 1. Model input/output receipts were 5608/142, 6001/75 and 6131/6. A separate controlled Chrome run verified availability, result, operation label and estimates in both languages in the final UI. | The two-server ambiguity case used captured model requests. No second live server was required for that deterministic assertion. |
| NC-02 | `src/agentos/deep_execution.py:505`, `src/agentos/skill_backend.py`, `tests/test_native_context.py:72`, `:121`, `:305`, `:351`. Two visible tools shared guidance once. Uploaded metadata could not unlock an operation. A selected entry disclosed only its own schema. Unselected and removed operations could not be dispatched. Closing the tool set prevented further disclosure. | Controlled Worker and graph tests covered refresh and denial. No manual admin click-through of revocation. |
| NC-03 | `src/agentos/native_history.py:198`, `src/agentos/model_history.py:42`, `src/agentos/deep_model.py:104`, `tests/test_native_context.py:98`. A projected request kept saved paths, the latest two batches and the original transcript, avoiding a summary call. Component counts sum to the estimate. Chrome showed localized components separately from usage. | Long evidence and browser checks used separate fixtures. The entire long-document script was not repeated manually against a paid provider. |
| NC-04 | `src/agentos/evidence_harness.py:421` and `:750`, `tests/test_native_context.py:121` and `:265`. The second stall offered a remaining offset and todo count. New evidence resumed collection. A first item hit counted once across aliases. Three stale checks led to tool-free closure with the existing note. | Deterministic Worker tests exercised the transitions. No manual full note editing session or model compliance rate measurement. |
| NC-05 | `src/agentos/answer_verification.py:645`, `src/agentos/static/workspace.js:1144`, `tests/test_native_context.py:206`, `tests/test_native_revision.py:48` and `:223`. The original answer survived protected delivery. Grade detail distinguished a criteria mismatch, including in both browser languages. The native correction path required a passing recheck with frozen criteria. | The combined failed-read, forced-close and correction sequence was tested in separate controlled cases. Only criteria mismatch was checked in the browser for grading. |

## Checks and measurements

- Locked sync, Ruff, strict mypy, full pytest with coverage, source distribution and wheel build passed. 756 tests passed with 93% coverage.
- `openspec validate streamline-native-harness-context --strict` passed.
- `tests/acceptance.py` passed against a fresh temporary API and Worker on an available loopback port to avoid disturbing the pilot on 5184. The real GLM smoke request returned READY with 4389 input and 3 output tokens and no tool calls. The separate NC-01 run verified actual MCP receipts against a controlled service.
- Reconstructing the initial request for the 31-operation PR #2 sample gave an estimate of 10,641 input tokens compared with 38,713 before the change. This measures only the initial request. Reading an entry may add a turn. It does not establish total savings, compression count, review recall or accuracy.

## Assessment

- No critical issues or warnings were found in the verified scope.
- For a follow-up, rerun the same PR at its recorded revision to measure total input, evidence coverage and report accuracy before tuning the eight-operation threshold.
- Automated verification passed. The manual variations listed above remain unverified as end-to-end human walkthroughs. Keep this change active pending owner testing. No running pilot process was restarted.

## Archive verification on 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | 5/5 tasks, 3 requirements and 5 scenarios reviewed. OpenSpec strict validation passed. |
| Correctness | Pass | NC-01 through NC-05 reviewed against the current code, controlled regressions and applicable prior records. |
| Coherence | Pass | The native context and scoped discovery paths retain access boundaries and recoverable receipts. |

Implementation inspected in `src/agentos/deep_graph.py`, `src/agentos/native_history.py`. Regression coverage includes `tests/test_native_context.py`, `tests/test_native_history.py`, `tests/test_bounded_mcp_context.py`.

At revision `153dcb3`, locked dependency sync, Ruff, strict mypy and package build passed. The complete suite passed 1,240 tests with 94% coverage. All 121 cases in `tests/acceptance_ui.py` passed. Isolated `tests/acceptance.py` ran on port 62527 with a fresh API, Worker and database. One real glm-5.4 receipt recorded 4,484 input tokens, 3 output tokens and zero tool calls.

The manual casebook was checked against the current implementation. The checks above were automated. The original manual journeys were not individually repeated during this pass. Earlier measurements remain historical. No blocking implementation findings for archive. This decision does not authorize production promotion.
