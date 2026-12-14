# agent-configuration Specification

## ADDED Requirements

### Requirement: Configure optional run resource limits and fallback connection on an Agent

An Agent definition MAY configure positive integer `harness_limits` fields `max_input_tokens` (default `2000000`), `max_model_calls` (default `80`), and `max_run_seconds` (default `1800`), plus an optional workspace `fallback_model_connection`. Updating any of these fields SHALL publish a new immutable Agent version while preserving omitted fields on partial updates.

#### Scenario: Save and preserve optional Agent run limits and fallback connection

- **WHEN** an author creates or updates an Agent with `harness_limits={"max_input_tokens": 500000, "max_model_calls": 40, "max_run_seconds": 600}` and `fallback_model_connection` pointing to a workspace backup connection, and later updates only the Agent's instructions
- **THEN** the API persists a new Agent version on each configuration change and returns those preserved `harness_limits` and `fallback_model_connection` values on `GET /api/agents`.

## MODIFIED Requirements

### Requirement: Configure built-in engine tools separately from the business tool catalog

The platform MUST provide built-in capabilities according to the deployed engine's default configuration. The workspace tool catalog and Agent editor list only business tools that can be granted. The runtime provides the clarification capability. Agent definitions store only business tool selections. Versions do not need to include framework tool names.

#### Scenario: Inspect the configuration and the tools actually offered to the model

- **WHEN** the author selects only a published business tool, saves the definition, and inspects the tools this version actually offers to the model
- **THEN** the configuration page lists only business options from configured MCP servers and published wheels. The model receives the selected business tool (or lazy `/mcp-tools/<scope>/` discovery entries when eight or more MCP tools are selected), the platform's clarification tool and enabled default engine capabilities, including thread virtual file operations, task planning (`write_todos`), and subagent delegation (`task`). Both the model toolset and execution entry points exclude unauthorized business tools.
- **AND** execution can access only the current thread's virtual files and its own isolated read-only mounts under `/skills/<scope>/` and `/mcp-tools/<scope>/`. Files belonging to other Agents' scopes, other tasks, and directories on the host are outside its scope.

#### Scenario: Run a short task with the pilot engine configuration

- **WHEN** the user assigns a task that uses a configured tool and opens the task and Agent configuration pages
- **THEN** the task can plan steps (`write_todos`), use thread virtual files, execute authorized tools, or ask for clarification through `ask_user`. Shell execution and cross-task long-term memory remain disabled, and the interface adds no planning switch or panel.

### Requirement: Select configured workspace Agents for delegated work

The accepting Agent SHALL be able to select one or more eligible workspace Agents by their capabilities and brief each one on its assignment through the subagent `task` capability. Eligibility SHALL be restricted to the IDs selected on the bound parent version in the same workspace. A request the accepting Agent can handle directly SHALL complete without invoking any subagent.

#### Scenario: Configure reusable child Agents on a version

- **WHEN** an author creates or edits a parent Agent in the English or Simplified Chinese workspace
- **THEN** the editor offers a multi-select of other eligible workspace Agents, initially empty for a new Agent. Several parents may independently select the same child. Historical versions without a selection expose no configured workspace specialist subagents.
- **AND** changing the set publishes a new parent version. Existing threads keep their bound selection, and renaming a referenced child preserves its ID and selection.

#### Scenario: Enforce the configured set during execution

- **WHEN** a model attempts to invoke an unknown subagent name or a definition is submitted with a self or foreign workspace Agent reference
- **THEN** the save API rejects invalid definitions and runtime subagent dispatch refuses unknown targets without executing unauthorized tools.

#### Scenario: Delegate by capability after one mention

- **WHEN** a member addresses only a parent Project Agent that has two workspace specialist Agents selected on its bound version and sends a compound request spanning both domains
- **THEN** the Project Agent can invoke both configured specialists in isolated subagent contexts without another Router decision or any specialist mention from the member, and synthesize one reply in the original thread.

#### Scenario: Respond directly to a simple request

- **WHEN** the accepting Agent answers a simple greeting directly
- **THEN** the original thread receives its answer with zero subagent invocations.

### Requirement: Compose execution guidance by owner

The runtime SHALL apply a short provider-neutral platform contract, the executing Agent version's instructions, selected skill metadata and enabled tool definitions. A skill's procedure SHALL be loaded on demand from `/skills/<scope>/`. Domain-specific guidance SHALL apply only to its capability and its evidence.

#### Scenario: Use a new capability without changing the platform prompt

- **WHEN** an Agent has a newly registered inventory tool, a selected inventory skill and a configured response convention
- **THEN** it can use the tool's own schema and description and read the selected skill procedure on demand to fulfill an explicit request while following the Agent's response convention
- **AND** adding that capability requires no inventory-specific platform text.

#### Scenario: Use built-in guidance in a mixed-capability thread

- **WHEN** a thread invokes multiple distinct business tools across turns, such as a time-zone wheel tool followed by an enabled MCP diff tool
- **THEN** each turn uses the actual recorded receipts of its authorized tools without injecting rules from unrelated domains.

### Requirement: Authorize supported business tools and retain execution evidence

Execution MUST verify each business tool call against the pinned Agent or specialist subagent version bound to the task. General-purpose subagents inherit the caller's tool and skill scope, while configured workspace specialist subagents use only their own pinned execution version, skills and tools within the task without granting tools to the parent. Execution SHALL expose only supported business tools and retain historical receipts on their original runs.

#### Scenario: Retired demo tools are unavailable

- **WHEN** an author inspects the catalog or submits a configuration using either retired demo identifier
- **THEN** both identifiers are absent from the catalog and the API rejects a new grant for either one.

#### Scenario: Upgrade a workspace with old grants

- **WHEN** a workspace contains Agent versions that previously granted the pilot tools alongside a configured integration
- **THEN** upgrade removes the retired grants, retains the configured integration and historical receipts, and leaves accounts and conversations intact.

#### Scenario: Old and new versions use the same time-zone wheel

- **WHEN** the version bound to an existing thread has no business tools, a new version adds the published time-zone tool, and both versions receive the same time-zone conversion request
- **THEN** the new version uses the existing wheel to convert 2026-01-12 09:00 in Asia/Shanghai to 2026-01-11 20:00 in America/New_York and returns an actual receipt. Neither the old version nor its built-in general-purpose subagent may execute the tool. The plugin's execution count increases by one.

#### Scenario: Child executes with its own version and authorized resource

- **WHEN** a parent Agent with no business tools delegates work to a configured specialist subagent that has an authorized MCP read tool, the specialist pauses in `waiting` via `ask_user` (and across a Worker restart), and an author edits that specialist's instructions, skills, and tool grants before the user replies
- **THEN** the resumed specialist subagent continues with the execution version, instructions, isolated `/skills/sub-<agent_id>/` mount, and authorized tools pinned on `task_delegate_versions` when the task bound its parent version, while neither the parent nor the resumed subagent gains newly added tools from the later specialist version.

### Requirement: Configure Agent API compatibility and default reasoning settings

An Agent definition SHALL allow configuring `api_compatibility` (`openai` or `claude`, defaulting to `openai`), `reasoning_enabled` (boolean, defaulting to `false`), and `reasoning_effort` (`low`, `medium`, `high`, or `max`, defaulting to `medium`). Updating any of these fields SHALL create a new immutable Agent version while preserving omitted fields on partial updates.

#### Scenario: Save and retrieve Agent reasoning and API compatibility settings

- **WHEN** a member creates or updates an Agent with `api_compatibility="openai"`, `reasoning_enabled=true`, and `reasoning_effort="low"`
- **THEN** the API persists a new Agent version and returns those exact fields on `GET /api/agents`

#### Scenario: Preserve existing reasoning settings when omitted from an Agent update

- **WHEN** an Agent has `reasoning_enabled=true` and `reasoning_effort="high"` and a subsequent `PUT /api/agents/{id}` omits those fields
- **THEN** the saved Agent retains `reasoning_enabled=true`, `reasoning_effort="high"`, and its prior `api_compatibility`
