# Super Agent harness review · 2026-12-12

Reviewed by Codex against the working tree on `feature/review-harness-and-connections` at base `5934868`, including uncommitted files. This is an engineering review of the Worker path from dispatch through model transport, evidence reads, history projection, delegation and publication. No product code was changed. No provider was contacted for a new review.

## Decision

Use the current reports to identify findings for human verification. A completed run does not establish that the requested scope was covered. Keep execution status, evidence coverage, and confidence in each claim separate. Do not automatically approve changes on the strength of a clean report.

## What the recorded runs establish

| Local task | Elapsed | Model requests | Input | Output | Key observation |
| --- | ---: | ---: | ---: | ---: | --- |
| 7196097a | 802.3 s | 16 | 702,948 | 62,806 | One run. Model requests took 783.3 s. Six MCP reads were denied. |
| 94b13875 | 1,511 s | 100 | 5,007,533 | 146,878 | Dispatch, three isolated children and parent synthesis. The last run took 820.9 s and made 33 model requests. |

These are historical workloads, not a controlled comparison of current code. The second parent's three extra in-process delegations predate the current suppression of `task` after isolated reports. Stage 5 still has a pending live comparison in [the change](openspec/changes/archive/2026-12-12-upgrade-agent-harness-v2/tasks.md). No semantic compaction was observed in these examples.

For 7196097a the model produced 57,442 reasoning tokens out of 62,806 output tokens. Calls 14 and 15 took 235.1 seconds together. Their subsequent tool results added no new covered lines. The tool-free final call took another 146.1 seconds. Nine MCP operation durations sum to 21.2 seconds and can overlap. Adding Workers cannot shorten most of this single-run critical path.

The first page contained 100 records. The model also fetched page two. Of the 100 materialized item views on page one, 24 were read in full by the recorded line ranges, including all 20 source entries and four test entries. The 20 entries cover 1,499 rendered lines including metadata. These were changes, not complete repository files. The manifest was read, but its summaries cannot substantiate the report's claim of reading all 100 diffs. Conversely, a denied full-file read does not mean the corresponding change was unavailable. Spot checks against the stored patch confirmed the default flag declaration and deletion branch in model_connections.py and the price revision migration in store.py. Severity and completeness still require judgment.

Local reproduction used read-only run_events, tool_calls and model_calls in the pilot database and the benchmark directory `.agentos/benchmarks/pr2-reasoning/glm-max-after-receipt-fix/glm-5.4/`. No private payloads are included here.

## P1 · Correctness

### 1. A truncated answer can be published as completed

[Stream assembly](src/agentos/model_stream.py#L79) accepts a text-only length stop. [Model handling](src/agentos/deep_model.py#L336) checks for filtering and refusal, then [records finish](src/agentos/deep_model.py#L451) based on tool calls. [Forced synthesis](src/agentos/evidence_harness.py#L864) checks for nonempty text and [publication](src/agentos/deep_execution.py#L506) marks the answer completed.

A temporary Worker receiving a JSON response with finish_reason=length and unfinished text recorded finish and completed. A separate SSE probe also returned finish. Preserve the provider stop reason, retain the partial output and surface incomplete delivery. Test both transports, forced synthesis and ordinary replies. Do not classify prose by keyword or require a wrapper around user-requested formats.

### 2. The progress detector stops useful work and rewards missed reads

[Batch accounting](src/agentos/evidence_harness.py#L343) treats nonempty saved queries as evidence using the request parameters. [Query errors](src/agentos/deep_graph.py#L376) are nonempty strings. Inline tool data outside the recognized readers can produce no event. [Cycle detection](src/agentos/run_guards.py#L107) then compares tool names alone.

Two isolated Worker probes demonstrated both errors. Two different read tools returned fresh pages one through three. The fourth request was forced into synthesis with tool_cycle despite six distinct results. Five lookups of nonexistent keys produced five zero streaks and no query rows in tool_calls. The [framework receipt list](src/agentos/deep_graph.py#L42) omits query_saved_result and read_child_evidence.

Return structured outcomes for found, empty, unavailable and partial. Compare source revision, delivered ranges or content fingerprints within the authorized scope. Only consider a sequence cyclic after confirming repeated outcomes. Record bounded receipt references for both readers. Add positive and negative progress tests with ordinary tools and without any Skill.

### 3. Materializing evidence is confused with delivering it

[Preview generation](src/agentos/deep_graph.py#L262) emits a manifest instead of the source body for a list. [Coverage accounting](src/agentos/evidence_harness.py#L338) counts the preview's newline characters as delivered source lines. In 7196097a the first 15 lines of the 4,987-line source were marked delivered this way. Item paths have independent coordinates. [Gap calculation](src/agentos/evidence_harness.py#L220) cannot reconcile these with the parent view or identify untouched items. [Ordinary completion](src/agentos/evidence_harness.py#L765) can skip the forced gap report.

Use canonical snapshot and item IDs with mappings between views. Track listed, delivered, omitted and unavailable material separately. Report delivery coverage only for a defined scope. An unscoped general request need not read every result. Expose coverage alongside the answer and preserve strict user output formats. A model-authored statement of scope alone is insufficient.

### 4. The final request can lose the evidence it must cite

[Tier 1](src/agentos/model_history.py#L41) replaces long tool results with handles. [The model adapter](src/agentos/deep_model.py#L272) applies it even on the [tool-free final call](src/agentos/evidence_harness.py#L833). Working notes are optional, capped at the first 12,000 characters. All 15 intermediate assistant turns in the single-run checkpoint had empty visible text. No working-notes write was recorded.

Offline replay of the checkpoint messages with current clearing and compaction at 128k and 0.8 kept an unchanged item response for only 5 of the 20 source entries. This held across synthetic system lengths of 0, 12k, 30k and 50k characters. At 12k, the projected history weight included 188,432 bytes of reasoning versus 37,752 bytes of tool messages. This is a projection experiment, not the exact historical provider request. References, fragments and reasoning may carry information, but cannot recover missing original material once tools close.

Pin a small set of source excerpts for consequential findings before finalization. Carry unresolved items, scope and references through compaction. Respect each provider's reasoning replay requirements. Check that a fact visible only in an early tool body remains verifiable on the final wire.

### 5. Successful semantic compaction can break the message sequence

[The semantic helper](src/agentos/deep_model.py#L193) uses a count-only cache, samples 400 characters each from at most 40 messages and slices by the last four messages. Four assistant rounds of four tool calls each with 46k reasoning characters per round and 13k characters per result passed the actual 128k trigger after Tier 1. A controlled successful summary returned system, summary, and four orphan tool results. The original human request and every corresponding assistant tool call were gone. This is reproducible independently of the historical performance issue.

Evict whole exchanges, preserve the active user request and validate the outgoing call/result pairs. Key reuse by context identity and digest of the evicted content. [The extra completion](src/agentos/deep_model.py#L219) bypasses ordinary model metering. It emitted no model_call in the probe. Account for its usage, elapsed time and attempt separately.

## P2 · Performance and observability

- [Child creation](src/agentos/delegation.py#L87) limits concurrency, not total briefs. Every child and the [synthesis run](src/agentos/delegation.py#L183) receive [independent run budgets](src/agentos/evidence_harness.py#L262). The 30-minute collection and 10-minute summary windows are per run. [Child instructions](src/agentos/delegation_graph.py#L50) explicitly deny access to parent handles. All three children fetched file lists again. Offer only scoped immutable slices under the same grants. Track whole-task spend and remaining work before choosing further delegation. Avoid imposing a single run's cutoff on a whole task.
- [Tool history annotation](src/agentos/evidence_harness.py#L695) changes the last tool body for one request only. Two consecutive captured requests without compaction contained 1,283 and 1,171 characters for the same tool message. Put the changing overview in the trailing status. The [prefix test](tests/test_harness_v2.py#L281) uses a short document and misses the saved-result path. Measure prefix reuse separately from generation latency.
- [Repeated read suppression](src/agentos/run_guards.py#L108) replaces the signature map every turn, so A/B/A reads lose earlier repeat counts. [Suppressed results](src/agentos/evidence_harness.py#L625) can resend the whole prior body. Compare requested ranges against retained coverage and current model visibility. A previously cleared excerpt can legitimately need a targeted reread.
- [Manifest generation](src/agentos/deep_graph.py#L487) emits paths beyond item 200 without writing those files. A 201-record fixture reproduced the missing last path. Emit a valid offset or a lazy view. Preserve an explicit distinction between absent material and zero findings.

## Acceptance before another large run

1. Lock in the deterministic reproductions above with actual provider payload assertions, including the successful compaction path. Use the raw request fixture for wire comparisons.
2. Use a frozen, access-scoped fixture with a known set of facts and omissions. Include evidence early and late, duplicate views, an unavailable source, and an interrupted answer. Compare citation correctness, unsupported claims, missed facts, repeated reads and coverage after final projection.
3. Only then compare single and delegated runs with the same snapshot, model, effort, Skill and permissions. Record the task's wall time, per-stage model time, total tokens including compaction, and quality measures. Never add concurrent durations to estimate elapsed time.

All 418 existing pytest cases passed across two runs. The first passed 406 and could not bind local sockets for 12. Both affected modules passed on rerun, 22 cases including the blocked 12. The additional probes were transient diagnostics, not committed regression tests. No live model benchmark was repeated.
