# Spec Delta

## MODIFIED Requirements

### Requirement: Create an executable Agent definition in the web interface

New general-purpose Agents MUST default to all system grants with every visible system choice checked and no external grants. Authenticated workspace members can inspect definitions and start conversations. Only administrators (`admin`) may create or update definitions (`POST /api/agents`, `PUT /api/agents/{agent}`), saving instructions, selecting tools and choosing a named workspace model connection or inheriting the workspace default.

#### Scenario: Create a GitHub assistant in the web interface

- **WHEN** a workspace administrator creates an Agent named “Repository Reader”, enters “Explain how to start the project using its README” as the instructions, and selects an available GitHub MCP read tool
- **THEN** the definition appears in the Agent list for all workspace members. Its detail page shows the version and member-facing configuration and lets any member start a conversation without writing or uploading code, while hiding Create and Edit controls from non-administrator members and rejecting non-administrator `POST /api/agents` or `PUT /api/agents/{id}` requests with HTTP 403 (`access_denied`).

#### Scenario: Edit the configuration while a task awaits input

- **WHEN** a workspace administrator saves a new Agent version while an existing thread is waiting for a reply
- **THEN** the next member reply uses the Agent’s current effective model connection and the thread’s original execution version for its instructions, skills, delegates and tools. A new task can use the updated version.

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

### Requirement: Save any subset of the available tool catalog

The platform MUST accept any selection of available tools through the full grant API and any subset of displayed choices through the Agent screens when creating or editing an Agent, without imposing a fixed tool count limit.

#### Scenario: Create with more than sixteen tools

- **WHEN** an administrator creates an Agent with all 46 available external tools selected
- **THEN** reopening the definition shows all 46 selected external tools.

#### Scenario: Edit a large selection

- **WHEN** an administrator edits that Agent and saves 17 of the 46 external tools
- **THEN** the new version contains exactly the 17 selected external tools and the unchanged system grants.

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

## ADDED Requirements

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
