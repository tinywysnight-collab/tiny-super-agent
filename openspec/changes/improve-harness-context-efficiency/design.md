# Design

## Context

The native candidate in redesign-built-in-agent-harness already uses Deep Agents offload, checkpoints and summarization. LangChain call counters operate on a graph. A delegation spans multiple graphs with independent Workers and SQLite leases.

## Goals / Non-Goals

Bound amplification and preserve evidence without forcing delegation, introducing domain-specific caching, changing ordinary replies or turning on the candidate in daily operations.

## Decisions

1. Use the durable dispatch ID as batch identity. In a short write transaction reserve estimated input for each physical attempt. Reconcile by request ID against model receipts. Charge reported input once. Keep conservative reservations for unknown usage. Apply the parent allowance to the group while retaining each run's existing limits. Reserve staged headroom for child wrap-up, parent synthesis and evaluation. Stop excess requests with an observable reason. Standalone runs retain their prior limits.
2. Offer a read-only snapshot reader exclusively to isolated siblings. Reference accepted MCP receipts from the dispatch or a peer in the same batch. Check the same workspace, Agent version, acting member, active lease, enabled read-only tool and credential revision on every read. Return at most 20 descriptors per page or 4,000 characters per window. Never substitute a cached value for a live call. Use source references instead of duplicating remote output in logs.
3. Keep the native summarizer. Scale the output allowance from 1,536 tokens at a 32,000-token window to at most 6,144 tokens. Preserve recent exchanges by default. Only reduce bodies with a recoverable source when the serialized request still overflows.

### Semantic summary requests

1. Reuse the active model binding, including any authorized failover, and the existing stream reader. Request no tools. Accept compatible complete JSON responses as well. A connection already known to require plain JSON uses only the overall and collection limits. A partial, empty, malformed or truncated reply cannot enter history or the cache. Fall back to the deterministic evidence references in the same reduction without a second attempt.
2. Replace the size-based 30–90 second limit. For streams allow 30 seconds for first meaningful content or reasoning, then 30 seconds between increments. Ignore heartbeats, blank deltas, role-only events and usage records. Cap the whole request at 120 seconds or the remaining collection time, whichever is shorter. This lets a progressing answer finish while a silent provider releases the Worker earlier. Record the timeout stage and safe timing data. Never log summary text or reasoning.
3. In one admission transaction, check room for the summary plus an estimate of the following collection request against the run allowance and any shared ceiling. If both cannot fit, skip the summary, record the budget reason and retain deterministic references. On success reserve only the summary. Recheck the collection deadline at admission and immediately before dispatch. If the deadline passes between those checks, mark the attempt as unsent and release its reservation. The subsequent request needs fresh admission because a sibling may spend the available headroom first.
4. A provider HTTP 429 before generation releases the corresponding estimated reservation once unless the response contains usage or generated choices. Use trusted transport evidence tied to the same run and request, including during verifier admission. Keep every request and failure event. A timeout, disconnect, ambiguous server error or missing usage still leaves the estimate in place. Reported input wins even if the summary proves unusable, including a usage frame followed by a stalled stream.

### Admission by stage

Use cumulative ceilings against the dispatching Agent's input limit, which defaults to 1,500,000 tokens. A serialized request contributes roughly one input token per three bytes plus a fixed allowance of 64 until a provider receipt supplies a count. The stage limits apply to the whole batch. Unspent headroom carries forward.

| Stage | Cumulative ceiling |
| --- | --- |
| Child collection and compaction | 75% |
| Child wrap-up and verification, parent collection | 85% |
| Parent reserved synthesis | 95% |
| Parent verification | 100% |

If the next collection request cannot fit, stop reading and try the existing single tool-free finalization path. A reserved request can also exceed its ceiling. Record that failure and keep saved observations available. Explicitly requested recovery is separately metered.

### Matched review

Repeat the PR #2 workflow with the original two reviewer slots, verifier, criteria, model bindings, read permissions and 1,500,000 input tokens. Check base and head revisions against the original MCP receipts. Compare completed semantic summaries per attempted request, skipped reductions, changed files with observed source content, actual automatic revision attempts and independently supported, refuted or unresolved findings. Keep provider substitutions, unavailable evidence and changed revisions visible as limitations. A single comparison cannot isolate the effect of each change.

## Risks / Trade-offs

Estimates can differ from provider accounting. An unexpectedly expensive receipt may cross the threshold, so exclude further collection once observed. Missing receipts can stop work early. Reuse is explicit to avoid stale observations. A huge unsaved message may still fail safely. Roll back by draining candidate Workers and using the compatibility mode for new requests.

## Migration Plan

Initialize the additive read-scope table before enabling updated Workers. Older observations lack proof of the original read scope and stay private. Drain active delegation batches before a rollback.
