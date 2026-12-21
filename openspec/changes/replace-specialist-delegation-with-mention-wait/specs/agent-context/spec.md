# Agent context changes

## ADDED Requirements

### Requirement: Distinguish peer consultation from internal delegation

Discovery, context inspection and instructions SHALL agree with actual tool exposure. An eligible main Agent can discover `mention_agent`, its optional `wait` behavior, active peer handles and remaining hop allowance. Workspace peers MUST NOT appear as `task` choices solely because of membership. Discovery MUST NOT expand grants or expose private peer context.

#### Scenario: Discover the correct collaboration options for the current scope

- **WHEN** Architect has `tool_search`, `context_info` and `task` in a new single-Agent thread, then Security is invited and later removed
- **THEN** only while the peer is active can Architect discover `mention_agent`. Its schema describes the handoff default and the result of waiting. The context lists active handles and remaining hops without peer tools, hidden prompts or credentials. The helper remains `general-purpose` throughout. Delivering an already accepted result after removal does not expose the tool or grant permission to submit another call.

#### Scenario: Exclude coordination from child and zero-tool scopes

- **WHEN** a built-in helper, a preserved specialist or a main Agent with empty `system_tools` attempts to discover or invoke `mention_agent` in a multi-Agent thread
- **THEN** none receives or can invoke the coordination tool. The historical parent can still discover its own pinned specialists under the existing `task` grant. New bindings cannot discover those specialists as delegates, even through stale instructions.

### Requirement: Preserve public member inputs across peer waits

Authorized thread Agents SHALL retain access to accepted public member messages and their attachment references within their own snapshot across suspension, continuation and cancellation after consumption. Fresh context, checkpoint updates and `search_history` MUST agree on eligible member messages. No unexecuted queued input, future answer, private tool record or unpublished synthesis may become visible through this rule.

#### Scenario: Read a consultation prompt while the caller waits and after it continues

- **WHEN** an attached member prompt starts a waiting consultation with a new peer and a peer with an existing checkpoint, and another Agent joins after synthesis
- **THEN** each sees the original message once with its authorized attachment manifest in context. Searching for its marker returns the same author and message reference. An answer added above the reader's snapshot stays outside the result. The caller's own tool results retain their original call order without exposing them to peers.

#### Scenario: Distinguish consumed input from cancelled queued work

- **WHEN** a member redirects a parked caller after its first input was consumed, and a later Agent inspects history that also contains an unexecuted cancelled request
- **THEN** the later Agent can find the consumed message and its attachment reference in context and history search. The unexecuted request, its files and any unpublished synthesis are absent.
