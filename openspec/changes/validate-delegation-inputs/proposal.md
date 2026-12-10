## Why

A PR reviewer handed two child threads a virtual path owned by the parent. Both children lacked the remote tool and could not open the parent file. One asked the user to provide evidence the parent already held.

## What Changes

Require dispatch plans to identify the business tools they need. Validate the entire batch against child capabilities, personal MCP grants and thread-local evidence. Return rejected work to the parent before creating children.

## Capabilities

### Modified Capabilities

- `task-conversations`: Validate workspace delegation inputs and continue on rejection.

## Impact

Worker graph, transactional dispatch and execution log. Existing MCP enforcement still applies on every call.
