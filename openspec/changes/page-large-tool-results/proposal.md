## Why

During a PR review a text diff arrived in one MCP content block. JSON serialization escaped every newline. The Worker saved the entire diff as one physical line, so a model trying to page through the file could not reach later hunks by line number.

## What Changes

Preserve line boundaries in model-facing text, point the agent to its saved result and show evidence of subsequent reads in the thread execution log.

## Capabilities

### Modified Capabilities

- `task-conversations` gains pageable tool evidence and diagnostics.

## Impact

The Python Worker and thread execution log change. Existing receipts, model configuration and provider permissions remain compatible.
