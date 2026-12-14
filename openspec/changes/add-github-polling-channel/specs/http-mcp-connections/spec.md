# http-mcp-connections Specification

## MODIFIED Requirements

### Requirement: Configure system-level shared bearer MCP credentials

Administrators SHALL be able to register `auth="workspace_bearer"` (`credential_scope="system"`) MCP servers with a Fernet-encrypted workspace token. All members, Channel-dispatched tasks, and Workers SHALL invoke Agent-enabled tools using that shared token without per-member setup. Missing, corrupt, or 401 shared tokens SHALL fail with distinct admin-action errors without personal waits.

#### Scenario: Register and execute a system-level shared MCP server across ordinary and approved runs

- **WHEN** an administrator registers a `workspace_bearer` server with a shared token, refreshes discovery, and enables tools on an Agent, and an ordinary member or a mapped GitHub Channel `@mention` event runs a task on that Agent
- **THEN** both ordinary workspace tasks and Channel-dispatched PR/Issue runs execute the Agent's enabled tools with the encrypted workspace token without personal prompts (`credential_scope: "system"`, `connected: true`, zero secret disclosure), while the Channel subsystem itself performs no automatic outbound GitHub comment publication.

#### Scenario: Fail cleanly on missing, corrupt, or unauthorized shared credentials

- **WHEN** a `workspace_bearer` server's encrypted token is missing, fails decryption, or receives HTTP 401 from the upstream MCP server during a task
- **THEN** the run fails with `mcp_shared_credential_invalid` or `mcp_shared_auth_failed` and displays a localized message telling the member to contact an administrator, without creating a personal `mcp_waits` prompt and without deleting the stored shared credential, and members can run tasks again once the administrator updates the token.

### Requirement: Identify thread senders and preview assistant replies

Thread messages SHALL prominently identify the member, responding Agent, or external GitHub author, with a decorative avatar and secondary timestamp. Channel-ingested GitHub PR/Issue cards and comments SHALL show the GitHub login, a GitHub source badge, and a labeled source link.

#### Scenario: Scan a conversation and expand a reply

- **WHEN** a member opens a thread containing Channel-ingested GitHub PR/Issue summaries, external comments, and assistant replies
- **THEN** the member can distinguish each sender in either locale, including external GitHub PR/Issue summary cards and comments with their original author login and labeled source URL.
- **AND** the latest thread message starts fully expanded. Earlier assistant replies exceeding three rendered lines start collapsed to three lines. A new message updates these defaults, preserving explicit user choices. Long replies have a keyboard-operable expand and collapse control. Short replies are fully visible. The state is independent per message and survives live updates and language changes in the open thread. Question controls remain available.

#### Scenario: Read a delegated reply in the parent thread

- **WHEN** a member reads a synthesized reply produced after in-process specialist subagent delegation (or views any historical delegated thread record)
- **THEN** the parent thread displays the responding Agent's sender row with avatar, timestamp and three-line disclosure behavior, while tool calls and usage record the specialist subagent's executed operations on the run.

#### Scenario: Follow an active review in the conversation

- **WHEN** a member opens or reloads a thread with an active run
- **THEN** a status row above the composer shows the assigned Agent, three dots, and the current execution stage in the selected language. The row distinguishes queued work, model waits and active tools. Elapsed time derives from persisted event timestamps.
- **AND** the dots respect reduced-motion preferences and disappear on a question, completion or failure. The execution log retains the underlying events.

### Requirement: Manage connections from a responsive server list

The Platform MCP Servers page SHALL show each server's identity, endpoint, `credential_scope` (`system` or `personal`), authentication mode, readiness, and active tool count to all members, while restricting registration, editing, deletion, and discovery controls to administrators. Personal MCP credentials SHALL live on Personal Settings (`#settings`), usable in English and Simplified Chinese at desktop and phone widths.

#### Scenario: Register a server from the list

- **WHEN** an administrator opens MCP Servers and chooses Add server
- **THEN** a labeled registration form appears supporting system-level (`anonymous`, `workspace_bearer`) and personal-level (`bearer`, `oauth`) modes plus the GitHub preset, and closes upon successful registration
- **AND** a regular member viewing MCP Servers sees the read-only server catalog without registration, edit, delete, discovery, or inline personal-token forms, and manages their own personal MCP connections in Personal Settings

#### Scenario: Refresh a catalog

- **WHEN** an administrator discovers tools for a server
- **THEN** the selected Discover tools button indicates activity with a spinning refresh icon, is disabled and exposes its busy state to assistive technology
- **AND** the result region stays empty during discovery and shows the total, added and removed counts after success, including zero changes
- **AND** on failure it displays a localized error and permits a retry

#### Scenario: Preserve an open registration during a redraw

- **WHEN** an administrator enters connection details and changes the interface language or refreshes another server on the same page
- **THEN** the registration form remains open with the entered values and the selected authentication fields available
- **AND** canceling, leaving MCP Servers, or registering successfully clears the draft

## REMOVED Requirements

### Requirement: Configure credentials by purpose

**Reason**: Replaced by administrator-managed read-only GitHub polling Channels (`event-channels`) for inbound event ingestion and system/personal MCP servers for tool execution.
**Migration**: Configure repository event polling under Platform -> Channels (`#channels`) and MCP execution credentials under Platform -> MCP Servers (`#connections`) or Personal Settings (`#settings`).

### Requirement: Poll a tracked pull request into its thread

**Reason**: Replaced by repository-level incremental polling in `event-channels`, eliminating the per-thread `track_pull_request` built-in model tool and per-member `github_sync_connections`.
**Migration**: Register watched repositories on a GitHub Channel under Platform -> Channels (`#channels`).

### Requirement: Recover a paused tracking task

**Reason**: Personal PR tracking tasks and member Sync credential takeovers (`/api/pr-tracking/{track}/takeover`) are retired with `pr_tracks`.
**Migration**: Administrators update or resume paused Channel PAT credentials directly under Platform -> Channels (`#channels`).

### Requirement: Approve work requested by an external comment

**Reason**: Manual `pr_actions` approval cards (`/api/pr-actions/{message}`) are replaced by YAML identity-mapped automatic dispatch in `event-channels`; unfinished pre-upgrade approval runs are closed cleanly as `retired_pr_approval` during migration.
**Migration**: Map workspace users to GitHub logins and repository roles in `AGENTOS_CHANNEL_MAP` (`channel-map.yaml`).
