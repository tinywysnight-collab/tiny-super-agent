# Spec Delta

## MODIFIED Requirements

### Requirement: Identify the source and scope of general tools

The platform SHALL document each general tool's capability group, implementation source, AgentOS additions, availability and accessible data. The Agent editor SHALL distinguish the five selectable system capability groups from optional model-backed capabilities, installed wheels and MCP tools, with an inline explanation of each capability group and external operation.

#### Scenario: Identify the tools available to a new Agent

- **WHEN** a member compares the documented tool inventory with a new General Agent and no external grants
- **THEN** its main model has the 22 system grants below (18 operations across the five capability groups plus the four automatic core runtime operations, with `read_todos` retired and `generate_image` separately gated on an explicit `image_model_connection` binding outside the 22 default system tools), and no MCP resource operations. Role restrictions still apply during `general-purpose` delegation.

| Model tool | Capability group | Implementation source | AgentOS scope and activation |
| --- | --- | --- | --- |
| `ls` | `files_read` | Deep Agents | System, list visible virtual entries |
| `read_file` | `files_read` | Deep Agents | System, scoped thread reads and authorized read-only mounts, with AgentOS local PDF text extraction and native media delivery subject to connection settings |
| `glob` | `files_read` | Deep Agents | System, find paths within the visible scope |
| `grep` | `files_read` | Deep Agents | System, literal text search with empty-result evidence |
| `write_file` | `files_write` | Deep Agents | System, writable virtual files only |
| `edit_file` | `files_write` | Deep Agents | System, edit permitted virtual text |
| `delete` | `files_write` | Deep Agents | System, delete permitted virtual files |
| `apply_patch` | `files_write` | AgentOS | System, atomic edits in the virtual filesystem |
| `export_file` | `files_write` | AgentOS | System, main Agent only, publish a snapshot to the current thread |
| `generate_image` | Separate image connection binding | AgentOS with Gemini API | Conditional on bound `image_model_connection` (plus `files_read` and `files_write`), outside the 22 default system tools (`SYSTEM_TOOL_NAMES`). Synthesize or edit PNG/JPEG files into `{generated_root}/{main_gen_scope}/` |
| `web_search` | `web` | AgentOS with MCP client | System, public Exa search excerpts and Open-Meteo weather |
| `web_fetch` | `web` | AgentOS | System, public page text and provenance |
| `task` | `collaboration` | Deep Agents | System, main Agent only, delegate to built-in `general-purpose` helper (`collaboration` also authorizes `mention_agent` in multi-Agent threads) |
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

### Requirement: Bind an optional Gemini image generation connection on an Agent version

Only administrators (`admin`) SHALL bind optional `image_model_connection` (same-workspace `kind="image"`, default `null`) and `max_image_calls` (`1..32`, default `8`) on Agent versions, requiring `files_read` and `files_write`. `SYSTEM_TOOL_NAMES` stays at 22 tools, `RESERVED_MODEL_NAMES` reserves wire name `generate_image` (aliasing wheel IDs via `agentos_wheel_<sha256>` while MCP tools keep `mcp_<uid>`), and unbound versions omit `generate_image` from dispatchable tools.

#### Scenario: Enable and preserve an image generation connection on an Agent version

- **WHEN** an administrator binds `Nano Banana Studio` as `image_model_connection` with `max_image_calls=6` on v1 (starting a v1 thread), updates only instructions on v2 without resending those fields (starting v2 threads), and clears `image_model_connection` on v3 (starting a v3 thread)
- **THEN** each configuration change creates a new immutable Agent version, v2 preserves `image_model_connection` and `max_image_calls=6`, existing v1 and v2 threads retain `generate_image` on their pinned versions while the v3 thread omits `generate_image` from `_allowed_eager` in both parent and `general-purpose` scopes (rejecting forged calls with zero execution), and ordinary members receive HTTP 403 (`access_denied`) on direct mutations.

#### Scenario: Reject invalid image connection bindings and reserved tool-name collisions

- **WHEN** an administrator submits `image_model_connection` pointing to a `kind="chat"`, unknown, or foreign-workspace connection, clears `files_read` or `files_write` while keeping `image_model_connection`, or submits `max_image_calls` outside `1..32`, and separately grants both a wheel plugin with entry-point ID `generate_image` and an MCP operation with remote name `generate_image` (`mcp_<uid>`) alongside or without `image_model_connection`
- **THEN** invalid Agent saves fail with HTTP 422 without creating a version, the wheel receives its `agentos_wheel_<sha256>` wire alias and the MCP operation keeps its `mcp_<uid>` wire ID without shadowing `generate_image`, granting them alongside `image_model_connection` exposes three distinct wire names and attributable receipts, and forged `generate_image` calls on unbound versions invoke neither built-in Gemini nor external tools.
