# agent-context Specification

## Purpose

An Agent can check its capabilities, working plan, time and remaining context, then recover relevant information without expanding its authority.

## Requirements

### Requirement: Discover authorized tools and procedures

An Agent granted `tool_search` SHALL list or filter its own enabled tools, supplying plugins, pinned skills, eligible delegates, and any active multi-Agent thread `mention_agent` coordination capability by name or description. Results MUST identify the source, callable name or read-only discovery path, and current availability without unlocking schemas, installing packages, or widening access.

#### Scenario: Discover a deferred operation and a skill

- **WHEN** an Agent with eight MCP operations, a wheel and a skill searches for a matching operation and procedure
- **THEN** it receives the correct scoped paths and source names. The operation becomes callable only after the metadata read and a later model turn. Reading a skill does not change grants.

#### Scenario: Separate a specialist catalog from its parent

- **WHEN** a parent and a specialist search for each other's private tools or skills
- **THEN** neither receives the other's entries, secrets or mount paths. No matches returns an empty result, and a request to install or elevate can only be explained or referred to an administrator.

#### Scenario: Discover mention_agent only in multi-Agent threads with system tools enabled

- **WHEN** a main Agent with `tool_search` runs first in a single-Agent thread and then in a multi-Agent thread alongside an invited peer (and delegates to a specialist subagent inside that multi-Agent thread)
- **THEN** `mention_agent` is absent in the single-Agent thread and inside the specialist subagent, appears as an active AgentOS thread-coordination tool for the main Agent in the multi-Agent thread, and is omitted whenever an Agent version disables all `system_tools` (`[]`).

### Requirement: Inspect working context and the local clock

Independently granted `context_info` and `current_time` SHALL return a bounded view of the executing scope and a timestamp in UTC or a requested IANA zone respectively. Context includes the active Agent, visible virtual roots (including the thread's `/shared/` prefix), effective model, eligible delegates, active thread peer Agents (`@handle` and display name) with remaining autonomous hop budget, and remaining run/context limits without host, endpoint, prompt or credential data.

#### Scenario: Check context before delegating

- **WHEN** the Agent checks its context after one model turn and before delegation
- **THEN** it sees the current model, available delegate names and models, remaining calls, time and token estimates labeled as estimates. A specialist sees only its own scope. Inspection changes no model or grant.

#### Scenario: Check time without a network connection

- **WHEN** an Agent without Web search requests UTC, `Asia/Shanghai` and `Invalid/Zone`
- **THEN** the first two results contain the zone and offset at the current instant, the third reports an invalid zone, and no HTTP lookup occurs.

#### Scenario: Inspect thread Agent roster, /shared/ root, and remaining hop allowance

- **WHEN** `@architect` executes at `hop_index = 1` (`max_hops = 3`) in a thread shared with active `@security-reviewer` and removed `@perf-reviewer` and invokes `context_info`
- **THEN** the result lists `/shared/` among visible virtual roots, discloses active peer `@security-reviewer` (excluding removed `@perf-reviewer` from active handoff targets and omitting peer private tools or secrets), and reports `hop_index = 1`, `max_hops = 3`, and `remaining_hops = 2`.

### Requirement: Recover the plan and published history

Independently granted `read_todos` and `search_history` SHALL return the current invocation's latest checklist and bounded matching `public` conversation excerpts visible within the Run's `snapshot_msg_seq` (plus merged inputs) respectively. History search is limited to the main Agent's current thread, identifying each excerpt's speaker while excluding post-snapshot peer messages, non-public scopes, hidden reasoning, other threads, drafts and raw attachments.

#### Scenario: Find an earlier decision after a pause

- **WHEN** the Agent writes a two-item plan, asks a question, resumes after a restart, then reads the plan and searches for `violet-92`
- **THEN** the latest items retain their statuses and a matching published message has a stable reference. A token present only in another thread, a draft or a trace yields no such hit.

#### Scenario: Search speaker-attributed public messages across participating thread Agents

- **WHEN** member `alice` posts one note containing `amber-41`, `@architect` and `@security-reviewer` each assemble and publish `amber-41` in their replies (without literal `amber-41` in their trigger prompts) while `@architect` writes `amber-41` in private `/scratch.md`, and a parallel peer later publishes `late-peer-88` after a slow peer's `snapshot_msg_seq`
- **THEN** a post-stage `search_history` for `amber-41` returns exactly three `public` excerpts attributed to `alice`, `Architect`, and `Security Reviewer` (omitting `/scratch.md`), while the slow peer's in-stage `search_history` (including paginated cursors) returns zero hits for `late-peer-88` until a subsequent stage or turn.

### Requirement: Request context compaction within the current budget

An Agent granted `compact_conversation` SHALL be able to request a summary of its eligible older context while preserving the recent exchange, outstanding tool pairs, virtual files, permissions and published history. Compaction SHALL use the same model accounting, hard limits and recovery rules as automatic summaries.

#### Scenario: Compact eligible context and keep working

- **WHEN** an Agent with an unlocked MCP operation and a saved note requests compaction after reaching the engine threshold
- **THEN** one summary is charged to that run, the original transcript remains visible, and the next turn can use the operation, plan and note without repeating completed calls.

#### Scenario: Refuse premature or over-budget compaction

- **WHEN** the history is too short or a summary would exceed a hard run limit
- **THEN** a premature request reports no change and consumes no summary call. A hard limit retains its existing terminal reason and prevents dispatch. Neither outcome discards the original context.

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
