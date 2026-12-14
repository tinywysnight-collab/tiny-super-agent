# http-mcp-connections Specification

## Purpose

Give workspace members access to remote MCP tools under their own credentials while preserving invitation-only conversation history and asynchronous task execution.

## Requirements

### Requirement: Register and discover remote tools

The workspace administrator (`admin`) SHALL be able to register, update, soft-delete, and refresh workspace-scoped Streamable HTTP MCP endpoints across system-level (`anonymous`, `workspace_bearer`, `credential_scope="system"`) and personal-level (`bearer`, `oauth`, `credential_scope="personal"`) modes. Discovery SHALL preserve the identity of each server and tool independently of display names.

#### Scenario: Discover tools without deploying a Worker package

- **WHEN** the administrator registers an anonymous or `workspace_bearer` endpoint and refreshes discovery while a Worker is running
- **THEN** the catalog lists all returned tools, including subsequent pages, grouped by server. An authorized Agent can call a selected tool without a Worker restart.
- **AND** an ordinary member can inspect the server and tool count read-only on the MCP Servers page but cannot register, edit, delete, or refresh a server through the UI or management API.

#### Scenario: Discover a protected server

- **WHEN** an administrator connects to a personal-level protected server (`bearer` or `oauth`) and refreshes its catalog
- **THEN** administrators can select the published tool descriptions on Agents without supplying personal credentials for other users, and execution uses the requesting member's personal connection configured in Personal Settings or authorized inline.

### Requirement: Authorize a personal connection

Authenticated members SHALL be able to connect within their workspace using a bearer token or an OAuth authorization code flow, including GitHub PAT and GitHub OAuth. Calls SHALL remain within the initiating user's provider permissions and bound Agent grants.

#### Scenario: Use a personal token for a private read

- **WHEN** a user requests a fresh private PR read with their GitHub PAT
- **THEN** the Worker uses that connection and records the actual result. A second member requesting the same read with insufficient repository access receives the provider denial without receiving a fresh privileged result.
- **AND** provider secrets are excluded from shared history, execution evidence and client-readable connection details.

#### Scenario: Reuse and disconnect a personal connection

- **WHEN** a user connects through OAuth and opens another thread using the same server and sufficient scopes
- **THEN** the thread shows the connected account and permits authorized calls without another consent prompt.
- **WHEN** the user disconnects GitHub
- **THEN** new protected calls using that connection and purpose across that user's workspace require authorization again. Their other connection, other users' connections and existing thread access remain available.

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

### Requirement: Poll a tracked pull request into its thread

Publishing a tracking task SHALL trigger an immediate read using the publisher's Sync connection, then recurring reads at the stored interval subject to provider rate limits. Every Agent SHALL receive the built-in tracking tool outside the configurable business tool catalog. An omitted interval SHALL default to one minute on creation and preserve the saved value on subsequent calls.

#### Scenario: Manage a tracking interval from the original conversation

- **WHEN** a publisher asks a general Agent to track a PR and later asks for updates every ten minutes in that thread
- **THEN** the first sync is due immediately and the initial interval is one minute. The second request changes the original schedule to ten minutes. Asking to continue tracking keeps ten minutes. Only the publisher or current Sync owner can change the interval.
- **AND** new commits and comments appear once in the corresponding thread with their source. An unchanged poll adds no message or model call. The schedule survives a Worker replacement. Issue-comment and inline-review-comment feeds resume from independent persisted update timestamps. The Worker commits both positions with the complete poll batch.

### Requirement: Recover a paused tracking task

An unusable Sync credential SHALL pause affected tracking and publish a recovery card with the last successful sync time. Any current thread member SHALL be able to offer their own Sync connection for that task. Successful takeover requires read access to the exact tracked PR.

#### Scenario: Resume from the last successful sync

- **WHEN** the Sync credential can be renewed silently
- **THEN** polling continues with the renewed grant, the same sync owner and the same schedule.
- **WHEN** renewal is unavailable or access to this PR is lost
- **THEN** the task shows the reason and a recovery action. Failed access checks leave the card open. Of two concurrent qualified members only one takes over.
- **AND** the winner triggers immediate catch-up from the last successful position, publishes still-available updates once and resumes the saved polling interval. The change is confined to this tracking task. Published history, original authorship and Execution connections are preserved.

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

### Requirement: Resume authorized work on any Worker

A protected call awaiting personal authorization SHALL release its Worker and preserve its initiating user, task, tool and original thread. Only that user's authorization for the intended server may resume that operation.

#### Scenario: Replace the Worker during consent

- **WHEN** Worker A releases a pending request, A stops, the initiator completes authorization and Worker B starts
- **THEN** B continues the same operation, posts the result in the original thread and records one successful tool call. Reopening the callback does not enqueue another execution.
- **AND** a delegated call retains the original requester's identity and the child task's bound Agent tool grants.

#### Scenario: Decline a pending connection

- **WHEN** the requester chooses to continue viewing instead of connecting for a pending call
- **THEN** the pending operation ends without contacting the protected tool. Later connecting from the thread controls does not execute that declined request.

### Requirement: Identify thread senders and preview assistant replies

Thread messages SHALL prominently identify the member, responding Agent or external author, with a decorative avatar and secondary timestamp. GitHub comments SHALL show the login and a GitHub source badge. PR and commit updates SHALL have a distinct localized PR update label.

#### Scenario: Scan a conversation and expand a reply

- **WHEN** a member opens a thread containing comments, updates and assistant replies
- **THEN** the member can distinguish each sender in either locale, including on previously synchronized messages.
- **AND** automatic PR updates are styled as compact sync events. Imported comments show their original author and a distinct comment label. A recognized source URL is presented as a labeled link. A comment can offer “Request agent review” to create an approval card. The two approval destinations have distinct visible labels and icons, and Ignore has an accessible name in both languages.
- **AND** the latest thread message starts fully expanded. Earlier assistant replies exceeding three rendered lines start collapsed to three lines. A new message updates these defaults, preserving explicit user choices. Long replies have a keyboard-operable expand and collapse control. Short replies are fully visible. The state is independent per message and survives live updates and language changes in the open thread. Question and approval controls remain available.

#### Scenario: Read a delegated reply in the parent thread

- **WHEN** a member reads a synthesized reply produced after in-process specialist subagent delegation (or views any historical delegated thread record)
- **THEN** the parent thread displays the responding Agent's sender row with avatar, timestamp and three-line disclosure behavior, while tool calls and usage record the specialist subagent's executed operations on the run.

#### Scenario: Follow an active review in the conversation

- **WHEN** a member opens or reloads a thread with an active run
- **THEN** a status row above the composer shows the assigned Agent, three dots, and the current execution stage in the selected language. The row distinguishes queued work, model waits and active tools. Elapsed time derives from persisted event timestamps.
- **AND** the dots respect reduced-motion preferences and disappear on a question, completion or failure. The execution log retains the underlying events.

### Requirement: Scope discovered MCP guidance to its server

The workspace SHALL retain optional server usage instructions from successful MCP discovery alongside the tool catalog. Model-facing guidance SHALL identify its server, apply only to that server's tools selected for the executing Agent, and appear at most once per active server in each model request regardless of how many tools from that server are enabled. Servers that omit instructions SHALL remain usable through their selected tool descriptions and schemas.

#### Scenario: Isolate guidance across servers and selections

- **WHEN** two registered servers provide different conventions and an Agent selects ten tools from server A and zero from server B
- **THEN** the model receives the ten tool definitions from server A with server A's convention included once rather than repeated ten times, and receives no guidance from server B
- **AND** an Agent with tools from both servers receives each server's convention once, scoped to its originating server.

#### Scenario: Refresh or remove optional guidance

- **WHEN** a successful discovery refresh changes a server's instructions and a subsequent refresh omits them
- **THEN** a new run after each refresh uses the updated or absent guidance respectively, and the selected tool remains callable through its own definition.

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

### Requirement: Disclose large MCP toolsets on demand across summarization

When an executing Agent or specialist subagent selects eight or more MCP tools, the Worker SHALL mount a per-agent read-only `/mcp-tools/<scope>/` catalog, bind each tool after `read_file`, keep unlocked tools bound across summarization, and deny cross-agent access. Premature calls to authorized deferred MCP tools SHALL return a recoverable `tool_not_enabled` `ToolMessage` with the `SKILL.md` path, while unauthorized calls SHALL fail closed with `invalid_tool`.

#### Scenario: Unlock selected MCP tools lazily and retain them after summarization

- **WHEN** an Agent with ten selected MCP tools starts a run, reads `/mcp-tools/main/<operation>/SKILL.md` to unlock one operation, and later triggers automatic conversation summarization
- **THEN** turn one omits the ten full MCP JSON schemas, the read operation becomes callable on the next turn, and that unlocked operation remains bound and callable on turns after summarization compacts earlier messages.

#### Scenario: Recover when an authorized deferred MCP tool is called before unlock

- **WHEN** an Agent with eight or more selected MCP tools invokes one of its authorized deferred MCP tools before (or in the same turn as) reading its `/mcp-tools/<scope>/<slug>/SKILL.md` entry, and in a separate run attempts to invoke an unauthorized tool
- **THEN** the premature authorized deferred call returns a structured `tool_not_enabled` error `ToolMessage` pointing to its `SKILL.md` path without aborting the run so the unlocked tool succeeds on the next turn, while the unauthorized tool call fails the run with `invalid_tool`.

#### Scenario: Enforce per-agent isolation on lazy MCP tool mounts

- **WHEN** a parent Agent and a specialist subagent each mount eight or more distinct MCP tools under `/mcp-tools/main/` and `/mcp-tools/sub-<agent_id>/`
- **THEN** each Agent can read and unlock only its own `/mcp-tools/<scope>/` entries and receives permission denied on any write or cross-scope read, ls, glob, or grep.

### Requirement: Reuse MCP sessions within a run and report recoverable tool errors

The Worker SHALL reuse an initialized Streamable HTTP MCP session per server and credential revision within one run and close sessions on exit. Missing required top-level fields or read-only MCP failures/timeouts SHALL return a structured error `ToolMessage` without aborting the run. Tool outputs exceeding 4,000 tokens (~16 KB) SHALL offload to `/large_tool_results/` for paged `grep` and `read_file` access.

#### Scenario: Multiple reads to one MCP server share a run session

- **WHEN** an Agent invokes three tools on the same MCP server under the same member credential during a single run
- **THEN** the Worker initializes the MCP session once for that server during the run, reuses it for all three calls, and closes it on run exit.

#### Scenario: Missing required argument or read-only tool failure allows model recovery

- **WHEN** the model calls an enabled MCP tool while omitting a required top-level input field or calls a read-only MCP tool that times out or returns a remote error
- **THEN** the Worker returns a structured error result to the model without terminating the run so the model can supply the missing argument or report the unavailable source in its reply.

#### Scenario: Offload mid-size tool outputs at the 4,000-token eviction threshold

- **WHEN** a tool returns a ~20 KB text payload (exceeding the 4,000-token eviction threshold) during a run
- **THEN** `MeteredFilesystemMiddleware` offloads the payload to `/large_tool_results/<call_id>` and returns a compact preview with paging guidance instead of keeping the full payload inline in subsequent model turns.

### Requirement: Fail closed on uncertain in-flight write tool outcomes

Before dispatching any non-read-only business tool, the Worker SHALL persist an in-flight write reservation with an idempotency key. Pre-effect rejections (`401` consent, `403` denial, or `400`/`422` validation) SHALL release the reservation, whereas post-dispatch timeouts, transport drops, HTTP `408`/`502`/`503`/`504`, or an orphaned `pending` reservation found on Worker lease takeover SHALL mark the reservation uncertain and fail with `tool_outcome_unknown`.

#### Scenario: Non-read-only MCP timeout stops blind model retry

- **WHEN** an Agent invokes a non-read-only MCP tool and the transport times out or drops after the request is sent
- **THEN** the Worker records the reservation as uncertain with its idempotency key and fails the run with `tool_outcome_unknown` instead of returning a recoverable tool error to the model.

#### Scenario: Sudden Worker exit leaves an in-flight write reservation

- **WHEN** Worker A persists a `pending` write reservation and exits abruptly before recording completion or failure, and Worker B reclaims the expired run lease
- **THEN** Worker B promotes the leftover `pending` reservation to `uncertain` and fails the run with `tool_outcome_unknown` without re-dispatching the external write.

#### Scenario: Definite pre-effect rejection releases write reservation

- **WHEN** a non-read-only MCP call is rejected before side effects with `401` consent required, `403` access denied, or `400`/`422` schema rejection
- **THEN** the Worker releases the reservation without `tool_outcome_unknown` and either enters personal OAuth consent (`401`) or reports the definite rejection.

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
