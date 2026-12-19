# agent-context Specification

## Purpose

An Agent can check its capabilities, working plan, time and remaining context, then recover relevant information without expanding its authority.

## Requirements

### Requirement: Discover authorized tools and procedures

An Agent granted `tool_search` SHALL list or filter its own enabled tools, supplying plugins, pinned skills and eligible delegates by name or description. Results MUST identify the source, callable name or read-only discovery path, and current availability. Search MUST NOT unlock a schema, install a package or grant access.

#### Scenario: Discover a deferred operation and a skill

- **WHEN** an Agent with eight MCP operations, a wheel and a skill searches for a matching operation and procedure
- **THEN** it receives the correct scoped paths and source names. The operation becomes callable only after the metadata read and a later model turn. Reading a skill does not change grants.

#### Scenario: Separate a specialist catalog from its parent

- **WHEN** a parent and a specialist search for each other's private tools or skills
- **THEN** neither receives the other's entries, secrets or mount paths. No matches returns an empty result, and a request to install or elevate can only be explained or referred to an administrator.

### Requirement: Inspect working context and the local clock

Independently granted `context_info` and `current_time` SHALL return a bounded view of the executing scope and a timestamp in UTC or a requested IANA zone respectively. Context includes the active Agent, visible virtual roots, effective model and eligible delegates with their configured models, and remaining run and context limits. No host information, provider endpoints, hidden instructions or credentials SHALL appear.

#### Scenario: Check context before delegating

- **WHEN** the Agent checks its context after one model turn and before delegation
- **THEN** it sees the current model, available delegate names and models, remaining calls, time and token estimates labeled as estimates. A specialist sees only its own scope. Inspection changes no model or grant.

#### Scenario: Check time without a network connection

- **WHEN** an Agent without Web search requests UTC, `Asia/Shanghai` and `Invalid/Zone`
- **THEN** the first two results contain the zone and offset at the current instant, the third reports an invalid zone, and no HTTP lookup occurs.

### Requirement: Recover the plan and published history

Independently granted `read_todos` and `search_history` SHALL return the current invocation's latest checklist and bounded matching published conversation excerpts respectively. History search is limited to the main Agent's current visible thread. It MUST exclude hidden reasoning, private execution data, other threads, drafts and raw attachments.

#### Scenario: Find an earlier decision after a pause

- **WHEN** the Agent writes a two-item plan, asks a question, resumes after a restart, then reads the plan and searches for `violet-92`
- **THEN** the latest items retain their statuses and a matching published message has a stable reference. A token present only in another thread, a draft or a trace yields no such hit.

### Requirement: Request context compaction within the current budget

An Agent granted `compact_conversation` SHALL be able to request a summary of its eligible older context while preserving the recent exchange, outstanding tool pairs, virtual files, permissions and published history. Compaction SHALL use the same model accounting, hard limits and recovery rules as automatic summaries.

#### Scenario: Compact eligible context and keep working

- **WHEN** an Agent with an unlocked MCP operation and a saved note requests compaction after reaching the engine threshold
- **THEN** one summary is charged to that run, the original transcript remains visible, and the next turn can use the operation, plan and note without repeating completed calls.

#### Scenario: Refuse premature or over-budget compaction

- **WHEN** the history is too short or a summary would exceed a hard run limit
- **THEN** a premature request reports no change and consumes no summary call. A hard limit retains its existing terminal reason and prevents dispatch. Neither outcome discards the original context.
