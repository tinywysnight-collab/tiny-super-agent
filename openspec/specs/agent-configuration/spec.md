# agent-configuration Specification

## Purpose

The same general-purpose Agent capabilities let users create assistants for different purposes. The instructions, tools and model selected by the user determine how each version works. Execution records show which tools and sources produced a result.

## Requirements

### Requirement: Create an executable Agent definition in the web interface

New general-purpose Agents MUST default to all five system capability groups (`files_read`, `files_write`, `web`, `collaboration`, `conversation`) checked—enabling all 22 built-in system operations—and no external grants. Workspace members can inspect definitions and start conversations, while only administrators (`admin`) may create or update definitions (`POST /api/agents`, `PUT /api/agents/{agent}`).

#### Scenario: Create a GitHub assistant in the web interface

- **WHEN** a workspace administrator creates an Agent named "Repository Reader", enters "Explain how to start the project using its README" as the instructions, and selects an available GitHub MCP read tool
- **THEN** the definition appears in the Agent list for all workspace members. Its detail page shows the version and member-facing configuration and lets any member start a conversation without writing or uploading code, while hiding Create and Edit controls from non-administrator members and rejecting non-administrator `POST /api/agents` or `PUT /api/agents/{id}` requests with HTTP 403 (`access_denied`).

#### Scenario: Edit the configuration while a task awaits input

- **WHEN** a workspace administrator saves a new Agent version while an existing thread is waiting for a reply
- **THEN** the next member reply uses the Agent's current effective model connection and the thread's original execution version for its instructions, skills, and tools. A new task can use the updated version.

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

The platform MUST list the five system capability groups (`files_read`, `files_write`, `web`, `collaboration`, `conversation`) separately from MCP and wheel tools. On a new Agent, including General Agent, all five capability groups start checked and external MCP, resource, and wheel options start unchecked. Administrators SHALL be able to clear individual or all system capability groups, and Workers MUST honor the pinned version.

#### Scenario: Inspect the configuration and the tools actually offered to the model

- **WHEN** the author keeps the five system capability groups checked and selects only one published external tool, saves the definition, and inspects the tools this version actually offers to the model
- **THEN** the configuration shows separate system capability groups and external provider groups. The main model receives the selected external operation and eligible granted system tools, including clarification, file operations, planning, and `general-purpose` subagent delegation. Unselected tools cannot be invoked.
- **AND** without a sandbox grant, execution can access only the current thread's virtual files (including `/shared/`) and its own isolated read-only mounts under `/skills/main/` and `/mcp-tools/main/`. Files belonging to other tasks and directories on the host are outside its scope.

#### Scenario: Run a short task with the pilot engine configuration

- **WHEN** the user assigns a task that uses a configured tool and opens the task and Agent configuration pages
- **THEN** the task can plan steps (`write_todos`), use thread virtual files, execute authorized tools, or ask for clarification through `ask_user`. Shell execution stays disabled without the separate sandbox authorization and assignment. Cross-task long-term memory remains disabled, and automatic core runtime operations (`write_todos`, `tool_search`, `context_info`, `compact_conversation`) are active whenever at least one system capability group is enabled without separate editor checkboxes.

#### Scenario: Grant built-in web search to a new version

- **WHEN** an administrator opens the Agent editor in English or Simplified Chinese without installing plugins or connecting an MCP server
- **THEN** the `web` capability group (`web_search` and `web_fetch`) appears with a localized label and description and starts checked on creation. Clearing `web` and saving excludes `web_search` and `web_fetch` from that version.
- **WHEN** the administrator enables `web` and starts a new conversation
- **THEN** the selected version may use the read-only web tools. A previous ungranted thread cannot use them. A wheel cannot replace built-in tools under the same ID.

### Requirement: Select individual MCP tools on an Agent version

Agent authors SHALL be able to select individual tools grouped by MCP server when creating or editing an Agent. New selections SHALL follow the existing execution version lifecycle. The Worker SHALL check each tool against the executing Agent version before contacting the server.

#### Scenario: Create and edit a remote tool selection

- **WHEN** an author creates a PR Reader with only a PR read tool, starts a thread, and edits the Agent to enable a diff tool
- **THEN** the old thread retains only the read tool and a new thread also offers the diff tool. Neither thread may call an unchecked comment tool.
- **AND** registering another tool leaves it unchecked. Tools with the same remote name on different servers remain separately selectable, and the save API rejects an unknown or foreign tool ID.

#### Scenario: Inspect an authorized remote call

- **WHEN** an enabled MCP tool runs for a user directly or through the built-in `general-purpose` helper
- **THEN** the tool evidence identifies the server, tool, executing task, run and outcome. The task's business tool count reflects actual invocations.

### Requirement: Compose execution guidance by owner

The runtime SHALL apply a short provider-neutral platform contract, the executing Agent version's instructions, selected skill metadata and enabled tool definitions. A skill's procedure SHALL be loaded on demand from `/skills/main/`. Domain-specific guidance SHALL apply only to its capability and its evidence.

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

Execution MUST verify each business tool call against the pinned Agent version bound to the task. Built-in `general-purpose` subagents inherit the caller's tool and skill scope within the task. Execution SHALL expose only supported business tools and retain historical receipts (including historical pre-upgrade specialist receipts) on their original runs.

#### Scenario: Retired demo tools are unavailable

- **WHEN** an author inspects the catalog or submits a configuration using either retired demo identifier
- **THEN** both identifiers are absent from the catalog and the API rejects a new grant for either one.

#### Scenario: Upgrade a workspace with old grants

- **WHEN** a workspace contains Agent versions that previously granted the pilot tools alongside a configured integration
- **THEN** upgrade removes the retired grants, retains the configured integration and historical receipts, and leaves accounts and conversations intact.

#### Scenario: Old and new versions use the same time-zone wheel

- **WHEN** the version bound to an existing thread has no business tools, a new version adds the published time-zone tool, and both versions receive the same time-zone conversion request
- **THEN** the new version uses the existing wheel to convert 2026-01-12 09:00 in Asia/Shanghai to 2026-01-11 20:00 in America/New_York and returns an actual receipt. Neither the old version nor its built-in `general-purpose` subagent may execute the tool. The plugin's execution count increases by one.

#### Scenario: Child executes with its own version and authorized resource

- **WHEN** a parent Agent with an authorized MCP read tool delegates work to `general-purpose`, the child pauses in `waiting` via `ask_user` across a Worker restart, and an author edits the Agent's instructions, skills, and tool grants before the user replies
- **THEN** the resumed `general-purpose` subagent continues with the execution version, instructions, `/skills/main/` mount, and authorized tools pinned when the task bound its Agent version, without gaining newly added tools from the later Agent version.

### Requirement: Save any subset of the available tool catalog

The platform MUST accept any selection of available tools through the full grant API and any subset of displayed choices through the Agent screens when creating or editing an Agent, without imposing a fixed tool count limit.

#### Scenario: Create with more than sixteen tools

- **WHEN** an administrator creates an Agent with all 46 available external tools selected
- **THEN** reopening the definition shows all 46 selected external tools.

#### Scenario: Edit a large selection

- **WHEN** an administrator edits that Agent and saves 17 of the 46 external tools
- **THEN** the new version contains exactly the 17 selected external tools and the unchanged system grants.

### Requirement: Configure optional run resource limits and fallback connection on an Agent

An Agent definition MAY allow workspace administrators (`admin`) to configure positive integer `harness_limits` fields `max_input_tokens` (default `2000000`), `max_model_calls` (default `80`), and `max_run_seconds` (default `1800`), plus an optional workspace `fallback_model_connection`. Updating any of these fields SHALL publish a new immutable Agent version while preserving omitted fields on partial updates.

#### Scenario: Save and preserve optional Agent run limits and fallback connection

- **WHEN** a workspace administrator creates or updates an Agent with `harness_limits={"max_input_tokens": 500000, "max_model_calls": 40, "max_run_seconds": 600}` and `fallback_model_connection` pointing to a workspace backup connection, and later updates only the Agent's instructions
- **THEN** the API persists a new Agent version on each administrator configuration change and returns those preserved `harness_limits` and `fallback_model_connection` values on `GET /api/agents`.

### Requirement: Identify the source and scope of general tools

The platform SHALL document each general tool's capability group, implementation source, AgentOS additions, availability and accessible data. The Agent editor SHALL distinguish the five selectable system capability groups from optional model-backed capabilities, installed wheels and MCP tools, with an inline explanation of each capability group and external operation.

#### Scenario: Identify the tools available to a new Agent

- **WHEN** a member compares the documented tool inventory with a new General Agent and no external grants
- **THEN** its main model has 22 system operations in total, including four automatic core operations alongside the selections from five groups (with `read_todos` retired and `execute` and `generate_image` separately gated outside the 22 default system tools), and no MCP resource operations. Role restrictions still apply during `general-purpose` delegation.

| Model tool | Capability group | Implementation source | AgentOS scope and activation |
| --- | --- | --- | --- |
| `ls` | `files_read` | Deep Agents | System, list visible virtual and assigned project entries |
| `read_file` | `files_read` | Deep Agents | System, scoped thread and project reads and authorized read-only mounts, with AgentOS local PDF text extraction and native media delivery subject to connection settings |
| `glob` | `files_read` | Deep Agents | System, find visible virtual and assigned project paths |
| `grep` | `files_read` | Deep Agents | System, bounded virtual and assigned project text search with empty-result evidence |
| `write_file` | `files_write` | Deep Agents | System, permitted virtual and assigned project files |
| `edit_file` | `files_write` | Deep Agents | System, edit permitted virtual and assigned project text |
| `delete` | `files_write` | Deep Agents | System, delete permitted virtual and assigned project files |
| `apply_patch` | `files_write` | AgentOS | System, atomic virtual edits or project-only edits, never mixed across those stores |
| `export_file` | `files_write` | AgentOS | System, main Agent only, publish a validated virtual or project snapshot to the current thread |
| `generate_image` | Separate image connection binding | AgentOS with Gemini API | Conditional on bound `image_model_connection` (plus `files_read` and `files_write`), outside the 22 default system tools (`SYSTEM_TOOL_NAMES`). Synthesize or edit PNG/JPEG files into `{generated_root}/{main_gen_scope}/` |
| `execute` | Separate sandbox grant | AgentOS with OpenSandbox | Conditional on active authority and assignment, outside the 22 operations. Run commands or stage named inputs inside the authorized project |
| `web_search` | `web` | AgentOS with MCP client | System, public Exa search excerpts and Open-Meteo weather |
| `web_fetch` | `web` | AgentOS | System, public page text and provenance |
| `task` | `collaboration` | Deep Agents | System, main Agent only, delegate to built-in `general-purpose` helper (`collaboration` also authorizes `mention_agent` in multi-Agent threads) |
| `mention_agent` | `collaboration` | AgentOS | Main Agent with eligible thread peers, conditional on the roster |
| `ask_user` | `conversation` | AgentOS using LangGraph | System, persist questions and resume in the same thread |
| `current_time` | `conversation` | AgentOS | System, local clock and IANA time zones without network access |
| `search_history` | `conversation` | AgentOS | System, main Agent only, published messages in this thread |
| `send_update` | `conversation` | AgentOS | System, main Agent only, in-thread progress notes |
| `rename_thread` | `conversation` | AgentOS | System, main Agent only, owner-requested ordinary thread title |
| `sleep` | `conversation` | AgentOS | System, bounded interruptible delay |
| `write_todos` | Core (automatic) | LangChain | Automatic core runtime tool when any capability group is enabled |
| `tool_search` | Core (automatic) | AgentOS | Automatic core runtime tool, search authorized tools, skills and peers |
| `context_info` | Core (automatic) | AgentOS | Automatic core runtime tool, virtual scope, model, peers and remaining budget |
| `compact_conversation` | Core (automatic) | Deep Agents | Automatic core runtime tool, metered manual compaction |
| `list_mcp_resources` | MCP resource grant | AgentOS with MCP client | MCP, discover accessible resources |
| `list_mcp_resource_templates` | MCP resource grant | AgentOS with MCP client | MCP, discover URI templates |
| `read_mcp_resource` | MCP resource grant | AgentOS with MCP client | MCP, read an authorized resource |

- **AND** the inventory attributes additional tools to their supplying wheel or MCP server, including the repository's separate GitHub review server and optional image generation tools. Skill selection alone grants no tool.

### Requirement: Grant general tools independently on immutable Agent versions

Only a workspace administrator SHALL change capability-group and tool selections. Each immutable version SHALL store the expanded `system_tools` list for selected `capability_groups` (`files_read`, `files_write`, `web`, `collaboration`, `conversation`): omission on create selects all five, omission on update preserves current grants, and `[]` disables all 22 system tools. Invalid combinations or retired fields SHALL return HTTP 422 without mutation.

#### Scenario: Publish grants without widening existing threads

- **WHEN** an administrator saves an Agent enabling only `web`, later adds `files_read` and `files_write`, then clears all capability groups
- **THEN** each changed selection creates one new version. New tasks use that selection and older threads retain their original grants. Members can inspect settings but their direct mutation requests return HTTP 403.

#### Scenario: Enforce delegated and forged calls

- **WHEN** a parent lacks `web` and delegates to its `general-purpose` child, or a model emits an unoffered tool name
- **THEN** the built-in child inherits the parent scope without `web`, no child lends a grant back, and a forged call starts no operation. Router and rubric grading never receive these grants.

#### Scenario: Preserve a similarly named extension

- **WHEN** a workspace already has a wheel or MCP operation named `web_fetch` or `apply_patch` and later grants a capability group containing a built-in with that model name
- **THEN** old selections continue to resolve to their original implementations. Granting both produces distinct model names and attributable receipts, and granting either one alone cannot invoke the other.

#### Scenario: Exercise existing tools alongside the new grants

- **WHEN** a member uses an Agent with all five capability groups, a resource server, and a skill to plan, write, find, edit and delete a note, ask a question and delegate to `general-purpose`
- **THEN** the model receives each selected operation once (plus the four automatic core operations). Skill files remain read-only, each used tool has attributable evidence and no optional grant enables host access.

#### Scenario: Preserve explicit deselection across saves and upgrades

- **WHEN** an administrator clears all five capability groups (`capability_groups: []`), saves, reopens the Agent, changes only its instructions and refreshes the catalog after MCP discovery
- **THEN** zero system tools remain selected and an ordinary text reply works without any model tool declarations. Neither newly discovered tools nor a redraw restores a selection. Existing upgraded versions map their recorded `system_tools` deterministically onto `capability_groups` on read while retaining their pinned version snapshot on existing threads.

#### Scenario: Enforce dependencies without restoring a disabled tool

- **WHEN** an administrator clears `collaboration`, `conversation`, `files_read` (when `files_write` is unchecked), or `files_write` in the editor, or submits `files_write` without `files_read` or a retired `visible_system_tools` / `read_todos` payload to the API
- **THEN** disabled capability groups omit their tools and reject forged calls, submitting `files_write` without `files_read` (`files_read_required`) or retired fields returns HTTP 422 without mutation, and required platform OAuth consent plus the isolated read-only rubric evaluator remain separate from Agent capability selection.

### Requirement: Explain every tool where members choose or inspect it

Agent creation, editing and read-only details SHALL show each displayed capability group's and external tool's name, source, enabled state and an adjacent plain-language description of its function, included operations, scope and relevant limits or effects. Essential descriptions MUST be visible without hovering, accessible by keyboard and announced with their control. The UI MUST safely render external descriptions and disclose missing information.

#### Scenario: Understand a tool before granting it

- **WHEN** a member compares the five system capability groups, a published plugin and MCP tools on desktop and phone
- **THEN** visible descriptions distinguish read-only virtual file access (`files_read`) from file mutations and exports (`files_write`), public search/page fetching (`web`), internal helper and peer coordination (`collaboration`), and thread interaction helpers (`conversation`). Source and scope remain legible for unchecked items. Third-party text is inert. A missing external description identifies the provider and explicitly says the provider supplied no explanation.

### Requirement: Retire specialist selection on Agent definitions

The Agent editor and definition API SHALL stop offering configurable specialist subagents. Creating or editing an Agent MUST NOT create, copy or implicitly reactivate workspace delegate relationships. The standalone workspace Agents remain available for authorized selection in threads. Only administrators may modify Agent definitions.

#### Scenario: Create and edit Agents without a specialist picker

- **WHEN** an administrator creates an Agent, edits a definition that previously listed specialists and reopens its details alongside an ordinary member
- **THEN** create, edit and detail views omit the specialist list. The saved requests omit `delegate_ids`. Unrelated grants, model settings and skills follow their normal save rules. Members can still inspect definitions and cannot edit them.

#### Scenario: Reject legacy writes without silently assigning collaborators

- **WHEN** an administrator sends a nonempty `delegate_ids` list to `POST /api/agents` or `PUT /api/agents/{agent}`
- **THEN** the API returns HTTP 422 with `specialist_configuration_removed` and changes no definition, version or membership. Omission and an empty list are accepted without creating delegates. A non-list value including null returns HTTP 422 without mutation. Responses from `GET /api/agents`, `POST /api/agents` and `PUT /api/agents/{agent}` omit the field. An unauthorized mutation still returns HTTP 403.

### Requirement: Keep the built-in general-purpose helper available under task

The `collaboration` capability group SHALL govern both the built-in `task` helper (`general-purpose`) and multi-Agent `mention_agent` eligibility. `task` SHALL offer only `general-purpose`, inheriting the caller's permitted tools, skills and shared Run budget, and MUST NOT acquire a peer's tools, join the roster, call `mention_agent` or become a separately scheduled thread Agent.

#### Scenario: Delegate internally without a configured specialist

- **WHEN** a main Agent with `collaboration` delegates a short analysis to `general-purpose` and then requests a workspace Agent through `task` by name
- **THEN** the built-in helper returns its result inside the same Run. The named workspace Agent request fails without starting work, even if that Agent belongs to the thread. The roster stays unchanged.

#### Scenario: Respond directly to a simple request

- **WHEN** a member addresses only a parent Agent that can answer a greeting without assistance
- **THEN** the original thread receives its answer with zero subagent invocations.

#### Scenario: Preserve explicit task deselection

- **WHEN** the saved version disables `collaboration` while retaining other capability groups in a multi-Agent thread
- **THEN** neither `task` nor `mention_agent` is offered to that Agent and forged calls to either tool are rejected.

### Requirement: Present five system capability groups on Agent screens

Agent creation, editing, and read-only detail screens SHALL present the five member-facing capability groups (`files_read`, `files_write`, `web`, `collaboration`, `conversation`) in canonical order while keeping the four automatic core runtime operations (`tool_search`, `context_info`, `write_todos`, `compact_conversation`) free of individual checkboxes.

#### Scenario: Distinguish the five capability groups from automatic core operations

- **WHEN** an administrator opens a new Agent or any member inspects a saved definition
- **THEN** the screens display the five capability groups with their checked/enabled states and covered operations, while `tool_search`, `context_info`, `write_todos`, and `compact_conversation` have no standalone toggles (`read_todos` is absent everywhere).
- **AND** when at least one capability group is enabled, the four automatic core operations remain callable, discoverable within their scope and attributable in execution records; clearing all five groups informs the administrator that core planning and discovery tools will also turn off.

### Requirement: Opt in to the general sandbox on an Agent version

Only a workspace administrator SHALL grant the general profile revision to an immutable Agent version. This separate control MUST default off for existing and new Agents and require both file capability groups. The five groups alone SHALL never imply `execute`. An effective grant permits shell access as sandbox root only within a valid assignment. The editor SHALL use one switch for the normal case and preserve the pinned policy when saving unrelated changes.

#### Scenario: Save a version without widening existing access
- **WHEN** the administrator enables the general profile and later edits unrelated settings
- **THEN** the selected revision is preserved on omission, the editor explains root access, network policy and shared visibility, and earlier threads keep their pinned grants. A new version with explicit removal has no grant.

#### Scenario: Reject invalid sandbox settings
- **WHEN** a member directly changes execution settings, or an administrator requests an unavailable revision or omits a required file capability while retaining the grant
- **THEN** the member receives 403 or the invalid configuration receives 422 without partial mutation. Disabling the grant and file capabilities together succeeds. No tool, Skill or plugin can impersonate the reserved command name.

#### Scenario: Enable the available General profile
- **WHEN** an administrator edits an ungranted Agent with file read and write enabled and only one eligible General revision
- **THEN** the switch starts off, identifies the actual network policy and shell authority and pins that revision only on explicit opt-in and save. Turning it off and saving removes the grant from the new version only.
- **AND** enabling a Skill alone never changes the switch. The editor identifies missing file permissions without silently adding them.

#### Scenario: Preserve a policy choice when profiles change
- **WHEN** no revision is usable, multiple eligible revisions have different access or a pinned revision becomes paused
- **THEN** the editor explains the unavailable state or requires an explicit policy choice when granting. It never selects a broader revision automatically. An unchanged pin survives an unrelated save and members cannot edit grants.

### Requirement: Configure Agent default reasoning settings

Administrators (`admin`) SHALL configure `reasoning_enabled` (default `false`) and `reasoning_effort` (`low`, `medium`, `high`, or `max`, default `medium`) on immutable Agent versions, preserving omitted fields on partial updates. Wire protocol selection lives on Model Connections (`protocol`). The Agent UI and API responses SHALL omit `api_compatibility`, while `POST /api/agents` and `PUT /api/agents/{id}` ignore legacy `api_compatibility` without spurious version bumps.

#### Scenario: Save and retrieve Agent default reasoning settings and ignore legacy api_compatibility

- **WHEN** a workspace administrator creates or updates an Agent with `reasoning_enabled=true` and `reasoning_effort="low"` (with or without a legacy `api_compatibility="claude"` field), renames or resaves an unchanged historical `'claude'` Agent version, and an ordinary non-administrator member inspects `GET /api/agents` or submits a direct `POST /api/agents` or `PUT /api/agents/{id}` mutation
- **THEN** changing reasoning fields creates a new Agent version, `GET /api/agents` and mutation responses omit `api_compatibility`, renaming or resaving an unchanged historical `'claude'` Agent preserves its existing execution `version` number without incrementing it, and the non-administrator mutation request is rejected with HTTP 403 (`access_denied`).

#### Scenario: Preserve existing reasoning settings when omitted from an Agent update

- **WHEN** an Agent has `reasoning_enabled=true` and `reasoning_effort="high"` and a subsequent administrator `PUT /api/agents/{id}` updates instructions while omitting `reasoning_enabled` and `reasoning_effort`
- **THEN** the new Agent version retains `reasoning_enabled=true` and `reasoning_effort="high"` and omits `api_compatibility` from its response.

### Requirement: Bind an optional Gemini image generation connection on an Agent version

Only administrators (`admin`) SHALL bind optional `image_model_connection` (same-workspace `kind="image"`, default `null`) and `max_image_calls` (`1..32`, default `8`) on Agent versions, requiring `files_read` and `files_write`. `SYSTEM_TOOL_NAMES` stays at 22 tools, `RESERVED_MODEL_NAMES` reserves wire name `generate_image` (aliasing wheel IDs via `agentos_wheel_<sha256>` while MCP tools keep `mcp_<uid>`), and unbound versions omit `generate_image` from dispatchable tools.

#### Scenario: Enable and preserve an image generation connection on an Agent version

- **WHEN** an administrator binds `Nano Banana Studio` as `image_model_connection` with `max_image_calls=6` on v1 (starting a v1 thread), updates only instructions on v2 without resending those fields (starting v2 threads), and clears `image_model_connection` on v3 (starting a v3 thread)
- **THEN** each configuration change creates a new immutable Agent version, v2 preserves `image_model_connection` and `max_image_calls=6`, existing v1 and v2 threads retain `generate_image` on their pinned versions while the v3 thread omits `generate_image` from `_allowed_eager` in both parent and `general-purpose` scopes (rejecting forged calls with zero execution), and ordinary members receive HTTP 403 (`access_denied`) on direct mutations.

#### Scenario: Reject invalid image connection bindings and reserved tool-name collisions

- **WHEN** an administrator submits `image_model_connection` pointing to a `kind="chat"`, unknown, or foreign-workspace connection, clears `files_read` or `files_write` while keeping `image_model_connection`, or submits `max_image_calls` outside `1..32`, and separately grants both a wheel plugin with entry-point ID `generate_image` and an MCP operation with remote name `generate_image` (`mcp_<uid>`) alongside or without `image_model_connection`
- **THEN** invalid Agent saves fail with HTTP 422 without creating a version, the wheel receives its `agentos_wheel_<sha256>` wire alias and the MCP operation keeps its `mcp_<uid>` wire ID without shadowing `generate_image`, granting them alongside `image_model_connection` exposes three distinct wire names and attributable receipts, and forged `generate_image` calls on unbound versions invoke neither built-in Gemini nor external tools.

### Requirement: Explain approved HTTPS availability before profile creation

The service SHALL report approved HTTPS configuration as a boolean without exposing the proxy endpoint. The administrator interface MUST disable unsupported approved HTTPS selection and explain the missing configuration in English and Simplified Chinese. Server authorization and existing policy pins MUST remain authoritative.

#### Scenario: Keep package access available without a proxy
- **WHEN** sandbox administration is enabled but the proxy setting is absent or blank
- **THEN** the administrator can still create a package-only profile, sees a disabled approved HTTPS option and an explanation, and cannot create the latter by direct submission. No failed attempt adds a revision.

#### Scenario: Enable a distinct approved profile
- **WHEN** an operator configures the proxy and an administrator enables approved HTTPS
- **THEN** the option is available and a new profile records the selected policy. Existing package-only revisions, Agents and threads retain their access. The option does not change Worker DNS.

### Requirement: Configure per-version tool approval policies

Each Agent version SHALL persist an `approval_policy` (`none`, `external_writes`, or `sandbox_and_writes`, defaulting to `none`) enforced by Workers across the main Agent and built-in `general-purpose` helper without affecting earlier threads. When non-read-only external tools are selected in the Agent editor while `approval_policy` is `none`, the UI SHALL display a localized inline risk advisory with a one-click switch to `external_writes`.

#### Scenario: Gate external writes or sandbox mutations by Agent version policy

- **WHEN** an administrator configures one Agent version with `approval_policy="external_writes"` and another version with `approval_policy="sandbox_and_writes"` while keeping existing Agents at the default `approval_policy="none"`
- **THEN** `GET /api/agents` exposes `approval_policy` on every Agent, `approval_policy="none"` executes authorized tools without extra prompts, `approval_policy="external_writes"` pauses non-read-only external and MCP operations before execution while allowing read-only operations to run directly, and `approval_policy="sandbox_and_writes"` additionally gates `execute`, `write_file`, `edit_file`, `delete`, `apply_patch`, and `generate_image`.

#### Scenario: Warn and offer external-write approval in the Agent editor

- **WHEN** an administrator opens `#new` or `#edit/{id}` in English or Simplified Chinese with `approval_policy="none"`, checks a non-read-only external MCP or plugin tool (while entering unsaved name and instructions edits), and then clicks the advisory's one-click switch to `external_writes` (or unchecks all non-read-only external tools)
- **THEN** selecting a non-read-only external tool under `approval_policy="none"` immediately reveals the localized inline risk advisory (`data-approval-write-warning`) without losing input focus or unsaved draft values, read-only MCP tools and MCP resources do not trigger the warning, and switching `approval_policy` to `external_writes` (via the one-click action or selector) or clearing non-read-only external tools hides the warning while preserving API compatibility for `approval_policy="none"`.

### Requirement: Roll out Agent versions gradually with sticky thread bucketing and rollback

Saving an Agent SHALL default to `100%` instant promotion (including promoting unchanged drafts), let administrators stage `0%` drafts without mutating live `display_name` or ramp `1..99%` canaries (`PUT /api/agents/{agent}/rollout`), roll back `stable_version` without version inflation, align attachment media checks across active canaries, and evaluate automatic error-spike pause using bound Agent execution runs only.

#### Scenario: Stage a 0% draft, ramp canary traffic sticky per thread, and roll back in one click

- **WHEN** an administrator edits an Agent from `v1` to `v2` (including a draft name change) as a `0%` candidate draft, creates new threads, saves `#edit/{id}` or `PUT /api/agents/{id}` with `100%` promotion without further field edits (or ramps `v2` to `50%` canary across new threads with attachments and sends follow-up turns), and switches `stable_version` back to `v1` (while an ordinary member attempts `PUT /api/agents/{agent}/rollout`)
- **THEN** at `0%` all new threads bind `v1` and keep `v1`'s live `display_name` and model bindings untouched, promoting the unchanged `v2` draft advances `stable_version` to `2` cleanly, at `50%` new threads deterministically split across `v1` and `v2` (keeping attachment preflight and submission consistent) and stay sticky per thread across subsequent turns, rolling back to `v1` restores `100%` `v1` traffic without creating a new version, and ordinary member rollout mutations return HTTP 403 (`access_denied`).

#### Scenario: Automatically pause canary traffic after a candidate failure spike

- **WHEN** an Agent has `stable_version = 1`, `candidate_version = 2`, `canary_bps = 5000`, and `auto_rollback = true`, unbound Automatic-routing `task_assign` or multi-Agent `stage_plan` Router runs execute alongside bound Agent runs, and incoming bound `v2` canary runs experience repeated terminal failures exceeding the failure-rate threshold while `v1` runs succeed
- **THEN** unbound `task_assign` failures and `stage_plan` Router completions do not skew `v2`'s rollout counters, bound `v2` error spikes automatically set `canary_bps = 0` and record `last_rollback_reason = "error_spike"` on `agent_rollouts`, subsequent new threads route `100%` to `v1`, and `#agent/{id}` displays the paused canary alert until an administrator adjusts or promotes a version.
