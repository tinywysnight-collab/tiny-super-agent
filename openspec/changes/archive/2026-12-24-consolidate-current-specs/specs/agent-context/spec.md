## MODIFIED Requirements

### Requirement: Discover authorized tools and procedures

An Agent with at least one enabled capability group (automatically granting `tool_search`) SHALL list or filter its enabled tools, plugins, pinned skills, the `general-purpose` helper (when `collaboration` is enabled on the main Agent), and active multi-Agent `mention_agent` coordination. Results MUST report the source, callable name or discovery path, and availability without unlocking schemas or widening access.

#### Scenario: Discover a deferred operation and a skill

- **WHEN** an Agent with `files_read`, eight MCP operations, a wheel and a skill searches for a matching operation and procedure
- **THEN** it receives the correct `/mcp-tools/main/...` and `/skills/main/...` paths and source names. The MCP operation becomes callable only after the metadata read and a later model turn (remaining unlocked across subsequent turns even if the model reuses sequential tool call IDs). Reading a skill does not change grants.

#### Scenario: Separate the built-in helper catalog from its parent

- **WHEN** a main Agent with `collaboration` runs inside a multi-Agent thread alongside another enrolled workspace peer and delegates to its built-in `general-purpose` helper, and each invokes `tool_search`
- **THEN** the main Agent discovers `task` (`general-purpose`) and `mention_agent`, the `general-purpose` child discovers only inherited non-main tools without `task` or `mention_agent`, neither scope discovers workspace specialists under `task`, and no scope receives another thread peer's private tools, secrets or mounts.

#### Scenario: Discover mention_agent only in multi-Agent threads with system tools enabled

- **WHEN** a main Agent with `collaboration` runs first in a single-Agent thread and then in a multi-Agent thread alongside an invited peer (and delegates to its `general-purpose` child), versus an Agent whose `collaboration` group or all `capability_groups` (`[]`) is disabled
- **THEN** `mention_agent` is absent in the single-Agent thread, inside the `general-purpose` subagent, and on any Agent lacking `collaboration`, and appears as an active AgentOS thread-coordination tool only for a `collaboration`-enabled main Agent in a multi-Agent thread.
