# Verification report for improve-native-evidence-verification

Verified on 2026-12-13 in the active checkout. The change remains open for owner testing.

## Summary

| Dimension | Result |
| --- | --- |
| Completeness | 11/11 tasks complete, 4 added requirements across two delta specs, 11 scenarios |
| Correctness | 4/4 requirements mapped, all 11 scenarios covered by tests or isolated execution |
| Coherence | All six design decisions followed. The existing native rubric, worker admission controls, event model and bilingual workspace remain in use. |

The OpenSpec status and apply instructions reported the spec-driven schema, all four planning artifacts and no outstanding tasks. Strict change validation passed.

## Requirements and scenarios

| Case | Implementation | Evidence and result |
| --- | --- | --- |
| EV-01 | `src/agentos/deep_execution.py:316`, `src/agentos/mcp_connections.py:494` | Passed. `tests/test_mcp_required_inputs.py` covers independent siblings, missing fields, resubmission, deferred discovery, a general-purpose child and the legacy path. A separate HTTP run exercised discovery and correction. |
| EV-02 | `src/agentos/mcp_connections.py:516`, `src/agentos/deep_execution.py:310` | Passed with controlled callers. Missing fields produced no pending write. Tests exercised zero, false, injected idempotency, permission checks and sanitized feedback. |
| EV-03 | `src/agentos/evidence_text.py:138`, `src/agentos/deep_graph.py:553` | Passed. `tests/test_evidence_text.py` checks escaped text, multiple blocks, nested results, partial windows, generated labels, mixed media and positions. Original receipts remain available for authorization and replay. |
| EV-04 | `src/agentos/evidence_harness.py:202`, `src/agentos/evidence_text.py:202`, `src/agentos/answer_verification.py:289` | Passed. `tests/test_native_receipt_references.py` and `tests/test_evidence_repair.py` exercise exact display lines, saved item offsets, unavailable and malformed references, cited excerpts alongside later corrections, private notes and format preservation. |
| EV-05 | `src/agentos/verification_search.py:74`, `src/agentos/answer_verification.py:445` | Passed. The installed grader retained matches, exposed one targeted lookup and admitted a verdict only after a complete repair. Streaming tests confirm correct call IDs, arguments, prior reasoning, passages and metering. A fresh evaluation after native correction starts independently. |
| EV-06 | `src/agentos/verification_search.py:74`, `src/agentos/answer_verification.py:403` | Passed. `tests/test_large_answer_verification.py`, `tests/test_counterevidence_search.py` and `tests/test_evidence_repair.py` exercise inline and full lookup paths, missing and omitted checks, overflow, mixed actions, premature grading, repeated terms and relabeled citations. |
| EV-07 | `src/agentos/answer_verification.py:403` and `src/agentos/answer_verification.py:445` | Passed with controlled state changes. Tests denied the next send after revocation, exhausted budget, deadline, lease loss or altered result. A reclaimed reservation still counted toward the physical cap. |
| EV-08 | `src/agentos/static/workspace.js:1147`, `src/agentos/static/strings.js` | Passed. Chrome covered both languages, a reload, existing verification records, missing inputs and the two repair outcomes. The failed lookup's private term did not appear in the event data. |
| EV-09 | `src/agentos/verification_search.py:46`, `src/agentos/verification_search.py:231` | Passed. `tests/test_evidence_passages.py` covers dense and overlapping hits, multiple sections, original positions, bounded unions, later corrections and receipt, block and shared-window separation. Two checks sharing exactly 48 passages fit. A 47-passage result plus one gap permits one replacement. |
| EV-10 | `src/agentos/verification_search.py:178`, `src/agentos/verification_search.py:256`, `src/agentos/answer_verification.py:445` | Passed. `tests/test_evidence_overflow.py` exercises both orders, missing and broad terms in one section, narrower replacements, invalid references, revocation and the combined cap. All-broad and failed repair cases stop without a verdict. |

## P0 re-verification on 2026-12-13

- The expanded plan adds EV-09 and EV-10 to the existing change. Tests first reproduced the early exit for broad terms, duplicate passages, competing reservations for the last shared window and conflicting repair instructions. Overflow fixtures now separate observations so dense repeats can be tested independently.
- The focused set passed 194 tests including the native grader integration, streamed delivery, private notes, revision isolation, permissions and recovery. A separate deterministic check generated 250 batches with a fixed seed. All retained windows matched their original start lines and source text. Every occurrence for each accepted check was covered. The check observed 48 complete batches, 143 eligible for repair and 59 stopped.
- The native API and Worker ran with temporary databases, local MCP and Chat Completions fixtures and Chrome on isolated ports 50804 and 51209. The provider returned two distinct checks for overlapping evidence and one excessively common term. A precise citation stayed separate. The partial result preserved both successful checks and one merged literal passage. The repaired case received only a verdict on request three and passed all three checks. The second overflow stopped after request two, with two matched checks and one unresolved section. Both runs sent only the two authorized external reads and preserved bilingual status after reload.
- A repeat on port 52371 confirmed that the repair tool offered only replacement terms and advertised 46 remaining passages after the citation and merged excerpt. The installed Deep Agents rubric and native tool loop handled both verdict and follow-up. No new scheduler, remote lookup or domain-specific rule was introduced.
- `uv run python tests/acceptance.py http://127.0.0.1:50908` passed on a fresh workspace with a real GLM-5.4 receipt for 4,441 input and 22 output tokens. This general conversation used no tools. The controlled cases above tested grading and MCP behavior.
- A read-only local probe used 17 authorized MCP receipts from run `062620c623ba430c953ca8e139961b65`. The original 16 literal terms were unavailable. In independent probes, 167 matches for one term became 46 passages and 57 for another became 40. A separate four-check probe retained three complete checks in either input order. Only the broad term needed replacement. A narrower literal completed the four checks with six passages in total. This tested retrieval only. The original run remains unchanged.
- `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/` and `uv build` passed. Both the wheel and source archive were produced. `uv run pytest tests/acceptance_ui.py -q --tb=short` passed all 95 browser tests.
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` passed all 879 tests with 93% overall coverage and 97% coverage for the search module. The two updated modules in the built wheel matched their source files. All 11 scenario titles are present in the manual casebook. Strict OpenSpec validation passed.

## Initial verification evidence

- Tests were introduced before the corresponding behavior. Additional failing regressions reproduced malformed range acceptance, changed replay arguments and reused evidence unlocking an extra verdict. The focused grading regression set passed all 151 tests after the fixes.
- `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/` and `uv build` passed. Both the source distribution and wheel built.
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` passed 861 tests with 93% overall coverage. The search and evidence text modules each reached 95%.
- `uv run pytest tests/acceptance_ui.py -q --tb=short` passed 95 browser tests.
- `uv run python tests/acceptance.py http://127.0.0.1:50599` passed with a fresh database, native API and Worker on a free port. The real GLM-5.4 receipt reported 4,441 input and 3 output tokens. This general conversation made zero tool calls.
- Separate isolated runs on ports 51404 and 52134 used local HTTP MCP and Chat Completions fixtures, the actual API and Worker, and Chrome. Each Agent had eight operations enabled, discovered the relevant tool and sent a valid read alongside a call missing a required number. Only the valid read and the corrected read reached MCP. The answer contained one receipt citation and two paragraphs. A repaired search produced two matched checks, three grading requests and a passing verdict. A second miss produced one matched check, two requests, unresolved section 2 and an unchanged unverified answer. The English and Simplified Chinese execution logs agreed with the requests after reload. All isolated processes stopped.
- A read-only replay used six authorized MCP receipts from run `47cc239137644efa831560f99a1d8ae4`. Three of four manually chosen literals matched the encoded results. All four matched the decoded sources. A deliberate miss left three hits intact and one replacement resolved the remaining check. A separate three-term probe located both the implementation and the contrary product requirement for the disputed follow-up behavior in receipt 277. These were local retrieval probes. They did not submit a verdict or change the original task.

## Scope and assessment

The controls use the existing Deep Agents middleware and local frozen observations. No separate planning loop, business retry or domain-specific branch was added. A matched passage still needs interpretation. Required-input checking covers top-level presence, with type and constraint validation left to the server.

The separate HTTP fixtures used equivalent synthetic inputs. Child, write, revoked access, recovery, altered delivery and limit variations ran under deterministic tests. They were not each repeated manually against live providers. The original grading terms were unavailable. This re-verification did not restart the active services or launch a live PR evaluation. The replay cannot establish a new score, model accuracy or runtime improvement.

No critical issues, warnings or suggestions remain for the specified checks. All checks passed. Ready for archive when the owner releases the hold.

## Archive verification on 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | 11/11 tasks, 4 requirements and 11 scenarios reviewed. OpenSpec strict validation passed. |
| Correctness | Pass | EV-01 through EV-10 reviewed against the current code, controlled regressions and applicable prior records. |
| Coherence | Pass | Current file-based grading replaces literal section matching and its request counts. Missing MCP input correction still applies before execution. |

Implementation inspected in `src/agentos/verification_search.py`, `src/agentos/mcp_connections.py`. Regression coverage includes `tests/test_evidence_text.py`, `tests/test_evidence_repair.py`, `tests/test_mcp_required_inputs.py`, `tests/test_evidence_navigation.py`.

At revision `153dcb3`, locked dependency sync, Ruff, strict mypy and package build passed. The complete suite passed 1,240 tests with 94% coverage. All 121 cases in `tests/acceptance_ui.py` passed. Isolated `tests/acceptance.py` ran on port 62527 with a fresh API, Worker and database. One real glm-5.4 receipt recorded 4,484 input tokens, 3 output tokens and zero tool calls.

The manual casebook was checked against the current implementation. The checks above were automated. The original manual journeys were not individually repeated during this pass. Earlier measurements remain historical. No blocking implementation findings for archive. This decision does not authorize production promotion.
