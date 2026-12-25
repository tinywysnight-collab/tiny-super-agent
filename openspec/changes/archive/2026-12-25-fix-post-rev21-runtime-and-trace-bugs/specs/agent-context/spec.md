# Spec Delta

## MODIFIED Requirements

### Requirement: Discover authorized tools and procedures

An Agent with any enabled capability group (`tool_search`) SHALL list or filter its enabled tools, plugins, pinned skills, `general-purpose` helper, and multi-Agent `mention_agent` without widening access. Mid-run deferred MCP unlocking SHALL omit mutating tools in `plan` mode, retain Anthropic inline `tool_addition` schemas alongside hydrated media blocks (with HTTP 400/422 fallback), and append by first-read order elsewhere.

#### Scenario: Discover a deferred operation and a skill

- **WHEN** an Agent with `files_read`, eight MCP operations (including mutating operations), a wheel and a skill searches for a matching operation and procedure, unlocks deferred MCP operations across separate turns (including a turn that also reads an image attachment on Anthropic and a turn running in `execution_mode="plan"`)
- **THEN** it receives the correct `/mcp-tools/main/...` and `/skills/main/...` paths with deferred MCP operations reporting `callable_now: false` until their `/mcp-tools/main/.../SKILL.md` file is read, `execution_mode="plan"` withholds mutating deferred MCP schemas from disclosure, Anthropic requests keep top-level `tools` unchanged and retain anchored inline `tool_addition` blocks and beta headers alongside hydrated user media blocks (or fall back automatically if rejected by a proxy), non-inline protocols append newly unlocked tools strictly in first-read order without shifting earlier tools, and reading a skill does not change grants.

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

An Agent granted `compact_conversation` (or reaching automatic thresholds) SHALL compact older context while preserving recent exchanges, tool pairs, virtual files, permissions, and history. Pre-summarization truncation and offloading SHALL spare protected-tail outputs and raw-coordinate post-summary messages, and summaries SHALL prepend a working-state anchor with touched paths, checklist items, mutating lineage receipts, and user constraints.

#### Scenario: Compact eligible context and keep working

- **WHEN** an Agent with an unlocked MCP operation, active `write_todos` items, read-only and mutating business tool receipts, touched virtual or `/shared/` files, and user constraints requests compaction or crosses the automatic Stage-1 (`60%`) and Stage-2 (`85%`) thresholds across multiple compaction cycles
- **THEN** current-turn and protected-tail large `ToolMessage` results remain intact when all messages fit inside the retained tail, subsequent Stage-1 offloading after an earlier compaction preserves all post-summary messages without coordinate-space truncation, full compaction charges one summary to that run and prepends a `[Preserved Working State]` anchor block listing touched paths, pending checklist items, only mutating business tool receipts from the active Run lineage, and key user constraints, the original transcript remains visible, and subsequent turns continue without repeating completed calls.

#### Scenario: Refuse premature or over-budget compaction

- **WHEN** the history is too short or a summary would exceed a hard run limit
- **THEN** a premature request reports no change and consumes no summary call. A hard limit retains its existing terminal reason and prevents dispatch. Neither outcome discards the original context.
