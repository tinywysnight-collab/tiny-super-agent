# Agent context changes

## ADDED Requirements

### Requirement: Distinguish peer consultation from internal delegation

Discovery, context inspection and instructions SHALL agree with actual tool exposure. An eligible main Agent can discover `mention_agent`, its optional `wait` behavior, active peer handles and remaining hop allowance. Workspace peers MUST NOT appear as `task` choices solely because of membership. Discovery MUST NOT expand grants or expose private peer context.

#### Scenario: Discover the correct collaboration options for the current scope

- **WHEN** Architect has `tool_search`, `context_info` and `task` in a new single-Agent thread, then Security is invited and later removed
- **THEN** only while the peer is active can Architect discover `mention_agent`. Its schema describes the handoff default and the result of waiting. The context lists active handles and remaining hops without peer tools, hidden prompts or credentials. The helper remains `general-purpose` throughout.

#### Scenario: Exclude coordination from child and zero-tool scopes

- **WHEN** a built-in helper, a preserved specialist or a main Agent with empty `system_tools` attempts to discover or invoke `mention_agent` in a multi-Agent thread
- **THEN** none receives or can invoke the coordination tool. The historical parent can still discover its own pinned specialists under the existing `task` grant. New bindings cannot discover those specialists as delegates, even through stale instructions.
