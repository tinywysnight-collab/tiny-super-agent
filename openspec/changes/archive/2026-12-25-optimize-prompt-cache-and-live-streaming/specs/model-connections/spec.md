# Spec Delta

## ADDED Requirements

### Requirement: Mark Anthropic prompt-caching breakpoints on stable prefixes

Outgoing Anthropic Messages requests SHALL attach ephemeral prompt-cache control markers to the final offered tool definition, the system prompt block, and the final cacheable content block of the stable conversation prefix preceding the ephemeral tail message, never exceeding four cache breakpoints per request or tagging thinking blocks directly.

#### Scenario: Reuse cached tool, system, and conversation prefix tokens across multi-turn tool calls

- **WHEN** an Agent bound to an Anthropic Messages connection executes a multi-turn tool conversation with system instructions, offered tools, and prior assistant/tool messages ahead of the current turn's ephemeral tail notice
- **THEN** the wire request attaches `{"type": "ephemeral"}` cache markers to the last tool definition, the system instruction block, and the last non-thinking block of `messages[-2]` while keeping total `cache_control` markers at or below four.
