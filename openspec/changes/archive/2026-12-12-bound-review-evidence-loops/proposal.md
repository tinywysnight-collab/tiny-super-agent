# Proposal

## Why

A PR review made 145 file reads before its 179th model request returned HTTP 429. A second review with a different model and no Skill completed, but 885 of 2,565 requested lines overlapped earlier requests, and the run spent about 10.8 million reported input tokens, roughly 90% of it in turns that only paged evidence the Worker had already saved.

The controls built for those runs are implemented against one provider. The Worker recognizes evidence tools by the names `pull_request_read`, `get_file_contents` and `get_check_runs`, binds a review to a `github.com` pull request URL, injects a `review_directories` parameter into a third-party tool schema, rewrites that provider's results, classifies its own unavailable sources, and lowers the evidence eviction threshold only for those tools. Other sources currently lack the same progress accounting. A general-purpose Agent needs those controls even when the task uses no MCP server or Skill.

Three further platform behaviors prevent a long task from finishing. A tool failure outside the GitHub file read terminates the whole run instead of returning to the model. The evidence eviction threshold is also the read-back window, so a long source can be retrieved only a few hundred lines per turn. And nothing bounds the message history itself: each of 147 paging turns resent an average of 65,000 input tokens, so cost grew with evidence volume multiplied by context size.

The same runs show that the Worker cannot survive its own provider. A 150-second read timeout on the shared model client ends a run whose last call was 10 seconds short of succeeding, HTTP 429 is never retried, and every transport failure is recorded as one undifferentiated code. A general-purpose Agent that reads external sources also has no boundary between tool output and instructions, no idempotency for a state-changing tool call, and no way to keep a wide search out of its own context.

Comparing these seven controls with how other agent harnesses handle the same failure modes shows where the plan as written would still leak. Loop detection is binary, so a run can repeat a call indefinitely without being stopped, and a signature match alone cannot see a loop that alternates between tools. Retries have no jitter and no `Retry-After` handling, so concurrent runs synchronize into a second wave of refusals, and a 429 that reports an exhausted quota would be retried although waiting cannot clear it. Compaction has no stated threshold relative to the model's context window, no rule that the most recent turns stay complete, and no way back to the detail it dropped. The idempotency key does not say who generates it, so a model-chosen key could defeat reconciliation. The untrusted-content boundary has no label in the audit trail, a run-wide limit terminates without first telling the Agent, and child contexts have neither a concurrency ceiling nor a resumable identity.

## What Changes

- Make evidence handling a domain-neutral Worker capability. Track actual delivered intervals on immutable artifacts within the current authorization scope. After two stale evidence turns show repeated evidence and known gaps; after a third stale turn reserve one summary.
- Enforce one cumulative run input budget and at most one reserved tool-free synthesis per run, independent of which tools produced the evidence.
- Separate the eviction threshold from the read-back window, evict by result size rather than by tool identity, and state each saved result's length and outstanding positions in its preview.
- Return an ordinary tool failure to the model as that call's failed result and continue the run. Authentication, authorization, approval and lease supersession stay terminal.
- Remove the provider-specific review path: no tool-name checks, no pull request URL binding, no injected tool parameters, no provider result rewriting, no provider-owned gap labels, and no per-tool eviction threshold.
- Keep Skills optional guidance. An Agent completes a review with no Skill selected, with any enabled MCP tool, and with no MCP server at all.
- Classify a model call failure as a timeout, a rate limit, an authentication failure, a content rejection or a transport error. Retry a timeout that produced no output, a rate limit and a transport error with exponential backoff, keep a per-call timeout separate from the run deadline, and count reported usage once per completed call. Add jitter to every wait, honor a provider's `Retry-After` indication, bound the attempts and the total retry time, and do not retry a rate limit that reports an exhausted credit balance, spend limit or usage limit.
- Use a fallback model connection only when an Agent version names one and the primary connection has exhausted its retries, and record the switch.
- Compact the conversation history when it exceeds its budget, retaining recorded findings, evidence references, delivered coverage, outstanding gaps and unresolved questions while keeping tool-call pairing valid. Express the budget as a fraction of the model's context window, compress the oldest records first, keep the most recent turns complete, and carry a retrievable reference to the compacted transcript.
- Recognize repeat proposals, reuse verified immutable reads, and refresh live sources. Apply a finite model-turn ceiling even without usage receipts. Escalate a repeated signature through observe, block and stop tiers instead of a binary decision, count a repeat once per model turn and only when the arguments and the result both match, never block a mutable or unknown-freshness source, and detect a repeating sequence of tool names that does not grow coverage.
- Enforce a wall-clock deadline, a per-tool call ceiling alongside the run input budget, and warn the Agent of the remaining budget before a run-wide limit ends collection.
- Present every tool result to the model as data from an external source, and never let its text change the system prompt, the tool list, the approval scope, a run budget or a Worker decision. Record a trust label with each receipt and retain the chain from the user request to the policy decision.
- Give every state-changing tool call an idempotency key that the Worker derives and the model cannot override, and reconcile an unknown outcome before repeating a submission.
- Allow a run to delegate a bounded sub-task to a child context that returns only its conclusion and evidence references, with a concurrency ceiling and a resumable session identity per child.

Measure quality and cost together on the same immutable input, both on a PR and on a document task with no Skill. Record model turns, repeated reads, cumulative reported input and correctly supported findings for the baseline and candidate.

## Capabilities

### New Capabilities

### Modified Capabilities

- `task-conversations` gains domain-neutral evidence coverage, a deterministic transition to synthesis, a run input budget, size-based evidence eviction, recoverable tool failures, model call resilience, history compaction, a tiered loop ladder with pattern detection, multi-dimensional budgets, an untrusted-content boundary with a provenance chain, idempotent writes and bounded child-context isolation. It loses the provider-specific directory scoping and patch paging requirements, and its partial-review requirement becomes provider-neutral.

## Impact

Worker evidence handling, checkpointed progress, model-facing evidence, tool error handling, model call retry and fallback, message history construction, run and per-tool budgets, write reconciliation and localized execution-log events. Applies to any configured model, any enabled MCP server and any Skill selection, including none.

The added harness controls are ordered in [design.md](design.md) under `## Priorities` and tagged on each task in [tasks.md](tasks.md). P0 covers the loop ladder and model call resilience, which stop a run that cannot otherwise finish. P1 covers history compaction and Worker-generated idempotency keys, which stop cost and duplicate effects from compounding. P2 covers the budget warning, the provenance chain and the child-context ceiling, which make boundaries auditable and bounded. Implementing in that order means a partially landed change still removes the most damaging failure mode first.

Earlier implementation evidence covers a provider-bound prototype. Revalidate the affected behavior, including evidence-reader selection, review progress binding, the scoped changed-file page, the supplemental gap classification, the recoverable file-read path and the per-tool eviction threshold.

Removing the built-in `github_readme` engine tool, its delegation continuation and its README module is out of scope for this change. Publication approval and pull request tracking keep their current behavior, and the existing publication reconciliation becomes the first instance of the general idempotency requirement rather than a separate mechanism.
