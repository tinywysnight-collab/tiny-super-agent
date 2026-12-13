# Verification report for handoff-native-evidence-ranges

Verified on 2026-12-13. Archive remains on hold for owner testing.

| Dimension | Result |
| --- | --- |
| Completeness | Four tasks, one added requirement and four casebook scenarios checked. |
| Correctness | The missing handoff reproduced on the previous implementation. The native grader received complete source passages with a strict answer, could request contrary evidence and retained existing access and budget checks. |
| Coherence | The existing receipt map, source segment resolver, native rubric message preparation, file tools and metered transport remain in use. No new tool, extraction model, database schema, business role or permission was added. |

## Reuse authorized observation ranges in native grading

The [casebook](testcases.md) ran in temporary workspaces using separate API and Worker processes, Chrome, a local read-only MCP policy tool and scripted Chat Completions. The synthetic source used 80,000 lines. The service checks inspected actual task and model receipts alongside the provider inputs. Nine short scenarios, a paired control with identical main steps and two real lease replacements passed.

- **EH-01 Hand off a large observation without altering the answer** passed. The first grading request included the actual line at position 31. The visible JSON remained unchanged. A separate run found a contradictory amendment at line 70,000, supplied both passages to the tool-free correction and rechecked the updated value of eight. The original lookup ran once. See `src/agentos/verification_search.py:133-211`, `src/agentos/answer_verification.py:693-747` and `tests/test_evidence_handoff.py`.
- **EH-02 Give priority to exact citations and complete inputs** passed. An explicit range supplied the source without an additional automatic passage. An invalid explicit reference blocked the first send. Small inline evidence stayed intact. Duplicate and overlapping ranges did not double-count. Whole optional passages respected the native 30-message tail, per-message bounds, 4,096-token estimate and the available context, run and shared allowances. The native tools remained available. See `src/agentos/evidence_harness.py:81-106`, `src/agentos/answer_verification.py:296-354`, `src/agentos/answer_verification.py:446-456` and `tests/test_native_receipt_references.py`.
- **EH-03 Revalidate positions and preserve evidence boundaries** passed. Only bounded positions survived in the transfer field. Private notes, previews, unavailable and partial ranges could not supply evidence. The replacement after a 121-second wait rebuilt the authorized excerpt and used a second metered grading request. No business operation was repeated. With the grant removed before recovery, no second request was made and the task stopped with `source_unavailable`. The interrupted send kept its input estimate in both cases. See `src/agentos/deep_execution.py:218-244`, `src/agentos/deep_execution.py:659-670`, `src/agentos/verification_search.py:337-351` and `tests/test_evidence_handoff.py`.
- **EH-04 Inspect evidence transfer and recover safely** passed in English and Simplified Chinese. Automatically supplied ranges, answer citations and native file calls were distinct. No excerpt, note or reasoning appeared in the diagnostics. The historical UI variant simulated an absent field by removing the zero count from the browser response. Separate recovery tests used candidates without the new field. See `src/agentos/static/workspace.js:1144-1153`, `src/agentos/static/workspace.js:1251-1257`, `src/agentos/static/strings.js:196`, `src/agentos/static/strings.js:633` and `tests/acceptance_ui.py:642-681`.

## Matched control

Both Workers issued the same three main requests, performed one lookup, read the same single line and froze the same range. Only the temporary control Worker omitted the positions when constructing grading input. The scripted grader explicitly read the line when absent and otherwise graded immediately.

| Measurement | Control | Handoff |
| --- | ---: | ---: |
| Grader file reads | 1 | 0 |
| Grading requests | 2 | 1 |
| All model requests | 5 | 4 |
| Synthetic reported input / output | 221 / 31 | 176 / 26 |
| Elapsed seconds | 0.98 | 0.98 |

Both passed with the same JSON. This comparison demonstrates an avoided search round. The simulated token counts and latency do not predict production savings.

## Repository checks

- `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/` and `uv build` passed. The wheel contained byte-identical copies of all six changed runtime and UI modules.
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` passed all 1,072 tests at 93% coverage. A focused regression run passed 114 tests. Three focused Chrome acceptance tests passed.
- `uv run python tests/acceptance.py` passed on a fresh isolated loopback port. The real `glm-5.4` READY receipt reported 4,479 input tokens, 4 output tokens and no tools.
- `openspec validate handoff-native-evidence-ranges --strict` passed. All planned cases ran. There were no skipped specification checks.

## Live comparison

All five pilot Workers were restarted and each registered a new heartbeat. The API stayed up. The two standalone tasks used Agent version 31, GLM 5.4 Max on connection revision 5, the same task text and verification criteria and a 5,000,000 input budget. Both MCP metadata responses confirmed PR 2 at base `f534ad150625d1a576760d288f8f048d8c86a26c` and head `3a69d49d5feb43b7289bc3b6a0a857e2676844a8`.

| Measurement | Baseline 607f7af2d0034e2c8452d4336e4e01cf | Handoff c7c137b21b6d47a599edc463fbc38972 |
| --- | ---: | ---: |
| Seconds until grading | 689.1 | 794.4 |
| Main model requests | 19 | 21 |
| Authored citations | 0 | 0 |
| Automatic ranges delivered | Unavailable | 6 |
| First-round grading requests | 9 | 4 |
| Grader file calls | 60 | 33 |
| Receipts with delivered text / available | 8 / 8 | 6 / 7 |
| Grading model seconds | 560.1 | 383.3 |
| Grading input / output | 260,928 / 50,301 | 110,973 / 34,196 |
| Revision seconds | 150.789 | 300.002 |
| Reported input / output across stages | 1,029,784 / 103,465 | 1,087,569 / 94,031 |
| End-to-end seconds | 1,400.4 | 1,477.9 |

The live range transfer passed. The resulting **answer remained unverified**. Eight distinct frozen positions yielded six whole original passages from four receipts within the transfer allowance. Each of the four grading responses recorded the same six passages. The grader also made 13 reads, 19 searches and one directory listing. The changed model decisions, input and draft length prevent attributing the entire difference to this feature.

The rubric requested revision. Its first meaningful output arrived at 2.902 seconds and the last at 299.981 seconds. The total request deadline expired at 300.002 seconds. There was no eligible idle timeout, replacement or second grade. No usage receipt arrived for this request and 26,997 estimated input tokens stayed reserved. The Worker retained the original draft under the existing timeout policy. The baseline had previously stalled before its first output.

The live sample exposes a quality limitation. The exported passage from receipt 919 ended at line 2096. A key query at line 2114 was outside that passage. The retained draft attributed a different query to the source and made an unsupported high-severity claim. The receipt also contradicts an assertion about endpoint normalization at line 2167. The verdict records no specific feedback. The results cannot establish whether the grader recognized either mistake. Both runs retrieved 100 of 101 changed-file entries.

## Assessment

No critical implementation issue or missed scenario was found for the specified handoff. The live task does not establish an overall speed or accuracy gain. Keep the change active for owner testing. No archive was performed.

## Archive verification on 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | 4/4 tasks, 1 requirements and 4 scenarios reviewed. OpenSpec strict validation passed. |
| Correctness | Pass | EH-01 through EH-04 reviewed against the current code, controlled regressions and applicable prior records. |
| Coherence | Pass | The authorized snapshot supplies only validated ranges. Matching and changed-source controls were exercised. |

Implementation inspected in `src/agentos/verification_search.py`, `src/agentos/evidence_harness.py`. Regression coverage includes `tests/test_evidence_handoff.py`, `tests/test_native_receipt_references.py`.

At revision `153dcb3`, locked dependency sync, Ruff, strict mypy and package build passed. The complete suite passed 1,240 tests with 94% coverage. All 121 cases in `tests/acceptance_ui.py` passed. Isolated `tests/acceptance.py` ran on port 62527 with a fresh API, Worker and database. One real glm-5.4 receipt recorded 4,484 input tokens, 3 output tokens and zero tool calls.

The manual casebook was checked against the current implementation. The checks above were automated. The original manual journeys were not individually repeated during this pass. Earlier measurements remain historical. No blocking implementation findings for archive. This decision does not authorize production promotion.
