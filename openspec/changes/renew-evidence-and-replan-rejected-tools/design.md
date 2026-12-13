# Design

## Context

The original MCP refresh changes the receipt revision. The native snapshot path only checks the stored access token and rejects expired observations. A separate preflight rejects an entire invalid proposal before LangGraph receives any tool action.

## Goals / Non-Goals

Preserve permission boundaries and resolve renewable expiry across task types. Enable model-led correction without dispatching a rejected batch or resending an uncertain write. Leave the dedicated grading correction policy unchanged.

## Decisions

1. Reuse the existing OAuth exchange, encrypted credential store and receipt checks. Keep the grant revision for a continuing grant, compare the previous credential under the write lock and distinguish transport sessions by token. Network waits run outside database transactions. Explicit reconnection still changes authority.
2. At native boundaries consult the same scoped evidence sources as the existing access check. Refresh outside the transaction and keep synchronous snapshot, lease and publication checks authoritative.
3. Use LangChain ModelRetryMiddleware inside the Deep Agents collection policy. Only a typed pre-dispatch failure can request a new decision. A fresh transient notice identifies the reason and position. The native graph sees only the accepted decision. Reuse request reservations and model receipts. A tool retry would incorrectly run the original action again.
4. Do not infer a successful grading result from logs. Prefer the latest private recovery state. For an explicitly requested failed initial assessment only, read the single original LangGraph checkpoint lineage and rebuild the candidate using the original draft, plan and task checks. Renew only the same grant. Compare the complete snapshot digest to the unique initial checking receipt under the queue lock. Reuse the normal private retry handoff, original authority checks and cumulative budget. Reject ambiguous, changed or missing inputs without starting collection. This narrow operator recovery does not enable ordinary retry for arbitrary failures.

## Risks / Trade-offs

A writable credential may be replaced in flight. Compare grant revision and original token material before saving. A changed authorization cannot validate old receipts. A correction adds a paid request within the current time, turn and input limits.

## Migration Plan

Run deterministic checks and isolated acceptance. Restart the five idle Workers and inspect the requested failed attempt. Do not start a fresh collection. No database schema changes are planned.
