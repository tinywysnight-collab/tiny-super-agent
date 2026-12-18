# Design

## Context

The Worker already polls GitHub issue and comment feeds. It fences writes with a channel lease. Ingestion creates an external message on a synthetic completed run. Trace search and comparison exclude that run.

## Goals / Non-Goals

Keep one canonical thread, retain authorization and allow upgrades without resetting cursors. Historical reconciliation covers linked pull requests and issues in enabled, watched repositories without bumping `last_activity_at` conversation-tree ordering for historical backfills. It does not attempt to reconstruct events that occurred between observations.

## Decisions

- Add nullable GitHub state and source timestamp plus a pending lookup time to the channel mapping. Reuse the existing authorized joins for list, Router card, conversation-tree, Trace Explorer and detail reads.
- Use feed snapshots for normal changes, including previously linked items from before onboarding. Use bounded detail requests (`/pulls/{number}` for pull requests and `/issues/{number}` for issues) for unresolved history and ambiguous closures. Perform HTTP outside transactions, with channel credentials scoped to the configured API host. Check lease ownership before persisting status and external messages together. Retain the latest source timestamp to ignore stale updates.
- A first observed open state needs no extra message. A historical closure or merge records a single external update stamped with the source transition timestamp (without emitting synthetic `run_events` that would reorder older threads to the top of the conversation tree). Keep changes separate from mention evaluation. Status messages attach to the ingestion run.

## Risks / Trade-offs

- Temporary failures or deleted PRs could starve the queue. Limit requests and postpone unresolved items so other entries can advance.
- Polling may skip transient changes. Report observed states only.

## Migration Plan

Apply additive idempotent DDL on initialization, then start the Worker to fill existing mappings. A rollback can leave the extra columns in place.

## Execution reports

Use the authorized trace selection and metering logic for a per-run report with up to 20 selected tasks. Retain the current multi-task comparison. The conversation inspector uses recorded chat spans and associated tool spans from the canonical attempt. Keep model content and tool payloads out of both reports. Expose missing and partial measurements explicitly. For single-attempt history without spans, recover steps from billing receipts joined to response timing and tool receipts by run and call ID. Label these rows as historical.
