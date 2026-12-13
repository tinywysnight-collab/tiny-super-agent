# Design

## Context

The native rubric already provides a nested tool loop, structured verdicts and frozen revision criteria. The worker stores raw observations for replay but the model reads rendered content. Escapes can defeat literal lookup. A single common term can consume every available passage and discard the other results. Dictionary-backed MCP schemas can also reach dispatch with missing required fields.

## Goals / Non-Goals

Keep the same Deep Agents scheduling, ToolNode, file views, native rubric and single isolated revision. Generalize across tasks and providers. No new external access, embedding index, extra worker, model change, autonomous retry of business operations or domain-specific tool rules.

## Decisions

1. Validate required caller fields against the already selected MCP definition after access checks and before side effects. Use the existing tool response path for corrective feedback. Keep only safe identifiers and counts in local rejection events. A model must submit a corrected call under the normal execution controls.
2. Derive readable source segments from the frozen observations. Reuse the existing MCP block decoding and rendering rules. Keep the raw version for digest, authority and replay. Do not join across unrelated records, inject manifest text or expand partial windows. Resolve one-based root display ranges only within complete authorized sources. Scope ambiguous or unverifiable locations out of direct lookup.
3. Use the existing native status channel to associate actual tool calls and delivered file ranges with compact receipt references. Prefer the narrowest supported receipt range when the requested format allows. Keep citations optional and preserve caller-specified formats. The local grader tool can resolve a reference in the answer, with bounded excerpts and ordinary literal checks for contrary evidence. A numeric identifier is not authority.
4. Use the installed rubric's grader middleware and structured tool schema. An ordinary successful lookup exposes only the verdict next. Collect each literal separately. Merge overlapping windows within one receipt and segment in a batch, retaining the union of the text, source position and contributing checks. Limit a merged window to 2,200 characters. Preserve exact cited ranges separately and never rewrite the prior tool message. Bound the work for overly common terms by abandoning their incomplete result as soon as it cannot fit.
   Keep the shared ceiling of 48 passages including citations and both searches. Count a check only if all its passages fit. Prefer exact references and smaller complete sets, reserving at least one slot per remaining gap. Admit no truncated sample as complete. Report each unresolved check with its section and distinguish absent literals from overly broad queries to the native grader. Only a nonempty strict subset of successful checks permits one replacement batch. Require one new literal per gap in its original section. Invalid batches, all-unresolved batches and unresolved repairs close without a verdict. Verify exact assistant tool-call and tool-result delivery across both steps. Meter the combined result and keep original check and excerpt caps across the searches.
5. The conditional third request is an explicit exception to the active `guide-native-review-rechecks` and `improve-harness-answer-verification` two-request rules. It is reserved for the verdict after two legitimate complementary searches in this evaluation, never for a retry or a third lookup. Keep durable per-round admission and existing lease, authority, budget, cooldown, timeout and correction checks. Recheck and correction cannot inherit another evaluation's retrieval state.
6. Log counts and section numbers only. Localize summaries in the existing execution log. Keep backward compatibility with older records.

## Risks / Trade-offs

- A corrected query can still be semantically weak. Keep coverage gates, contrary observations, frozen criteria and failed-read restrictions. Never upgrade a gap on the basis of a citation alone.
- Rendering and original wire offsets differ. Use explicitly one-based display lines and retain receipt identity. Avoid duplicate matches from alternate projections.
- A third request consumes additional time and input. Reapply existing limits before each send. A worker replacement must not reset the cap.

## Rollout and rollback

No database migration or agent version change. Deploy via the existing API and Worker lifecycle. Reverting the code leaves original receipts and historical diagnostics intact.
