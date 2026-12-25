# Spec Delta

## MODIFIED Requirements

### Requirement: Discover authorized tools and procedures

An Agent with at least one enabled capability group (granting `tool_search`) SHALL list or filter its enabled tools, plugins, pinned skills, `general-purpose` helper, and multi-Agent `mention_agent` coordination without widening access. Mid-run deferred MCP tool unlocking SHALL disclose schemas inline on Anthropic (falling back on HTTP 400/422 rejection) or append-only by first-read order elsewhere so prior prefix bytes stay stable.

#### Scenario: Discover a deferred operation and a skill

- **WHEN** an Agent with `files_read`, eight MCP operations, a wheel and a skill searches for a matching operation and procedure, and unlocks two deferred MCP operations across separate turns
- **THEN** it receives the correct `/mcp-tools/main/...` and `/skills/main/...` paths with deferred MCP operations reporting `callable_now: false` until their `/mcp-tools/main/.../SKILL.md` file is read, Anthropic requests keep top-level `tools` unchanged via anchored inline `tool_addition` blocks (or fall back automatically if rejected by a proxy), non-inline protocols append newly unlocked tools strictly in first-read order without shifting earlier tools, and reading a skill does not change grants.

#### Scenario: Separate the built-in helper catalog from its parent

- **WHEN** a main Agent with `collaboration` runs inside a multi-Agent thread alongside another enrolled workspace peer and delegates to its built-in `general-purpose` helper, and each invokes `tool_search`
- **THEN** the main Agent discovers `task` (`general-purpose`) and `mention_agent`, the `general-purpose` child discovers only inherited non-main tools without `task`, `export_file`, or `mention_agent`, neither scope discovers workspace specialists under `task`, and no scope receives another thread peer's private tools, secrets or mounts.

#### Scenario: Discover mention_agent only in multi-Agent threads with system tools enabled

- **WHEN** a main Agent with `collaboration` runs first in a single-Agent thread and then in a multi-Agent thread alongside an invited peer (and delegates to its `general-purpose` child), versus an Agent whose `collaboration` group or all `capability_groups` (`[]`) is disabled
- **THEN** `mention_agent` is absent in the single-Agent thread, inside the `general-purpose` subagent, and on any Agent lacking `collaboration`, and appears as an active AgentOS thread-coordination tool only for a `collaboration`-enabled main Agent in a multi-Agent thread.

#### Scenario: Discover generate_image only when an image connection is bound

- **WHEN** a standard Agent without `image_model_connection` and an image-enabled Agent bound to `Nano Banana Studio` (plus its `general-purpose` subagent) each invoke `tool_search`
- **THEN** `generate_image` is absent on the unbound Agent and on unrelated thread peers, and appears as an immediately callable AgentOS image-generation operation on both the image-enabled main Agent and its `general-purpose` subagent without exposing credentials.

### Requirement: Request context compaction within the current budget

An Agent granted `compact_conversation` (or reaching automatic summarization thresholds) SHALL compact eligible older context while preserving recent exchanges, tool pairs, virtual files, permissions, and published history. Pre-summarization argument truncation SHALL run ahead of full compaction, and generated summaries SHALL prepend a structured working-state anchor covering touched paths, active checklist items, completed write receipts, and high-priority user constraints.

#### Scenario: Compact eligible context and keep working

- **WHEN** an Agent with an unlocked MCP operation, active `write_todos` items, touched virtual or `/shared/` files, and user constraints requests compaction or crosses the automatic threshold
- **THEN** one summary is charged to that run, the summary prepends a `[Preserved Working State]` anchor block preserving touched paths, pending checklist items, completed mutating tool names, and key user constraints (enriched via `kind="decision"` `noul` scoring when active), the original transcript remains visible, and subsequent turns continue without repeating completed calls.

#### Scenario: Refuse premature or over-budget compaction

- **WHEN** the history is too short or a summary would exceed a hard run limit
- **THEN** a premature request reports no change and consumes no summary call. A hard limit retains its existing terminal reason and prevents dispatch. Neither outcome discards the original context.
