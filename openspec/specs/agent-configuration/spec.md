# agent-configuration Specification

## Purpose

The same general-purpose Agent capabilities let users create assistants for different purposes. The instructions, tools and model selected by the user determine how each version works. Execution records show which tools and sources produced a result.

## Requirements

### Requirement: Create an executable Agent definition in the web interface

New general-purpose Agents MUST default to all system grants with every visible system choice checked and no external grants. Authenticated workspace members can inspect definitions and start conversations. Only administrators (`admin`) may create or update definitions (`POST /api/agents`, `PUT /api/agents/{agent}`), saving instructions, selecting tools and choosing a named workspace model connection or inheriting the workspace default.

#### Scenario: Create a GitHub assistant in the web interface

- **WHEN** a workspace administrator creates an Agent named “Repository Reader”, enters “Explain how to start the project using its README” as the instructions, and selects an available GitHub MCP read tool
- **THEN** the definition appears in the Agent list for all workspace members. Its detail page shows the version and member-facing configuration and lets any member start a conversation without writing or uploading code, while hiding Create and Edit controls from non-administrator members and rejecting non-administrator `POST /api/agents` or `PUT /api/agents/{id}` requests with HTTP 403 (`access_denied`).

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

The platform MUST list system tools separately from MCP and wheel tools. On a new Agent, including a newly provisioned General Agent, all system grants start enabled, every visible system tool starts checked and all MCP operations, MCP resource grants and wheels start unchecked. Administrators SHALL be able to clear individual visible selections or all system grants. The Worker MUST honor the exact saved version at model exposure and dispatch.

#### Scenario: Inspect the configuration and the tools actually offered to the model

- **WHEN** the author keeps the system defaults and selects only one published external tool, saves the definition, and inspects the tools this version actually offers to the model
- **THEN** the configuration shows separate groups. The main model receives the selected external operation and eligible granted system tools, including clarification, file operations, planning and delegation. Unselected tools cannot be invoked.
- **AND** execution can access only the current thread's virtual files and its own isolated read-only mounts under `/skills/<scope>/` and `/mcp-tools/<scope>/`. Files belonging to other Agents' scopes, other tasks, and directories on the host are outside its scope.

#### Scenario: Run a short task with the pilot engine configuration

- **WHEN** the user assigns a task that uses a configured tool and opens the task and Agent configuration pages
- **THEN** the task can plan steps (`write_todos`), use thread virtual files, execute authorized tools, or ask for clarification through `ask_user`. Shell execution and cross-task long-term memory remain disabled, and planning follows the saved internal grant without a checkbox in the Agent editor.

#### Scenario: Grant built-in web search to a new version

- **WHEN** an administrator opens the Agent editor in English or Simplified Chinese without installing plugins or connecting an MCP server
- **THEN** Web search appears once with a localized label and description and starts checked on creation. Clearing it and saving excludes it from that version.
- **WHEN** the administrator enables it and starts a new conversation
- **THEN** the selected version may use the read-only tool. A previous ungranted thread cannot use it. A wheel cannot replace that built-in tool under the same ID.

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

The platform MUST accept any selection of available tools through the full grant API and any subset of displayed choices through the Agent screens when creating or editing an Agent, without imposing a fixed tool count limit.

#### Scenario: Create with more than sixteen tools

- **WHEN** an administrator creates an Agent with all 46 available external tools selected
- **THEN** reopening the definition shows all 46 selected external tools.

#### Scenario: Edit a large selection

- **WHEN** an administrator edits that Agent and saves 17 of the 46 external tools
- **THEN** the new version contains exactly the 17 selected external tools and the unchanged system grants.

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

### Requirement: Identify the source and scope of general tools

The platform SHALL document each general tool's implementation source, AgentOS additions, availability and accessible data. The Agent editor SHALL distinguish selectable platform tools from installed wheels and MCP tools, with an inline explanation of each visible operation.

#### Scenario: Identify the tools available to a new Agent

- **WHEN** a member compares the documented tool inventory with a new General Agent and no external grants
- **THEN** its main model has the 23 system grants below, including six internal operations, and no MCP resource operations. Role restrictions still apply during delegation.

| Model tool | Implementation source | AgentOS scope and activation |
| --- | --- | --- |
| `ls` | Deep Agents | System, list visible virtual entries |
| `read_file` | Deep Agents | System, scoped thread reads and authorized read-only mounts, with AgentOS local PDF text extraction and native media delivery subject to the connection settings |
| `write_file` | Deep Agents | System, writable virtual files only |
| `edit_file` | Deep Agents | System, edit permitted virtual text |
| `delete` | Deep Agents | System, delete permitted virtual files |
| `glob` | Deep Agents | System, find paths within the visible scope |
| `grep` | Deep Agents | System, literal text search with empty-result evidence |
| `task` | Deep Agents | System, delegate using AgentOS version and permission boundaries |
| `write_todos` | LangChain | Internal system tool, plan in the execution graph |
| `ask_user` | AgentOS using LangGraph | System, persist questions and resume in the same thread |
| `web_search` | AgentOS | System, search excerpts, weather and time |
| `web_fetch` | AgentOS | System, public page text and provenance |
| `apply_patch` | AgentOS | System, atomic edits in the virtual filesystem |
| `export_file` | AgentOS | System, publish a snapshot to the current thread |
| `current_time` | AgentOS | System, local clock and IANA time zones without network access |
| `tool_search` | AgentOS | Internal system tool, search authorized tools, skills and extensions |
| `context_info` | AgentOS | Internal system tool, virtual scope, models, delegates and remaining budget |
| `read_todos` | AgentOS reading LangChain state | Internal system tool, current plan |
| `compact_conversation` | Deep Agents | Internal system tool, metered manual compaction |
| `search_history` | AgentOS | System, published messages in this thread |
| `send_update` | AgentOS | System, in-thread progress and optional questions |
| `sleep` | AgentOS | Internal system tool, bounded interruptible delay |
| `rename_thread` | AgentOS | System, owner-requested ordinary thread title |
| `list_mcp_resources` | AgentOS with MCP client | MCP, discover accessible resources |
| `list_mcp_resource_templates` | AgentOS with MCP client | MCP, discover URI templates |
| `read_mcp_resource` | AgentOS with MCP client | MCP, read an authorized resource |

- **AND** the inventory attributes additional tools to their supplying wheel or MCP server, including the repository's separate GitHub review server and optional image generation tools. Skill selection alone grants no tool.

### Requirement: Grant general tools independently on immutable Agent versions

Only a workspace administrator SHALL change tool selections. Store a positive list of system tools for each version. For full grant requests, omission on creation SHALL select all system tools, omission on update SHALL preserve the current selection, and an explicit empty list SHALL select none. Existing versions MUST keep their prior effective permissions, including the prior Web search choice.

#### Scenario: Publish grants without widening existing threads

- **WHEN** an administrator uses the full grant API to save only Web fetch, later adds Apply patch, then clears both
- **THEN** each changed selection creates one new version. New tasks use that selection and older threads retain their original grants. Members can inspect settings but their direct mutation requests return HTTP 403.

#### Scenario: Enforce delegated and forged calls

- **WHEN** a parent lacks Web fetch and delegates to its general-purpose child and a permitted research specialist, or a model emits an unoffered tool name
- **THEN** only the specialist can fetch under its pinned grant. The built-in child inherits the parent scope, no child lends a grant back, and a forged call starts no operation. Router and rubric grading never receive these grants.

#### Scenario: Preserve a similarly named extension

- **WHEN** a workspace already has a wheel or MCP operation named `web_fetch` or `apply_patch` and later grants a built-in with that model name
- **THEN** old selections continue to resolve to their original implementations. Granting both produces distinct model names and attributable receipts, and granting either one alone cannot invoke the other.

#### Scenario: Exercise existing tools alongside the new grants

- **WHEN** a member uses an Agent with all system tools, a resource server, a skill and a specialist to plan, write, find, edit and delete a note, ask a question and delegate
- **THEN** all ten original framework and interaction tools retain their behavior and scope. The model receives each selected operation once. Skill files remain read-only, each used tool has attributable evidence and no optional grant enables host access.

#### Scenario: Preserve explicit deselection across saves and upgrades

- **WHEN** an administrator clears all system tools, saves, reopens the Agent, changes only its instructions and refreshes the catalog after MCP discovery
- **THEN** zero tools remain selected and an ordinary text reply works without any model tool declarations. Neither newly discovered tools nor a redraw restores a selection. An upgraded historical Agent retains its former ten tools plus only its previous explicit grants until edited.

#### Scenario: Enforce dependencies without restoring a disabled tool

- **WHEN** an administrator independently clears `task`, `ask_user`, `read_file` or a file mutation tool in the editor, or removes `write_todos` through the full grant API
- **THEN** the corresponding operation is absent and a forged call is denied. The editor explains affected visible capabilities without exposing internal tools. No delegate, skill read, manual question or planning call bypasses that choice. A patch requires the matching file operations. Required platform consent and the isolated read-only rubric evaluator remain separate from Agent tool selection.

### Requirement: Explain every tool where members choose or inspect it

Agent creation, editing and read-only details SHALL show each displayed tool's name, source, enabled state and an adjacent plain-language description of its function, scope and relevant limits or effects. Essential descriptions MUST be visible without hovering, accessible by keyboard and announced with their control. The UI MUST safely render external descriptions and disclose missing information.

#### Scenario: Understand a tool before granting it

- **WHEN** a member compares Web search, Web fetch, Delete, Apply patch, a published plugin and MCP tools on desktop and phone
- **THEN** visible descriptions distinguish finding excerpts from opening a page and identify which operations change thread files. Source and scope remain legible for unchecked tools. Third-party text is inert. A missing description identifies the provider and available operation metadata and explicitly says the provider supplied no explanation.

### Requirement: Show only member-facing system tools on Agent screens

The Agent creation, editing and read-only detail screens SHALL use one system catalog visibility rule. The full catalog, Agent API, model discovery, execution authorization and diagnostic evidence MUST retain their existing scope.

#### Scenario: Distinguish the 17 visible choices from the six internal operations

- **WHEN** an administrator opens a new Agent or any member inspects the saved definition
- **THEN** the visible system inventory in catalog order is `ls`, `read_file`, `write_file`, `edit_file`, `delete`, `glob`, `grep`, `task`, `ask_user`, `web_search`, `web_fetch`, `apply_patch`, `export_file`, `current_time`, `search_history`, `send_update`, `rename_thread`. The editor shows the correct checked states and details distinguish enabled and disabled choices.
- **AND** `tool_search`, `context_info`, `write_todos`, `read_todos`, `compact_conversation`, `sleep` have no rows, descriptions, dependency labels, controls or accessible names on these screens. Counts refer to visible choices. An empty visible selection makes no claim about internal permissions.
- **AND** a permitted internal tool remains callable, discoverable within its existing scope and attributable in execution records. A similarly named external operation stays in its provider group and keeps its own grant.

### Requirement: Preserve internal grants when saving visible selections

Administrators SHALL be able to submit `visible_system_tools` separately from the full `system_tools` field. A nonempty visible selection MUST combine with internal defaults on creation and exactly the current version's effective internal grants on update. A deliberate empty selection SHALL disable all system tools. An unchanged system selection on edit MUST be omitted. External grants remain independent.

#### Scenario: Preserve custom and historical permissions through a partial edit

- **WHEN** an administrator changes a visible selection while keeping at least one checked, including after another administrator changes internal grants
- **THEN** the saved version uses the submitted visible set and the current internal grants at save time. A legacy version retains only its historical internal planning grant. Existing Web search selections and unedited external grants keep their previous meaning.
- **AND** saving unrelated fields for a version with only internal grants, no grants or a custom subset preserves those grants. Existing threads remain pinned.

#### Scenario: Explicitly clear all system access

- **WHEN** an administrator deselects the final visible system tool on creation or edit
- **THEN** the form explains before saving that this also disables internal operations. Saving records zero system grants while preserving selected external tools. Refreshing, editing unrelated fields and saving again keep the empty grant list.
- **AND** selecting one visible system tool on a later edit grants only that tool. Rechecking a choice before the original save cancels the pending clear.

#### Scenario: Reject ambiguous or invalid visible selections

- **WHEN** a request supplies both fields, duplicate entries, a non-list, or an internal, external or unknown ID in `visible_system_tools`
- **THEN** the server returns HTTP 422 without creating a version. A member without administrative rights cannot change either selection. The full `system_tools` API continues to support explicit internal grants, omission and an empty list.

### Requirement: Retire specialist selection on Agent definitions

The Agent editor and definition API SHALL stop offering configurable specialist subagents. Creating or editing an Agent MUST NOT create, copy or implicitly reactivate workspace delegate relationships. The standalone workspace Agents remain available for authorized selection in threads. Only administrators may modify Agent definitions.

#### Scenario: Create and edit Agents without a specialist picker

- **WHEN** an administrator creates an Agent, edits a definition that previously listed specialists and reopens its details alongside an ordinary member
- **THEN** create, edit and detail views omit the specialist list. The saved requests omit `delegate_ids`. Unrelated grants, model settings and skills follow their normal save rules. Members can still inspect definitions and cannot edit them.

#### Scenario: Reject legacy writes without silently assigning collaborators

- **WHEN** an administrator sends a nonempty `delegate_ids` list to `POST /api/agents` or `PUT /api/agents/{agent}`
- **THEN** the API returns HTTP 422 with `specialist_configuration_removed` and changes no definition, version or membership. Omission and an empty list are accepted without creating delegates. A non-list value including null returns HTTP 422 without mutation. Responses from `GET /api/agents`, `POST /api/agents` and `PUT /api/agents/{agent}` omit the field. An unauthorized mutation still returns HTTP 403.

### Requirement: Keep the built-in general-purpose helper available under task

For new bindings the selectable `task` tool SHALL offer only `general-purpose`, subject to the saved grant and existing child restrictions. This helper inherits the caller's permitted tools, skills and shared Run budget. It MUST NOT acquire a peer's tools, join the roster, call `mention_agent` or become a separately scheduled thread Agent.

#### Scenario: Delegate internally without a configured specialist

- **WHEN** a main Agent with `task` delegates a short analysis to `general-purpose` and then requests a workspace Agent through `task` by name
- **THEN** the built-in helper returns its result inside the same Run. The named specialist request fails without starting work, even if that Agent belongs to the thread. The roster stays unchanged.

#### Scenario: Respond directly to a simple request

- **WHEN** a member addresses only a parent Agent that can answer a greeting without assistance
- **THEN** the original thread receives its answer with zero subagent invocations.

#### Scenario: Preserve explicit task deselection

- **WHEN** the saved version disables `task` but retains another system tool in a multi-Agent thread
- **THEN** no `task` schema is offered and a forged helper call is rejected. The ordinary main-Agent eligibility rule for `mention_agent` continues to apply independently.

### Requirement: Honor specialist bindings made before retirement

The platform SHALL preserve pre-upgrade task-bound specialists, their scoped grants, prior receipts, checkpoints and pending interactions across restart, safe rerun and import. New bindings MUST NOT derive specialist access from historical Agent definitions alone. Existing requirements about configured specialists continue to govern only preserved bindings.

#### Scenario: Resume a pinned specialist and compare a fresh thread

- **WHEN** a legacy task has a specialist waiting for an answer or personal authorization, the installation upgrades, an administrator edits the Agent, and a replacement Worker resumes it
- **THEN** the bound specialist finishes with its original version and authorized tools. History and usage remain attributable. No peer is added automatically. A new thread using the same parent, even before an edit, has no workspace specialist through `task`.

#### Scenario: Prevent fresh bindings through alternate entry points

- **WHEN** a new task selects an old definition by explicit assignment, automatic routing or Channel dispatch, or a member enrolls an Agent for the first time in an older thread
- **THEN** the new binding offers no configured specialists, including after restart or rerun. A preserved pre-upgrade binding reactivated in its original thread keeps its exact recorded scope. A missing specialist pin cannot resolve to a newer version. Neither the thread sidebar nor `GET /api/threads/{thread}` lists an MCP server available solely to an unpinned specialist. An exact historical pin preserves its authorized server without gaining later grants.
