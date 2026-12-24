# Spec Delta

## MODIFIED Requirements

### Requirement: Discover authorized tools and procedures

An Agent with at least one enabled capability group (automatically granting `tool_search`) SHALL list or filter its enabled tools (including `generate_image` when the version binds an `image_model_connection`), plugins, pinned skills, the `general-purpose` helper (when `collaboration` is enabled on the main Agent), and active multi-Agent `mention_agent` coordination. Results MUST report the source, callable name or discovery path, and availability without unlocking schemas or widening access.

#### Scenario: Discover a deferred operation and a skill

- **WHEN** an Agent with `files_read`, eight MCP operations, a wheel and a skill searches for a matching operation and procedure
- **THEN** it receives the correct `/mcp-tools/main/...` and `/skills/main/...` paths and source names with deferred MCP operations still reporting `callable_now: false`. The MCP operation becomes callable only after reading its `/mcp-tools/main/.../SKILL.md` metadata file and advancing to a later model turn (remaining unlocked across subsequent turns even if the model reuses sequential tool call IDs). Reading a skill does not change grants.

#### Scenario: Separate the built-in helper catalog from its parent

- **WHEN** a main Agent with `collaboration` runs inside a multi-Agent thread alongside another enrolled workspace peer and delegates to its built-in `general-purpose` helper, and each invokes `tool_search`
- **THEN** the main Agent discovers `task` (`general-purpose`) and `mention_agent`, the `general-purpose` child discovers only inherited non-main tools without `task`, `export_file`, or `mention_agent`, neither scope discovers workspace specialists under `task`, and no scope receives another thread peer's private tools, secrets or mounts.

#### Scenario: Discover mention_agent only in multi-Agent threads with system tools enabled

- **WHEN** a main Agent with `collaboration` runs first in a single-Agent thread and then in a multi-Agent thread alongside an invited peer (and delegates to its `general-purpose` child), versus an Agent whose `collaboration` group or all `capability_groups` (`[]`) is disabled
- **THEN** `mention_agent` is absent in the single-Agent thread, inside the `general-purpose` subagent, and on any Agent lacking `collaboration`, and appears as an active AgentOS thread-coordination tool only for a `collaboration`-enabled main Agent in a multi-Agent thread.

#### Scenario: Discover generate_image only when an image connection is bound

- **WHEN** a standard Agent without `image_model_connection` and an image-enabled Agent bound to `Nano Banana Studio` (plus its `general-purpose` subagent) each invoke `tool_search`
- **THEN** `generate_image` is absent on the unbound Agent and on unrelated thread peers, and appears as an immediately callable AgentOS image-generation operation on both the image-enabled main Agent and its `general-purpose` subagent without exposing credentials.

### Requirement: Inspect working context and the local clock

Automatic `context_info` (when any capability group is active) and `conversation`-grouped `current_time` SHALL return a bounded scope view and a UTC or IANA timestamp respectively. `context_info` reports the active Agent, visible virtual roots (`/shared/` and caller-owned `{generated_root}/` scopes), effective chat model, bound image model with remaining image calls, helper availability, active peer `@handle`s, and remaining limits without secrets.

#### Scenario: Check context before delegating

- **WHEN** the Agent checks its context after one model turn and before `general-purpose` delegation
- **THEN** it sees the current model, built-in helper availability, remaining calls, time and token estimates labeled as estimates. The `general-purpose` child sees its child scope without `task` or `mention_agent`. Inspection changes no model or grant.

#### Scenario: Check time without a network connection

- **WHEN** an Agent with `conversation` enabled and `web` disabled requests UTC, `Asia/Shanghai` and `Invalid/Zone` via `current_time`
- **THEN** the first two results contain the zone and offset at the current instant, the third reports an invalid zone, and no HTTP lookup occurs.

#### Scenario: Inspect thread Agent roster, /shared/ root, and remaining hop allowance

- **WHEN** `@architect` executes at `hop_index = 1` (`max_hops = 3`) in a thread shared with active `@security-reviewer` and removed `@perf-reviewer` and invokes `context_info`
- **THEN** the result lists `/shared/` among visible virtual roots, discloses active peer `@security-reviewer` (excluding removed `@perf-reviewer` from active handoff targets and omitting peer private tools or secrets), and reports `hop_index = 1`, `max_hops = 3`, and `remaining_hops = 2`.

#### Scenario: Inspect bound image model, generated root, and remaining image call budget

- **WHEN** an image-enabled Agent configured with `max_image_calls=6` completes one `generate_image` call first in a single-Agent thread (including a legacy collision-prefixed task) and then as `@visual-designer` in a multi-Agent thread (delegating to `general-purpose`) and invokes `context_info`
- **THEN** `context_info` reports the bound image model name, `visual_check_available` reflecting the primary chat connection's `"image"` setting, the resolved `{generated_root}/main/` active write root in single-Agent runs or `{generated_root}/main-<agent_id>/` in multi-Agent runs (shared by parent and `general-purpose`), and `remaining_image_calls = 5` without exposing base URLs or API keys.
