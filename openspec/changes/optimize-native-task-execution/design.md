# Design

## Context

Deep Agents already schedules multiple tools, supplies private files and todos, compacts history and applies native rubrics. Extra model turns, repeated large windows and buffered grading can dominate elapsed time even when the provider is making progress.

## Goals / Non-Goals

**Goals**

Use those native features across domains, reduce redundant context and distinguish a silent provider from active generation. Preserve the configured reasoning level and all trust boundaries.

**Non-Goals**

No domain-specific heuristics, forced parallelism, synthetic evidence, reasoning removal, new planner, new model, additional evaluation rounds or new database schema. The model still decides which safe operations belong together.

## Decisions

1. Add a concise common cue to native primary and general-purpose prompts. Preserve built-in instructions, deferred discovery, dependency ordering and recovery. Use the existing private working file, progress messages and todos. Reference notes by path when useful. Never inject their contents into privileged prompts.
2. Extend the existing outbound history projection with a deterministic trigger for a repeated large window backed by an immutable saved file. Use the same recoverable reference as existing pressure clearing. Preserve recent batches, sibling results, message order, provider tool reasoning and native graph state. Avoid sliding rewrites on unrelated turns. Mutable notes and ambiguous or failed reads remain intact.
3. Reuse the model stream decoder and the existing progress timeout mechanism. Ask for streamed usage on physical grading calls, returning a single complete response to the native rubric. Keep the isolated correction path and physical request caps. Use 30 seconds each for first meaningful output and idle progress and at most 300 seconds overall per grading request, clipped to the task deadline. Tool name and argument fragments count as progress. An ordinary JSON response is supported. Refuse incomplete, truncated or refused output. Preserve billing for partial usage without replay.
4. When the SDK drops the provider's tool reasoning, carry it only in the current transport and restore it to the adjacent assistant lookup by call ID before counting the outbound request. Keep private reasoning out of correction, recheck and logs. The native grader receives the same ordered labels used by validation and an explicit completion cue once lookup finishes. Keep the existing strict label and recheck rules.
5. Retain the negotiated JSON-only mode on the frozen candidate across Worker replacement. Consume that internal marker before delivery. Use the default streaming behavior for earlier candidates without a recorded mode.
6. Expose numeric timing and safe phase codes through existing events. Keep raw chunks and underlying exceptions out of published diagnostics. Use synthetic non-domain fixtures to test transport, privacy, budgets, persistence and isolation independently of model variability.

## Risks / Trade-offs

- Hints cannot guarantee a particular model will batch reads. Measure real turn count separately.
- Conservative duplicate matching leaves some repeated text in context to preserve provider compatibility and cache reuse.
- A slow initial response can still exceed the first-output limit. A continuously active stream remains bounded by the overall deadline. Explicit rejection of streaming must not cause unbudgeted calls.

## Rollout and rollback

Worker code takes effect on restart. No data migration or agent reconfiguration is required. Reverting the worker changes restores previous behavior while retaining existing transcripts and receipts.
