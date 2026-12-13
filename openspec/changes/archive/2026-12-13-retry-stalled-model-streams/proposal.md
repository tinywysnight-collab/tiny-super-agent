# Proposal

## Why

A collection request in run `c0d92d4bfe384331826dd93fbcd98785` received output, then stalled for 150 seconds. The Worker stopped at attempt one even though the adapter still held every fragment privately. Restarting the whole task can repeat expensive work.

## What Changes

- Allow the existing collection retry policy to replace an unfinished, buffered event stream after a read timeout. Only the new complete response may reach the agent.
- Preserve completed exchanges, permissions, attempt limits, fallback policy, budget controls and the single reserved final summary.
- Count reported usage once per attempt, retain unknown input estimates and expose the recovery through the existing execution log.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `task-conversations` extends recoverable model calls to buffered stream stalls during collection.

## Impact

The change affects the shared Chat Completions adapter, request admission, tests and operator guidance. It introduces no new graph, model, dependency, table, business role or tool retry.
