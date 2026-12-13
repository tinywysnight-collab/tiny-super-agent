# Proposal

## Why

A single unanswered MCP request can occupy a Worker until the collection deadline. In a controlled workspace, later quota exhaustion left the parent without a report and the thread with over 320,000 characters of raw tool receipts.

## What Changes

- Give MCP requests a deadline independent of the run deadline. Keep other reads alive and protect uncertain writes from replay.
- Share confirmed model quota exhaustion across Workers using the same workspace and provider configuration.
- Return a bounded account of completed work and gaps when synthesis fails. Allow the initiating member to request a separate, tool-free synthesis from authorized saved evidence.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `task-conversations` gains per-request MCP limits, shared quota protection and explicit synthesis recovery.

## Impact

The Python Worker, MCP client, shared SQLite state and authenticated task API change. Existing message history, approval scope and the limit of one reserved summary per run remain intact. No provider-specific task guidance is required.
