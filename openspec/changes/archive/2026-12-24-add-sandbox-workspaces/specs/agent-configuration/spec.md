# Spec Delta

## MODIFIED Requirements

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

### Requirement: Identify the source and scope of general tools

The platform SHALL document each general tool's capability group, implementation source, AgentOS additions, availability and accessible data. The Agent editor SHALL distinguish the five selectable system capability groups from installed wheels and MCP tools, with an inline explanation of each capability group and external operation.

#### Scenario: Identify the tools available to a new Agent

- **WHEN** a member compares the documented tool inventory with a new General Agent and no external grants
- **THEN** its main model has 22 system operations in total, including four automatic core operations alongside the selections from five groups (with `read_todos` retired and `execute` separately gated), and no MCP resource operations. Role restrictions still apply during `general-purpose` delegation.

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

## ADDED Requirements

### Requirement: Opt in to the general sandbox on an Agent version

Only a workspace administrator SHALL grant the general profile revision to an immutable Agent version. This separate control MUST default off for existing and new Agents and require both file capability groups. The five groups alone SHALL never imply `execute`. An effective grant permits shell access as sandbox root only within a valid assignment.

#### Scenario: Save a version without widening existing access
- **WHEN** the administrator enables the general profile and later edits unrelated settings
- **THEN** the selected revision is preserved on omission, the editor explains root access, network policy and shared visibility, and earlier threads keep their pinned grants. A new version with explicit removal has no grant.

#### Scenario: Reject invalid sandbox settings
- **WHEN** a member directly changes execution settings, or an administrator requests an unavailable revision or omits a required file capability while retaining the grant
- **THEN** the member receives 403 or the invalid configuration receives 422 without partial mutation. Disabling the grant and file capabilities together succeeds. No tool, Skill or plugin can impersonate the reserved command name.
