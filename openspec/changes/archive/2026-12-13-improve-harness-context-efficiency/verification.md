# Verification report for improve-harness-context-efficiency

Verified on 2026-12-12 in the AgentOS workspace. This change remains open for owner testing.

## Summary

| Dimension | Result |
| --- | --- |
| Completeness | Eight tasks complete. Four added requirements and seven scenarios mapped. |
| Correctness | All four requirements have passing controlled tests. CE-08 measured a completed review with insufficient independent evidence. |
| Coherence | The Worker retains the stock Deep Agents summarizer, the active model binding, shared input ceilings, per-run limits and durable receipts. |

## CE-08 · PR #2

The main comparison used the original pilot batch and an authenticated submission to the native FastAPI application in a private SQLite snapshot. Five registered Worker instances ran in one process. The local API and Worker processes on port 5184 were left untouched. No review comments or changes were sent to the repository.

| Setting | Value |
| --- | --- |
| Repository | `tinywysnight-collab/tiny-super-agent`, PR #2 |
| Base | `f534ad150625d1a576760d288f8f048d8c86a26c` |
| Head | `3a69d49d5feb43b7289bc3b6a0a857e2676844a8` |
| Original batch | `ee8d4a0a97bb44e1933c58208517e6d1` |
| Repeat batch | `927d40054a004f7989b8ffc7058fa41c` |
| Repeat thread | `fcd54a64faa5450bb9a25313745fe51c` |
| Agent versions in slot order | Reviewer 1 v30, Reviewer 2 v3 and Verifier v3 |
| Skill | `banking-code-review` v3 read by each node in both batches |
| Model selection | Both runs had three MiniMax-M4 HTTP 429 attempts followed by authorized fallback. Every successful receipt used `glm-5.4`. |

The prompt, ordered slots, node instructions, criteria, version bindings and input limit matched. Every node fetched the same PR base and head. Both file lists covered 101 files across two pages. A sorted filename-to-patch-hash map produced the same SHA-256 digest `871099bcd5a7c24c680116f2773dd457832e3e66eabf42aa7e0f29d60153c936`. The comparison uses the saved MCP sources at these revisions, separate from the current working tree.

| Measurement | Original | Repeat |
| --- | ---: | ---: |
| Input allowance | 1,500,000 | 1,500,000 |
| Reported input | 1,106,604 | 1,248,736 |
| Cached input included above | 803,520 | 960,000 |
| Reported output | 124,431 | 92,826 |
| Outstanding estimated input | 183,753 | 10,866 |
| Input used for admission | 1,290,357 | 1,259,602 |
| Input estimates released after explicit 429 responses | 0 | 103,527 |
| Accepted semantic summaries / dispatched | 0 / 2 | No attempts |
| Summaries skipped for budget | 0 | 1 |
| Successful / failed MCP calls | 16 / 2 | 17 / 0 |
| Changed files with delivered code or patch content | 15 / 101 | 16 / 101 |
| Changed files under `src/` with content | 11 / 20 | 14 / 20 |
| Files with all added and removed lines from the available patch delivered | 15 | 15 |
| Head files with every line delivered, across all roles | 4 | 0 |
| Head source files read independently by the Verifier | 3 | 0 |
| Grader requests / automatic revisions | 6 / 0 | 5 / 0 |
| Nodes passing the rubric | 0 / 3 | 0 / 3 |
| Parent thread elapsed time, rounded | 19 min 54 s | 15 min 22 s |

### Why the numbers differ

- Original summary attempts ended at 71.002 and 66.002 seconds. Their estimates of 42,417 and 37,809 remained reserved because the provider returned no usage. The original ledger also held 103,527 for three rejected attempts. Historical rows were left intact.
- Reviewer 1 had 79,419 input tokens left below the 1,125,000 collection ceiling. A 42,203-token summary input plus 57,473 for the next turn needed 99,676. Admission skipped that summary and kept source references. The skip contributes neither an attempt nor a receipt.
- All three nodes reached the shared collection limits in both runs. The repeat Verifier had 36,553 tokens available below its 1,275,000 collection ceiling and needed an estimated 44,208. It finalized with metadata and a directory listing plus a small inline test patch. Its final grading request timed out after 150.85 seconds with no usage. The 10,866 estimate stayed reserved. This timeout occurred during answer verification, separate from semantic compaction.
- Both repeat reviewer checks ended as `verification_incomplete` after two grader calls each. The Verifier ended as `verification_timeout` after one. The outstanding todo counts were 5, 0 and 0. The policy protects forced summaries from automatic rewriting. A grader invocation is counted separately from a `revision` request.
- Coverage counts the union of changed paths with at least one reported added or removed line or a nonblank line of head content. Map `review_coverage` ranges through aliases and header offsets, include small inline patches whose call IDs reached a receipted model request, and exclude listings, metadata and unopened files. The inline second page accounts for one test file in both runs. Receipt numbers 20 and 100 identify those deliveries. The repeat Verifier also received that test patch in receipt 142. Its receipt 141 and lookup 143 exposed a listing only. The broad count includes previews. Excluding preview-only body reads leaves the same union because the corresponding files also had patch coverage. In the repeat, `deep_model.py` reached 218 of 219 lines and `deep_execution.py` reached 28 of 410. Delivery is an observable lower bound on available evidence. It cannot establish comprehension.

### Accuracy assessment

The original Verifier resolved 7 of 13 distinct findings, confirming six, excluding one and deferring six. Five confirmations have support as narrow static observations. The claim that any missing rate necessarily hides all cost information was too broad. Receipt 67, `metering.py` lines 68–81, 119, 131 and 143–145, shows that nonzero usage needs the corresponding rate and that the aggregate retains priced counts. Receipt 133, `static/workspace.js` lines 462–464 and 482–489, also shows an explicit partial marker. Static observations alone do not establish release-blocking defects.

The repeat Verifier deferred all six distinct findings and one separate disputed exclusion. Its precision on confirmed findings is undefined. Independent inspection of saved source receipts gave the following dispositions. The labels assess the original triggers as written. They do not assign defect severity.

| Repeat finding | Independent assessment | Evidence at the pinned head |
| --- | --- | --- |
| U1, both reviewers, unpriced usage displays as zero without a marker | Refuted | Receipt 137, `metering.py` lines 80, 119, 131 and 143–145, totals priced calls and returns no estimate for wholly unpriced usage. Receipt 133, `static/workspace.js` lines 462–464 and 482–489, labels unpriced and mixed results. |
| U2, role and model version selection | Partially supported | Receipts 66 and 108, `model_connections.py` lines 43–60 and `store.py` lines 863–880, show route binding can resolve a newer model than the saved candidate. The delegation path refreshes candidates inside a transaction at `store.py` lines 941–948. |
| U3, omitted fields and explicit null | Partially supported | Receipt 66, `model_connections.py` lines 16–24 and 128–168, shows a valid full update omitting `default` can unset the current default. Explicit null for that boolean is invalid. A changed URL with no key deliberately drops the old credential. Receipt 133 lines 2014–2020 shows the UI sends the checkbox. |
| U4, invalid credential key | Conditional behavior supported | Receipts 66, 102 and 108 show an unreadable encrypted credential can fail the run. Failed runs are outside the automatic reclaim path. The change does not establish a promise to retry such failures. |
| U5, nonfinite form values silently erase rates | Refuted for the ordinary form path | Receipt 79 includes `static/models.js` lines 14–27 with validated numeric controls. Receipt 133 lines 2001–2020 distinguishes blank fields. The claimed invalid input path and zero-cost cascade lack support. |
| U6, repeated server guidance | Static behavior supported | Receipt 68, `mcp_connections.py` lines 60–67, 98–112 and 125–127, includes server guidance in tool descriptions. Receipt 109 shows the effective tool selection. The repetition is observable. Downstream harm was not demonstrated. |
| U7, separate disagreement about cross-workspace lookup | 404 path supported | Receipt 66 lines 138–145 scopes the lookup to the workspace. Receipt 108, `store.py` lines 118–122, raises a 404 when no row exists. Excluded from the six findings. |

The six raw findings contain two supported mechanisms, two partially supported claims and two refuted triggers. These counts are conditional on the observed claims and available code. A single matched PR does not establish a precision improvement. The Verifier appropriately withheld a decision, while its independent source coverage decreased.

### Separate diagnostic with the two previously timed-out inputs

No semantic summary request was sent in the repeat workflow, so its live success rate is undefined. A separate diagnostic reconstructed the paired exchanges from the original read-only checkpoints and ran one native summary per input. The replay matched the original member, Agent versions, current read grants, enabled tools, effective GLM connection revision 5, prompt estimates and 6,144 output-token limit. The summarizer received no tools. It used a disposable copy and did not modify either workflow. The original requests logged estimates without prompt hashes, so byte identity with the original HTTP bodies cannot be proved.

| Input | Original timeout | First output | Final elapsed | Reported input | Reported output | Result |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| Reviewer 1, 7 exchanges, estimate 42,417 | 71 s | 4.437 s | 83.119 s | 36,865 | 6,144 | Truncated. Partial text was discarded. |
| Reviewer 2, 6 exchanges, estimate 37,809 | 66 s | 2.864 s | 70.768 s | 33,274 | 5,453 | Accepted 3,582 characters. |

The reconstructed prompt SHA-256 prefixes were `14f0154e8f8b4d` and `799a803ebcd9fc`. Both streams progressed beyond the former deadlines. One of two produced a usable summary. The repeat workflow plus both diagnostics reported 1,318,875 input tokens. Adding the unresolved grader estimate gives 1,329,741 against the 1,500,000 allowance. This accounting excludes the historical baseline and the separate clean-workspace smoke test.

## Requirement and case coverage

| Requirement | Implementation | Verification |
| --- | --- | --- |
| Account for delegated work as one input budget | `src/agentos/batch_budget.py:12–157`, `src/agentos/deep_model.py:393–439` and `src/agentos/answer_verification.py:368–436` | CE-03, CE-06 and CE-07. Concurrent children, lease recovery, exact boundary, no double charge, expired dispatch, rate limits, uncertain usage and grader admission passed in `tests/test_delegation_budget.py` and `tests/test_compaction_stream.py`. |
| Share immutable evidence within an authorized context batch | `src/agentos/shared_evidence.py:14–109` | CE-02. `tests/test_shared_evidence.py` covers live reads versus saved windows, sibling scope, changed grants and replay. |
| Preserve usable context when native history reduction is insufficient | `src/agentos/native_history.py:65–166` and `src/agentos/native_history.py:170–313` | CE-01. `tests/test_native_history.py` and `tests/test_native_compaction_limits.py` cover effective windows, fallback, oversized exchanges, original retrieval, truncation and safe refusal of irreducible inputs. |
| Bound native semantic compaction by provider progress | `src/agentos/deep_execution.py:448`, `src/agentos/deep_model.py:258–509` and `src/agentos/model_stream.py:31–117` | CE-04 and CE-05. Controlled streams, JSON compatibility, meaningful progress, missing final frames, reserved time, cancellation, invalid summaries and provider usage after interruption passed in `tests/test_compaction_stream.py`. CE-08 provides real model observations. |

### Execution record

- `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/` and `uv build` passed. The source distribution and wheel were built. `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` passed 719 tests with 93% coverage. OpenSpec strict validation passed.
- CE-01 through CE-07 ran as automated equivalents using disposable SQLite databases, controlled transports and the actual middleware. They were not repeated as seven manual browser journeys. A separate wall-clock run used a controlled asynchronous stream and real deadlines. A 100.004-second response succeeded. Empty traffic timed out at 30.001 seconds. A first increment at 5.001 seconds followed by silence timed out at 35.002 seconds. Ongoing content stopped at 120.001 seconds. A 20-second collection deadline capped the request at 19.821 seconds. A known JSON-only connection completed in 40.001 seconds. A stalled request with a usage frame retained its 77 input and 8 output tokens.
- Two Chrome tests in `tests/acceptance_ui.py` passed for the English and Simplified Chinese execution log, including the new budget skip explanation and existing recovery messages. A separate native API and Worker on a fresh temporary database passed `uv run python tests/acceptance.py http://127.0.0.1:64509`. This isolated port kept the existing workspace available. The READY receipt reported GLM-5.4, 4,389 input tokens, 3 output tokens and zero tool calls, as expected for the clean General Agent. The real MCP receipts are from CE-08.
- CE-08 used an authenticated in-process API submission, five Worker instances and a read-only MCP guard. The pilot snapshot remains private under `.agentos/deep-agents-pilot/snapshots/pr2-stream-e0jp208t/`. The workflow was already running when the final edge cases for idle frames, known JSON-only providers, malformed replies, interrupted usage and deadline races were hardened. No native summary was sent during that workflow. The two isolated live replays and the final regression tests used the hardened implementation.

## Assessment

Implementation verification passed for the scoped changes. No critical implementation issues were found. Live review quality remains inconclusive. The output ceiling was reached once and the Verifier lacked independent source evidence. A useful follow-up is to measure a protected Verifier collection allowance within the current total and evaluate a shorter summary target on the same inputs. This change leaves the model, stage percentages and total allowance unchanged. Archive is on hold pending owner testing.

## Archive verification on 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | 8/8 tasks, 4 requirements and 7 scenarios reviewed. OpenSpec strict validation passed. |
| Correctness | Pass | CE-01 through CE-08 reviewed against the current code, controlled regressions and applicable prior records. |
| Coherence | Pass | Delegated input, scoped evidence reuse, adaptive history and summary stream deadlines share existing accounting. |

Implementation inspected in `src/agentos/batch_budget.py`, `src/agentos/shared_evidence.py`, `src/agentos/native_history.py`. Regression coverage includes `tests/test_delegation_budget.py`, `tests/test_shared_evidence.py`, `tests/test_native_compaction_limits.py`, `tests/test_compaction_stream.py`.

At revision `153dcb3`, locked dependency sync, Ruff, strict mypy and package build passed. The complete suite passed 1,240 tests with 94% coverage. All 121 cases in `tests/acceptance_ui.py` passed. Isolated `tests/acceptance.py` ran on port 62527 with a fresh API, Worker and database. One real glm-5.4 receipt recorded 4,484 input tokens, 3 output tokens and zero tool calls.

The manual casebook was checked against the current implementation. The checks above were automated. The original manual journeys were not individually repeated during this pass. Earlier measurements remain historical. No blocking implementation findings for archive. This decision does not authorize production promotion.
