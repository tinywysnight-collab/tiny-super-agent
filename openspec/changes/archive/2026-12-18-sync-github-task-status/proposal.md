# Proposal

## Why

A task created for a GitHub pull request shows the Agent's execution state even when the pull request has merged.

## What Changes

- Keep the GitHub status of linked pull requests and issues alongside the existing task state. Display both in task lists, Router cards, the conversation tree, Trace Explorer rows and conversations without letting historical backfills reorder conversation-tree activity.
- Refresh previously linked pull requests and issues in watched repositories and append one external update per observed transition without generating model work.
- Provide execution comparison by run and step details by model call, following the PR evaluation reports.

## Capabilities

### New Capabilities

### Modified Capabilities

- `event-channels` adds lifecycle synchronization, historical reconciliation and status display.
- `trace-explorer` adds run and model step tables.

## Impact

The change extends the PostgreSQL channel mapping, Worker poller, authorized task and thread responses, and live workspace. Existing channel credentials and polling intervals apply.
