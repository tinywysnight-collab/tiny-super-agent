# Proposal

## Why

The Observability dashboard shows aggregate health while detailed traces live in individual conversations. Members need a way to find a specific run and compare the work behind several tasks without manually collecting logs.

## What Changes

- Add a searchable list paginated by task to Observability using the current viewer's conversation access. Show each task's current status and totals. Expand a task to see its runs in sequence and open one in the existing trace inspector.
- Select distinct tasks across searches and compare model turns, tokens, execution time, cache use, tool failures and estimated cost side by side.
- Show missing measurements explicitly and support English and Simplified Chinese.

## Capabilities

### New Capabilities
- `trace-explorer` provides cross-conversation trace discovery and task comparison.

### Modified Capabilities
None. This change builds on the trace collection and inspector in `add-observability`.

## Impact

Add authenticated read endpoints, browser controls and regression tests on the merged observability branch. Reuse PostgreSQL run, span and billing records and the current thread access rules. No new telemetry, schema migration or external provider is needed.
