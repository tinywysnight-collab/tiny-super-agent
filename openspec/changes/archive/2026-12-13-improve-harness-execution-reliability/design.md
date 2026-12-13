# Design

## Context

See [proposal.md](proposal.md). The MCP SDK waits for JSON-RPC replies independently of HTTP read activity. Workers run in separate processes. A failed parent merge currently serializes unbounded direct results into an assistant message.

## Goals / Non-Goals

Keep long-running tasks responsive and preserve useful evidence across failures. A retry produces a fresh summary of the original snapshot. It cannot refresh sources or perform actions. The API is sufficient for this change.

## Decisions

1. Set the SDK session response timeout to 60 seconds, retaining the existing shorter run deadline where applicable. Translate a deadline failure to a safe receipt. Retire the failed session after siblings release it. HTTP timeouts alone cannot handle an accepted request with no JSON-RPC reply.
2. Persist a cooldown scoped to the workspace and model connection revision. For the environment binding use a fingerprint of the endpoint, model and credential. A process-local cache would allow sibling Workers to spend against the depleted quota. Wait five minutes or a longer provider delay capped at 24 hours. The pinned LangChain ModelRetryMiddleware retries a raw HTTP quota error in the stock control in `tests/test_shared_quota.py`. Its retry predicate is configurable but cannot share a binding's exhaustion across processes. Keep the existing transport classification, per-attempt metering, streaming and fallback rules in one place. Never layer automatic tool retries over a write of uncertain outcome.
3. Preserve completed child answer excerpts and receipt identifiers in a bounded partial message. Raw tool payloads stay in their original storage. Avoid another model call while the provider is unavailable.
4. Accept a failed run ID through an authenticated task endpoint. Atomically require the latest failure and the original execution member. Queue a separate run with the original model and policy, recheck access and pending effects before use and meter a single tool-free model request. Keep the original failure immutable and reject repeated recovery of that same run. Explicit recovery avoids silently spending or replaying effects during lease reclamation.

## Risks / Trade-offs

- A legitimate long read may time out. A failed read remains a named gap, preserving other work.
- A cooldown can outlast a quota reset. Expiry and revision isolation bound the impact.
- A saved snapshot may be incomplete or old. Recovery limits the answer to saved findings and states gaps. Use a new task when fresh observations are required.

## Migration Plan

Apply the additive schema before starting updated Workers. Drain pending recovery runs before rolling back the API and Workers. Older Workers do not implement the synthesis-only path.
