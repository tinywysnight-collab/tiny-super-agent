# Proposal

## Why

A long task can lose a previously loaded MCP operation when history reduction hides the read that enabled it. The next call can then fail even though the bound Agent still has the operation and the graph retains its read.

## What Changes

- Keep previously loaded, still eligible operations available across semantic summaries and degraded compaction, including on checkpoint recovery.
- Preserve on-demand discovery, task and subagent isolation, existing authorization, tool closure and audit behavior.
- Keep reduced messages on the provider request without replaying files or adding model calls.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `http-mcp-connections` gains continuity of on-demand tool availability after history reduction.

## Impact

The native graph, controlled tests and operator instructions change. This applies to every task using deferred MCP tools. No storage migration, new dependency, review-specific behavior or budget change is required.
