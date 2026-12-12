# Verification — upgrade-agent-harness-v2

## 2026-12-12 final verification — passed

**Scope.** All 15 tasks, six requirements and ten scenarios were checked. The verification covers execution and measurement. The model's recommendation on the real PR is unreliable for the reason below. It must not be used as an approval or rejection decision.

### Correctness checks

- HV2-01 and HV2-08. The manifest overflow control opens item 201 through the source window. A saved collection preserves the request prefix. Both recent four-read exchanges and the user request survive successful semantic compaction. The first summary produces a usage receipt, identical content reuses it, and changed content invalidates it.
- HV2-02, HV2-03, HV2-05 and HV2-06. Controlled requests verify a stable system prompt, trailing status, remaining budgets, wrap-up guidance, forced synthesis with no tools, stable clearing boundaries and a visible degradation event on a summary 429. The matched run below did not need semantic compaction.
- HV2-04, HV2-07 and HV2-09. The default ceiling is four, with lower explicit limits supported. The replacement Worker returned both findings on the original interrupted call for short and paged answers. New requests could inspect child evidence but could not initiate another delegation. The integrated controls ran in `tests/test_harness_v2.py` and the full suite.
- A separate isolated replay of the two real reports from the failed handoff (6,835 and 5,329 characters) used controlled model responses. Both complete stored answers matched the originals, the two lookup previews reached the next request and no second delegation was offered.

### Live PR #2 comparison

Both runs used GLM-5.4 Max, the reference request and Skill version, a history fraction of 0.8 and four available Workers. The isolated replay had read-only repository access. Head `3a69d49` and base `f534ad1` were checked before and after. All four Workers matched the checkout source digest. No comment, merge or other remote write was performed.

| Metric | Reference 94b13875 | Fixed 77fbc8df |
| --- | ---: | ---: |
| Elapsed seconds, first through last run event | 1,511.02 | 282.59 |
| Model receipts | 100 | 20 |
| Input tokens | 5,007,533 | 898,966 |
| Cached input tokens | 363,584 | 713,920 |
| Cached share | 7.26% | 79.42% |
| Output tokens | 146,878 | 15,752 |
| Tool calls / failures | 299 / 3 | 43 / 0 |
| Isolated child tasks | 3 | 0 |
| In-process subagent launches | 3 | 0 |

Totals include all parent and child runs. The replay had 20 accepted Max requests, no provider errors and 43 valid checkpoint tool messages. It read the Skill, retrieved the diff, performed five repository content calls and 15 local file reads. The input reduction was 82.05% and elapsed time fell 81.30%. The model chose different amounts of work. One pair of runs cannot establish a causal speedup or equivalent coverage. The replay did not exercise live delegation. The controlled replay above checks that path.

**Quality limitation.** The final report requested changes. It disclosed unread tests and documents and did not execute the PR test suite. Its top finding claimed that the boundary for untrusted results had disappeared. Tool message 13 contained both the deletion and its replacement. At `3a69d49:src/agentos/runtime.py:188` the prompt still treats external result content as data. The concern about server guidance in tool descriptions warrants separate assessment. The claim of complete removal is unsupported. The tool-count change also reflects an intentional product decision. The real PR has no exhaustive answer key. Keep claim verification and evidence retention on the redesign agenda.

**Excluded runs.** The first attempt lacked repository content access and exposed an interrupted-batch stall, fixed in the ordered receipt change. A second attempt (`bfe85e6e`) completed but its parent received an invalid-tool response instead of two accepted reports. Its recommendation is discarded. Preserving the handler for replay while filtering new model requests fixed this. Neither attempt is included in the measured pair.

### Integration checks

- Locked dependency sync, Ruff, strict mypy (35 files), source and wheel build and strict OpenSpec validation passed. The backend suite passed 434 tests with 92% coverage.
- The integrated browser suite passed 73 tests, including separate lost-response verification in the acceptance workflow. An isolated API and Worker smoke test produced a real GLM-5.4 receipt with 3,230 input tokens, three output tokens and no tools. These UI and smoke checks preceded the final delegation fix. The daily workspace stayed offline.
- Automated controls and the isolated live checks above ran. The manual UI journeys were not individually repeated. Earlier findings below describe the previous implementation.

## 2026-12-12 — blocked

Integrated checks passed on 2026-12-12 with 419 backend tests, 91% coverage, 73 browser tests, Ruff, strict mypy, locked build and strict OpenSpec validation. The additional probes below exposed behavior outside the passing controls.

- Completeness. 12/13 tasks, six added requirements and seven scenarios. Task 6.5 is open. No matched live PR replay on Stage 5 was performed. The earlier runs predate that implementation. Keep the regular API and Workers stopped.
- Correctness. Automated cases HV2-01 through HV2-07 ran in the full suite. Budget guidance, degraded compaction, default four-way child claims, stable clearing batches and synthesis tool filtering have passing controls. No live HV2-07 quality or cache comparison is claimed.
- Critical, HV2-05. The short-document control passes, but two raw consecutive requests with a saved collection and no compaction changed the same tool message from 1,283 to 1,171 characters. src/agentos/evidence_harness.py:695–704 appends the transient coverage overview to only the most recent receipt. Move transient guidance out of immutable history and test with a saved collection.
- Critical, HV2-03. Four batches of four tool calls with 46k reasoning characters per batch and 13k characters per result reached the semantic threshold at 128k and 0.8. A controlled successful summary left four tool messages without their assistant call and dropped the user request. src/agentos/deep_model.py:193–231 keeps four individual messages. Keep complete exchanges and the original request. The extra summary call also bypasses usage accounting.
- Warning, HV2-01. The design caps materialized items at 200 but the manifest lists paths for all entries. In a 201-record probe the last advertised file was missing. Align the guide with the actual manifest and items subdirectories and provide valid access for later entries.
- Coherence. HV2-04 changes the default to four while the active bounded-run delta still requires three. Reconcile both deltas. Keep the casebook local until the blockers and live comparison are resolved.
