# Design

## Context

The native task graph already has Deep Agents summarization, budget admission and a separate rubric graph. A model can run out of context on a single request despite a large remaining run allowance. The rubric transport replays exact native tool outputs and reasoning, so arbitrary message truncation can detach results or grant credit for absent text.

## Goals and non-goals

Share a small deterministic resource policy between both decision paths, without a second agent loop, new infrastructure, model calls, permissions, task-specific heuristics or user settings. Keep the frozen grading allowance, existing main compaction thresholds, delegation reserves and hard admission checks.

## Decisions

- Estimate current occupancy from the projected provider request, including tools, restored reasoning and a bounded allowance for the notice. Use the actual model window. At 60%, 75%, 85% and 90% progressively discourage repetition, narrow collection, prioritize remaining gaps and request closure. Recompute after projection and on fallback. Context can recover while cumulative input stays spent.
- Keep changing information in a transient final user suffix or message, outside untrusted results. Refresh balances for each physical retry, including after a model switch. Keep earlier messages and system text stable. This preserves the opportunity for prefix reuse, without assuming any provider cache hit.
- Use the existing durable usage and reservation ledger. For example, 5,000,000 input tokens give a soft closing signal at 4,000,000. Unused input stays available to either stage subject to tighter delegation limits. The existing deadline and turn or round cap apply separately.
- Keep Deep Agents native compaction for execution. After validating the entire grading transcript, use LangChain's last-message trimming with assistant boundaries and whole results for the grading wire view. At 85% aim for 75% occupancy and exclude already omitted batches from later estimates. Preserve the original task, inline references and latest complete batch. Avoid generated summaries of evidence and additional model expenses. Only credit retained sources after a response.
- At critical pressure, on the final slot or when another similar send looks unaffordable, expose only GraderResponse. Retain the existing 2,048-token output allowance and reject unauthorized calls before dispatch. Recheck exact serialized input against live limits before sending. Log counts and reason codes only.

## Risks and verification

Byte estimates are approximate. Keep measured usage authoritative and reject unsafe sends. After a reduction, evidence that was only in a removed batch can no longer support a pass. Prefer an explicit gap over unsupported verification. Exercise both transports with controlled HTTP responses, including provider fallback, protected batches, budget pressure and replay. No migration is required. Worker rollback restores the prior request projection.
