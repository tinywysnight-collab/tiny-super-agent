# Proposal: Upgrade Agent Harness v2

## Why

Live multi-model benchmarks on large tool-heavy workloads (100+ file PRs) exposed four architectural bottlenecks in the current general-purpose harness:
1. Large structured tool outputs are stored as monolithic line-numbered blobs under `/large_tool_results/<id>`, forcing models to spend dozens of turns computing line offsets and paging windows.
2. Budget remaining is hidden until 80% exhaustion, and abrupt tool removal without an explicit "Unverified / Low Confidence" section encourages models either to over-think or to overstate unverified claims.
3. Context compaction is purely mechanical and triggers late, losing intermediate findings stored in reasoning traces and lacking observable semantic compaction fallback.
4. Parallel child delegation had a lower default and does not guide child contexts to return concise structured findings rather than raw evidence dumps.

## What Changes

- **Stage 1 (Virtual evidence files + Manifest + `query_saved_result`)**: When a large structured JSON result is saved, materialize a compact `/large_tool_results/manifest/<id>.json` and per-item virtual files under `/large_tool_results/items/<id>/<key>.txt`, return a concise manifest summary + paths in the tool preview, and expose a built-in read-only `query_saved_result` tool (parallel-safe, exempt from external `TOOL_LIMIT`) supporting dot-path key lookup and `field=value` / `field~substr` filtering without provider-specific hardcoding.
- **Stage 2 (Visible budget + Gentle wrap-up + Explicit Unverified section)**: Surface remaining turns and input budget on every collection turn, issue gentle wrap-up guidance before hard stop while tools remain available, and explicitly instruct synthesis to place unverified items in an "Unverified / Low Confidence" section instead of presenting assumptions as confirmed facts.
- **Stage 3 (Structured working notes + Early two-tier compaction + Observable degradation)**: Guide structured `/working_notes.md` maintenance (`Checked`, `Confirmed Findings`, `Pending / Unverified`); clear old tool outputs earlier (Tier 1, zero LLM cost, at ~55% window), and when Tier 1 still exceeds ~72% window during collection, run a bounded Tier 2 LLM semantic summary — explicitly recording `compaction_degraded` in `run_events` (localized in EN + zh-CN) if the summary call fails before falling back to Tier 1.
- **Stage 4 (Subagent structured findings + parallel `child_limit=4`)**: Raise default isolated `child_limit` to `4` so multi-worker setups run 3-4 slices in parallel, and guide `delegate_contexts` children to return concise structured findings (`Confirmed`, `Clean`, `Unverified/Gaps`) so parent context stays lean.

- **Stage 5 (Prompt-cache stability and single-pass delegated synthesis)**: The first live v2 benchmark raised PR review usage to 5.0M input tokens with a 7% cache-hit rate (64% before v2). Keep the system prompt constant across collection turns by sending the changing status at the end of the request, clear old tool output in batches so the rewritten history stays stable between batches, and withhold the in-process `task` tool from the parent once its delegated reports have returned.

## Impact

- 100% general-purpose across all tools and providers (zero GitHub or vendor literals in harness modules).
- Backwards-compatible with all existing `/large_tool_results/<id>`, `/large_tool_results/raw/<id>`, and `/large_tool_results/index/<id>` paths.
