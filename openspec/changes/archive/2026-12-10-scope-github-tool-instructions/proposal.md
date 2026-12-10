# Proposal

## Why

The shared execution prompt describes GitHub tools as read-only and applies README rules to every GitHub question. An Agent with a merge tool can consequently decline an explicitly requested merge before it contacts the provider. Other plugins need to be able to describe their own operations without editing platform text.

## What Changes

- Keep shared execution guidance short and independent of providers and business tools.
- Compose the bound Agent's instructions, selected skill descriptions and enabled tool definitions. Load skill procedures on demand. Associate optional MCP server guidance with its own tools.
- Keep weather output guidance and README evidence rules with the relevant built-in capability. Preserve existing runtime grants, approvals, execution identity and evidence checks.
- Distinguish successful writes, rejected attempts and operations that were never attempted in the Agent's reply.

## Capabilities

### New Capabilities

### Modified Capabilities

- `agent-configuration` gains requirements for scoped execution instructions and truthful reporting of authorized operations.
- `http-mcp-connections` gains a requirement for discovery and scoped delivery of optional MCP server guidance.

## Impact

Affects Worker prompt assembly, built-in tool descriptions, MCP discovery metadata and runtime tests. Agent authors use the existing configuration UI. The change introduces no new credential type or approval flow.
