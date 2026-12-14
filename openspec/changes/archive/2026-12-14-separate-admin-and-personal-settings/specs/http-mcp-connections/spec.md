# http-mcp-connections Specification

## ADDED Requirements

### Requirement: Configure system-level shared bearer MCP credentials

Administrators SHALL be able to register `auth="workspace_bearer"` (`credential_scope="system"`) MCP servers with a Fernet-encrypted workspace token. All members and Workers SHALL invoke Agent-enabled tools using that shared token without per-member setup (while external PR comment publication still requires the approver's personal Execution connection). Missing, corrupt, or 401 shared tokens SHALL fail with distinct admin-action errors without personal waits.

#### Scenario: Register and execute a system-level shared MCP server across ordinary and approved runs

- **WHEN** an administrator registers a `workspace_bearer` server with a shared token, refreshes discovery, and enables tools on an Agent, an ordinary member runs a task, and an approver approves an external PR review publication
- **THEN** ordinary tasks and approved PR diff reads execute with the encrypted workspace token without personal prompts (`credential_scope: "system"`, `connected: true`, zero secret disclosure), while the actual external PR comment publication step uses the approver's personal Execution connection (or fails closed with `mcp_personal_execution_required` if attempted through `workspace_bearer`).

#### Scenario: Fail cleanly on missing, corrupt, or unauthorized shared credentials

- **WHEN** a `workspace_bearer` server's encrypted token is missing, fails decryption, or receives HTTP 401 from the upstream MCP server during a task
- **THEN** the run fails with `mcp_shared_credential_invalid` or `mcp_shared_auth_failed` and displays a localized message telling the member to contact an administrator, without creating a personal `mcp_waits` prompt and without deleting the stored shared credential, and members can run tasks again once the administrator updates the token.

### Requirement: Update and soft-delete MCP servers without leaking credentials or stranding waiting threads

Administrators SHALL be able to edit (`PUT /api/mcp/servers/{id}`) and soft-delete (`DELETE /api/mcp/servers/{id}`) MCP servers while keeping OAuth `scope` separate from `credential_scope`. Same-URL name edits or token rotations SHALL preserve connections and catalogs; changing `url`, `auth`, or OAuth client settings SHALL clear credentials/consents, reject stale form submissions, and keep a manual skip option for open waits. Soft deletion SHALL preserve receipt names.

#### Scenario: Reject stale credential forms and in-flight requests after a same-mode URL change

- **WHEN** an administrator renames a server or rotates `shared_token` at the same `url`, and in another edit changes a `bearer` or `oauth` server's `url` from endpoint A to endpoint B while a member still has endpoint A's credential form or OAuth/discovery flow open
- **THEN** same-URL edits preserve OAuth `scope` and apply token rotation on the next run without restarting Workers, whereas changing to endpoint B clears stored personal credentials and pending consents, deactivates old tools, and rejects late form submissions, discovery writes, or OAuth callbacks tied to endpoint A (`409 mcp_server_changed`) so endpoint B never receives endpoint A's credentials.

#### Scenario: Preserve historical receipt names and manual skip after mode switch, URL edit, or soft deletion

- **WHEN** a thread is waiting on a requester's personal MCP authorization and an uninvited administrator changes the server's `url`, switches its `auth` to `workspace_bearer`, or soft-deletes the server (`DELETE /api/mcp/servers/{id}`)
- **THEN** no user message or run is auto-enqueued, stale OAuth callbacks and `/resume` attempts are rejected, other members still cannot answer on the requester's behalf (`403 personal_authorization_required`), historical thread receipts still display the original server and tool names, and the original requester retains the manual "View conversation only" skip action (`/api/mcp/servers/{id}/view`) to end the wait and continue conversing in the thread.

## MODIFIED Requirements

### Requirement: Register and discover remote tools

The workspace administrator (`admin`) SHALL be able to register, update, soft-delete, and refresh workspace-scoped Streamable HTTP MCP endpoints across system-level (`anonymous`, `workspace_bearer`, `credential_scope="system"`) and personal-level (`bearer`, `oauth`, `credential_scope="personal"`) modes. Discovery SHALL preserve the identity of each server and tool independently of display names.

#### Scenario: Discover tools without deploying a Worker package

- **WHEN** the administrator registers an anonymous or `workspace_bearer` endpoint and refreshes discovery while a Worker is running
- **THEN** the catalog lists all returned tools, including subsequent pages, grouped by server. An authorized Agent can call a selected tool without a Worker restart.
- **AND** an ordinary member can inspect the server and tool count read-only on the MCP Servers page but cannot register, edit, delete, or refresh a server through the UI or management API.

#### Scenario: Discover a protected server

- **WHEN** an administrator connects to a personal-level protected server (`bearer` or `oauth`) and refreshes its catalog
- **THEN** administrators can select the published tool descriptions on Agents without supplying personal credentials for other users, and execution uses the requesting member's personal connection configured in Personal Settings or authorized inline.

### Requirement: Choose how to enter a GitHub-enabled thread

An authenticated thread member without a personal GitHub connection SHALL be offered “View conversation only” and “Connect GitHub” on first entry to a thread configured with active personal-level (`bearer` or `oauth`) GitHub MCP tools. Threads using only system-level (`anonymous` or `workspace_bearer`) MCP tools SHALL NOT prompt members for personal GitHub connections. Connection controls SHALL be available in English and Simplified Chinese.

#### Scenario: Follow a shared conversation without a GitHub account

- **WHEN** an invited member chooses “View conversation only” on a thread with personal-level GitHub MCP tools and later reopens the thread
- **THEN** they can read existing and newly published messages without another entry prompt. Their ordinary posting permissions still apply and they can choose “Connect GitHub” later.
- **AND** the preference belongs to this member and thread. An uninvited account cannot view the history or use the thread link to initiate a connection there.

#### Scenario: Return to the thread after authorization or reconnect

- **WHEN** the member selects “Connect GitHub” from a thread or from Personal Settings (`#settings`), or cancels/fails an OAuth attempt
- **THEN** completing authorization from a thread returns the browser to the original `#thread/<id>` with the connected account and a disconnect action (and an unusable authorization offers “Reconnect GitHub”), completing or canceling authorization from Personal Settings returns to `#settings` instead of `#connections`, and opening a thread with only `workspace_bearer` or `anonymous` GitHub tools triggers no personal entry prompt.

### Requirement: Configure credentials by purpose

Each member SHALL configure, replace, and disconnect their own Sync and personal Execution credentials independently. Background PR reads SHALL use only the selected Sync connection. Approved PR tasks SHALL authenticate personal-level servers with the approver's Execution connection (and require personal Execution auth for external PR comment publication), while allowing Agent-granted `workspace_bearer` tools for reads and thread-only reviews.

#### Scenario: One member supplies two tokens

- **WHEN** a member configures a repository read token for Sync and a second token for Execution
- **THEN** each activity uses its designated connection. Revoking either token does not grant access through the other. Posting an ordinary workspace task or viewing published content requires only the applicable workspace permission.

### Requirement: Approve work requested by an external comment

Ordinary comments SHALL sync as conversation entries. An explicit Agent mention or a member selecting an ordinary comment for Agent work SHALL produce a pending action card. Only a current member authorized to dispatch the specified Agent SHALL approve execution. External authors need no linked workspace identity.

#### Scenario: Approve or ignore the proposed action

- **WHEN** a tracked comment asks the Agent to review a diff
- **THEN** members see the source comment, proposed action, target PR and result destination. No Agent work is dispatched until approval. Ignoring ends the request.
- **WHEN** an eligible member approves
- **THEN** the Agent runs once as that approver. Personal-level MCP calls use that approver's Execution authorization (prompting that member to connect if missing), while Agent-bound `workspace_bearer` read tools may read the approved target PR. Two simultaneous approvals cannot create two runs. Publishing externally to the PR requires explicit approval of that destination, the approver's personal Execution connection, and provider write permission. Approval for a thread-only review does not authorize an external write.

#### Scenario: A teammate clarifies an approved review

- **WHEN** a member approves a review and a different thread member answers the Agent's clarification
- **THEN** the thread attributes the answer to its author. Personal-level Execution calls and any approved external PR publication continue with the original approver's Execution connection and the approved destination.
- **AND** if that personal Execution connection is required and unavailable, the review waits for the original approver to reconnect. Resuming on another Worker preserves the same approval.

### Requirement: Manage connections from a responsive server list

The Platform MCP Servers page SHALL show each server's identity, endpoint, `credential_scope` (`system` or `personal`), authentication mode, readiness, and active tool count to all members, while restricting registration, editing, deletion, and discovery controls to administrators. Personal MCP credentials and personal GitHub Sync settings SHALL live on Personal Settings (`#settings`), usable in English and Simplified Chinese at desktop and phone widths.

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
