# agent-configuration Specification

## Purpose

The same general-purpose Agent capabilities let users create assistants for different purposes. The instructions, tools and model selected by the user determine how each version works. Execution records show which tools and sources produced a result.

## Requirements

### Requirement: Create an executable Agent definition in the web interface

The platform MUST provide a general-purpose Agent with no business tools selected, let all authenticated workspace members inspect Agent definitions and start conversations, and restrict creating or updating Agent definitions (`POST /api/agents`, `PUT /api/agents/{agent}`) to workspace administrators (`admin`), who can save instructions, select tools from the available catalog, and select a named workspace model connection or inherit the workspace default.

#### Scenario: Create a GitHub assistant in the web interface

- **WHEN** a workspace administrator creates an Agent named “Repository Reader”, enters “Explain how to start the project using its README” as the instructions, and selects an available GitHub MCP read tool
- **THEN** the definition appears in the Agent list for all workspace members. Its detail page shows the version and effective configuration and lets any member start a conversation without writing or uploading code, while hiding Create and Edit controls from non-administrator members and rejecting non-administrator `POST /api/agents` or `PUT /api/agents/{id}` requests with HTTP 403 (`access_denied`).

#### Scenario: Edit the configuration while a task awaits input

- **WHEN** a workspace administrator saves a new Agent version while an existing thread is waiting for a reply
- **THEN** the next member reply uses the Agent’s current effective model connection and the thread’s original execution version for its instructions, skills, delegates and tools. A new task can use the updated version.

### Requirement: Edit an Agent's display name independently

The platform MUST let a workspace administrator (`admin`) change workspace Agents' display names while rejecting `PATCH /api/agents/{id}` from ordinary members with HTTP 403 (`access_denied`). The Agent ID remains stable throughout the Agent's lifetime. Changing only the name or saving the same name again preserves the execution version number, model, instructions and tool grants.

#### Scenario: Rename an Agent in an existing workspace

- **WHEN** at workspace upgrade time the latest configuration of Weather Assistant is v3, a task still uses v1, and the administrator subsequently renames the Agent to Travel Assistant
- **THEN** the Agent ID is the same before and after the upgrade, and the name shown before editing is the name from v3. After the rename, the list and detail views show Travel Assistant, the configuration stays at v3, and the existing task remains bound to v1.
- **AND** saving the name Travel Assistant again keeps the version at v3.

#### Scenario: Change the name and execution configuration together

- **WHEN** the administrator changes the name and edits the tools, model or instructions in the existing edit form
- **THEN** after a successful save, the current name and new configuration are visible together, with a single new execution version. If validation fails, both retain their previous values.

#### Scenario: Duplicate names and names that fail existing validation

- **WHEN** the administrator gives two Agents the same valid name and then tries to rename one to an empty name
- **THEN** each Agent with the same name keeps its own ID and configuration. Saving an empty name fails and leaves the target Agent's effective name and version unchanged.

### Requirement: Select published plugin tools as they become available

The platform MUST show published plugin tools when creating and editing Agents, and the save API MUST validate selections against the same catalog. When the catalog changes, open pages MUST automatically update their tool options and preserve edits in progress. New tools are unchecked by default.

#### Scenario: A partially ready tool cannot be authorized

- **WHEN** one of two Workers still eligible to claim tasks has yet to load the target version, and a user opens the Agent configuration page or directly submits an Agent definition containing that plugin tool ID
- **THEN** the page omits the option, the save API rejects the definition, and no Agent version grants the tool. Other published tools remain selectable.

#### Scenario: An open configuration page receives a catalog update

- **WHEN** one window is on the creation page and another is on the edit page, the user has entered a name, instructions and model and selected existing tools, and the catalog publishes a new tool
- **THEN** both windows show the new tool option without a refresh, navigation or form submission. The new option is unchecked. Existing field values, selections and input focus are preserved. The publication notification alone does not save the form or create a version.

### Requirement: Run plugin tools under the bound Agent version

The Worker MUST offer the model only the business tools authorized for the bound Agent version, check authorization before execution, and record actual plugin calls under the current task, thread and run.

#### Scenario: The new version executes the time-zone tool

- **WHEN** an Agent author selects the time-zone conversion tool and saves the definition, and a user asks in a thread on the new version to convert 2026-01-12 09:00 from Asia/Shanghai to America/New_York
- **THEN** a Worker that has the tool calls the installed tool with the time, source time zone and target time zone. The user sees the result, 2026-01-11 20:00, in the original thread along with the tool name, arguments and receipt. The tool-call count increases by one.

#### Scenario: Resume an existing thread

- **WHEN** an existing thread is waiting for a user reply on a version that enables only weather, the author publishes a new version with the time-zone tool selected, and the user returns to continue the existing thread
- **THEN** the existing thread keeps its original tool list. Even if the model requests the time-zone tool, the Worker does not execute it. The new grant applies only to tasks using the new version.

### Requirement: Configure built-in engine tools separately from the business tool catalog

The platform MUST provide built-in capabilities according to the deployed engine's default configuration. The workspace tool catalog and Agent editor list only business tools that can be granted. The runtime provides the clarification capability. Agent definitions store only business tool selections. Versions do not need to include framework tool names.

#### Scenario: Inspect the configuration and the tools actually offered to the model

- **WHEN** the author selects only a published business tool, saves the definition, and inspects the tools this version actually offers to the model
- **THEN** the configuration page lists only business options from the platform, configured MCP servers and published wheels. The model receives the selected business tool (or lazy `/mcp-tools/<scope>/` discovery entries when eight or more MCP tools are selected), the platform's clarification tool and enabled default engine capabilities, including thread virtual file operations, task planning (`write_todos`), and subagent delegation (`task`). Both the model toolset and execution entry points exclude unauthorized business tools.
- **AND** execution can access only the current thread's virtual files and its own isolated read-only mounts under `/skills/<scope>/` and `/mcp-tools/<scope>/`. Files belonging to other Agents' scopes, other tasks, and directories on the host are outside its scope.

#### Scenario: Run a short task with the pilot engine configuration

- **WHEN** the user assigns a task that uses a configured tool and opens the task and Agent configuration pages
- **THEN** the task can plan steps (`write_todos`), use thread virtual files, execute authorized tools, or ask for clarification through `ask_user`. Shell execution and cross-task long-term memory remain disabled, and the interface adds no planning switch or panel.

#### Scenario: Grant built-in web search to a new version

- **WHEN** an administrator opens the Agent editor in English or Simplified Chinese without installing plugins or connecting an MCP server
- **THEN** Web search appears once with a localized label and description and is unselected by default.
- **WHEN** the administrator enables it and starts a new conversation
- **THEN** the selected version may use the read-only tool. A previous ungranted thread cannot use it. A wheel cannot replace that built-in tool under the same ID.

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

### Requirement: Select individual MCP tools on an Agent version

Agent authors SHALL be able to select individual tools grouped by MCP server when creating or editing an Agent. New selections SHALL follow the existing execution version lifecycle. The Worker SHALL check each tool against the executing Agent version before contacting the server.

#### Scenario: Create and edit a remote tool selection

- **WHEN** an author creates a PR Reader with only a PR read tool, starts a thread, and edits the Agent to enable a diff tool
- **THEN** the old thread retains only the read tool and a new thread also offers the diff tool. Neither thread may call an unchecked comment tool.
- **AND** registering another tool leaves it unchecked. Tools with the same remote name on different servers remain separately selectable, and the save API rejects an unknown or foreign tool ID.

#### Scenario: Inspect an authorized remote call

- **WHEN** an enabled MCP tool runs for a user directly or through a delegated workspace Agent
- **THEN** the tool evidence identifies the server, tool, executing task, run and outcome. The task's business tool count reflects actual invocations. A grant to the child does not enable the tool on its parent.

### Requirement: Compose execution guidance by owner

The runtime SHALL apply a short provider-neutral platform contract, the executing Agent version's instructions, selected skill metadata and enabled tool definitions. A skill's procedure SHALL be loaded on demand from `/skills/<scope>/`. Domain-specific guidance SHALL apply only to its capability and its evidence.

#### Scenario: Use a new capability without changing the platform prompt

- **WHEN** an Agent has a newly registered inventory tool, a selected inventory skill and a configured response convention
- **THEN** it can use the tool's own schema and description and read the selected skill procedure on demand to fulfill an explicit request while following the Agent's response convention
- **AND** adding that capability requires no inventory-specific platform text.

#### Scenario: Use built-in guidance in a mixed-capability thread

- **WHEN** a thread invokes multiple distinct business tools across turns, such as a time-zone wheel tool followed by an enabled MCP diff tool
- **THEN** each turn uses the actual recorded receipts of its authorized tools without injecting rules from unrelated domains.

### Requirement: Execute and report the requested operation within its authority

The Agent SHALL distinguish a read or review from an explicitly authorized write to an identified target. It SHALL use the available tool for an actionable request within existing authorization and report the actual outcome. An Agent, skill or tool description SHALL NOT grant permission to execute an operation.

#### Scenario: Review first and merge only on explicit request

- **WHEN** a member requests a review in the thread with a merge-capable Agent
- **THEN** the Agent reports the review in the thread and performs no write to the PR
- **WHEN** the authorized member subsequently requests a merge of that identified PR with a working Execution connection
- **THEN** the Agent attempts the merge and reports success only after a positive provider result for that PR.

#### Scenario: Distinguish denied execution from an unavailable tool

- **WHEN** a selected merge tool is invoked and the provider denies the write
- **THEN** the reply describes the attempted merge and its rejection, and the PR remains open
- **WHEN** the bound Agent version lacks the merge tool
- **THEN** the reply reports the unavailable operation and no merge is sent to the provider, even if a selected skill requests it.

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

### Requirement: Save any subset of the available tool catalog

The platform MUST accept any selection of available tools when creating or editing an Agent, without imposing a fixed tool count limit.

#### Scenario: Create with more than sixteen tools

- **WHEN** a user creates an Agent with all 46 available tools selected
- **THEN** reopening the definition shows all 46 selected tools.

#### Scenario: Edit a large selection

- **WHEN** a user edits that Agent and saves 17 of the 46 tools
- **THEN** the new version contains exactly the 17 selected tools.

### Requirement: Configure Agent API compatibility and default reasoning settings

An Agent definition SHALL allow configuring `api_compatibility` (`openai` or `claude`, defaulting to `openai`), `reasoning_enabled` (boolean, defaulting to `false`), and `reasoning_effort` (`low`, `medium`, `high`, or `max`, defaulting to `medium`). Updating any of these fields SHALL create a new immutable Agent version while preserving omitted fields on partial updates.

#### Scenario: Save and retrieve Agent reasoning and API compatibility settings

- **WHEN** a member creates or updates an Agent with `api_compatibility="openai"`, `reasoning_enabled=true`, and `reasoning_effort="low"`
- **THEN** the API persists a new Agent version and returns those exact fields on `GET /api/agents`

#### Scenario: Preserve existing reasoning settings when omitted from an Agent update

- **WHEN** an Agent has `reasoning_enabled=true` and `reasoning_effort="high"` and a subsequent `PUT /api/agents/{id}` omits those fields
- **THEN** the saved Agent retains `reasoning_enabled=true`, `reasoning_effort="high"`, and its prior `api_compatibility`

### Requirement: Configure optional run resource limits and fallback connection on an Agent

An Agent definition MAY configure positive integer `harness_limits` fields `max_input_tokens` (default `2000000`), `max_model_calls` (default `80`), and `max_run_seconds` (default `1800`), plus an optional workspace `fallback_model_connection`. Updating any of these fields SHALL publish a new immutable Agent version while preserving omitted fields on partial updates.

#### Scenario: Save and preserve optional Agent run limits and fallback connection

- **WHEN** an author creates or updates an Agent with `harness_limits={"max_input_tokens": 500000, "max_model_calls": 40, "max_run_seconds": 600}` and `fallback_model_connection` pointing to a workspace backup connection, and later updates only the Agent's instructions
- **THEN** the API persists a new Agent version on each configuration change and returns those preserved `harness_limits` and `fallback_model_connection` values on `GET /api/agents`.

### Requirement: Configure optional per-Agent Watchdog supervision mode

An Agent definition MAY configure `watchdog_mode` (`inherit`, `observe`, `nudge`, or `enforce`, defaulting to `inherit`), publishing a new immutable version on change and preserving omitted values on partial updates. At runtime, `inherit` SHALL use `AGENTOS_WATCHDOG_MODE` and explicit modes SHALL be capped by the Worker's active mode (`observe < nudge < enforce`) so specialized Agents can downgrade supervision while Worker rollback to `observe` overrides all versions.

#### Scenario: Save and preserve optional Agent Watchdog mode across partial updates

- **WHEN** a workspace administrator creates or updates an Agent with `watchdog_mode="observe"` (or `"nudge"`), subsequently updates only the Agent's instructions omitting `watchdog_mode`, and runs tasks delegating to built-in `general-purpose` and configured workspace specialists
- **THEN** each configuration change persists a new immutable Agent version, `GET /api/agents` returns the preserved `watchdog_mode`, existing threads keep their pinned version's `watchdog_mode` (inherited by built-in `general-purpose` children while configured specialists resolve `min(worker_mode, specialist_version_mode)` from their own pinned versions), and non-administrator updates are rejected with HTTP 403 (`access_denied`).
