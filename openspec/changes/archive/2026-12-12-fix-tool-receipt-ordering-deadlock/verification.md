# Verification — fix-tool-receipt-ordering-deadlock

## 2026-12-12 final verification — passed

**Completeness.** Six tasks, one requirement and five scenarios. ORD-01 through ORD-05 were exercised against controlled responses in temporary databases. No open critical issues or warnings for the ordered receipt scope.

**Correctness.** The original two-transcript and one-saved-read replay, overlapping reads with a failing sibling, and cancellation pass in `tests/test_tool_receipt_ordering.py`. Before the integration fix the mixed turn omitted the successful lookup. Now `tests/test_harness_v2.py` records read1, lookup and read2 exactly once in order. `tests/test_harness_execution.py` checks one parent receipt for child evidence. `tests/test_skills.py` forces a slow predecessor and exercises both Skill outcomes.

**Recovery.** A live isolated replay exposed another wait when a delegation referencing a parent-only file was declined after an earlier write. The controlled notes, split and listing turn hit its four-second timeout before the fix. After the fix the same test completes with all three results, one decline, one write and one listing. No write is replayed.

**Coherence.** `src/agentos/deep_graph.py` routes local queries and child evidence through the parent receipt middleware. `src/agentos/deep_execution.py` orders both Skill outcomes. `src/agentos/tool_batch.py` retains the interrupted ordinals when LangGraph restores completed siblings. Normal overlap, cancellation and cross-run serial resume remain covered.

### Integration checks

- Locked dependency sync, Ruff, strict mypy (35 files), wheel and source build passed. The final backend run passed 433 tests with 92% overall coverage. Strict OpenSpec validation passed.
- The isolated browser suite passed 73 tests. The lost-response browser control passed. A fresh API and Worker on an ephemeral loopback port returned READY with one real GLM-5.4 receipt (3,230 input, 3 output, zero tool calls). The daily workspace remained offline.
- The automated and live checks listed above were executed. Manual browser walkthroughs and legacy provider matrices were not repeated in full. Earlier assessments below describe their original snapshots and are superseded by this recheck.

## 2026-12-12 integrated recheck — blocked

Integrated checks passed on 2026-12-12 with 419 backend tests, 91% coverage, 73 browser tests, Ruff, strict mypy, locked build and strict OpenSpec validation. The additional probes below exposed behavior outside the passing controls.

- Completeness. 4/4 tasks, 1 added requirement, 3 named scenarios. ORD-01, ORD-02 and ORD-03 passed again using the Worker replay, the four-read overlap barrier and the cancellation fixture. The original deadlock did not recur. No live provider was required.
- Correctness. One critical failure remains against the requirement that each completed parent read produce one ordered receipt. In a temporary workspace return ten long structured items from an anonymous controlled tool. In one parent turn request read_file on lines 1–2, query_saved_result for key 0.name, and read_file on lines 3–4. The following model request contained all three results, including a successful lookup. Only read1 and read2 appeared in tool_calls. This is a missing receipt, separate from the original deadlock.
- Coherence. The outer slot in src/agentos/deep_graph.py:176 and predecessor release in src/agentos/tool_batch.py:54–85 are in place. The framework set at deep_graph.py:42 and the independent readers at :651 disagree. The query tool at :601 bypasses framework receipt creation. Check read_child_evidence and the direct read_skill path as well.
- Before archive, exercise this mixed batch in the regression suite and ensure each successful local read commits once in order. The historical published guide remains unchanged.

## Historical verification before the integrated recheck

The following assessment is superseded.

Verified on 2026-12-12 against the working tree.

| Dimension | Evidence |
|---|---|
| Completeness | Four tasks completed. One added requirement and all three scenarios map to ORD-01 through ORD-03. |
| Correctness | The pre-fix replay stalled. After the fix the same Worker replay delivered its final answer, the failure case retained four ordered receipts, and a cancelled middle slot allowed its successor to finish after the first. |
| Coherence | Parent calls enter the batch at the outer filesystem middleware before local or forwarded handling. Independent read execution, serialized writes, interrupt resume and subagent dispatch retained their existing regression coverage. |

## Red and green evidence

- ORD-01 used a temporary SQLite workspace, two real transcript IDs, and a saved document at offset 1581 with limit 190. Before the fix the eight-second guard expired. SQLite contained both seed receipts followed by history-B and history-A; the final dispatch was saved with no receipt. The fourth model request never occurred.
- The same replay after the fix recorded history-A, history-B and saved exactly once, all completed in the same model turn and run. The next model request contained all three corresponding results, including the selected document window. The thread completed with “Compared both records.”
- ORD-02 required four independent reads to reach a barrier together. The recorded statuses in page order were completed, completed, failed, completed. The task completed.
- ORD-03 initially showed a cancelled middle task still waiting on the first. After the fix the middle call exited on cancellation, the last call waited for the first, and the batch released all slots.
- Implementation mapping: `src/agentos/deep_graph.py` (MeteredFilesystemMiddleware.awrap_tool_call and parent graph assembly) and `src/agentos/tool_batch.py` (before_receipt and ToolBatch.slot). Regression evidence: `tests/test_tool_receipt_ordering.py` and `tests/test_harness_execution.py::test_parallel_reads_commit_in_proposed_order`.

## Project checks

- Locked dependency sync, Ruff, strict mypy, source distribution and wheel build passed.
- Full pytest suite: 415 passed in 87.72 seconds. Reported coverage: 91%.
- OpenSpec strict validation: all 13 changes and specifications passed.
- Browser smoke: launched a fresh API and Worker on a temporary loopback port and database. The stock acceptance script observed a completed General Agent answer and one real GLM-5.4 receipt (3,216 input and 3 output tokens). This was a separate smoke test. ORD-01 fixed the model's tool sequence using a controlled provider and exercised the actual Worker and database. The full private PR benchmark was not rerun.

## Assessment

All planned scenarios passed. No blockers or warnings. Ready for archive.
