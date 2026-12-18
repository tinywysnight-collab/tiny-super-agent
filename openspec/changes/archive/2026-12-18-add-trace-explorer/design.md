# Design

## Context

A thread has one task and multiple runs. Each run has one trace ID, possibly with multiple attempts. The current dashboard refreshes health and the thread inspector already renders the canonical trace.

## Goals / Non-Goals

Find a run and compare task-level effort without loading multiple conversations. Replay, scoring, output diffs and storage changes are outside this increment.

## Decisions

- Page by task ID ordered by the newest matching run sequence. Apply the cursor to the grouped maximum so earlier runs cannot create duplicate tasks. Filter by current task status. Match search terms and time windows against individual runs, then return all runs of each selected task in chronological order. Highlight specific hits. Apply workspace, effective membership and current channel scope before limiting the page. Use the same scope for comparison and reject unavailable selections as a unit. Return metadata only.
- Reuse the existing inspector through a run-specific thread link. Keep filters, pagination, disclosure state and selected task IDs in memory across language changes and back navigation. Reset them at logout.
- Show one checkbox per task. Use the stored task status in the list and comparison. A run that requested clarification retains its historical waiting state after a reply. Label past waits in both the list and the inspector. Only a current unanswered question prompts the user to reply.
- Compute each task's own metrics over its non-ingestion runs. Use the inspector's winning lease, count chat spans including nested model work and sum root durations. Where no spans survive, mark turn counts from model receipts as estimates. Use recorded start and terminal event times for historical durations when available. Missing durations stay unknown. Monetary and cache values come from the existing usage ledger.
- Bound summary requests and page size. Do not retrieve trace payloads or fetch one conversation per result. Long comparisons scroll horizontally.

## Risks / Trade-offs

Tasks can outlive telemetry retention. Mark unavailable or estimated figures and keep the inspector's legacy empty state. Preserve billing records independently of attempt-level trace retention. Clear stale data on access failure.
