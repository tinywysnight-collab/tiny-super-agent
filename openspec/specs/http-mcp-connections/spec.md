# http-mcp-connections Specification

## Purpose

Give workspace members access to remote MCP tools under their own credentials while preserving invitation-only conversation history and asynchronous task execution.

## Requirements

### Requirement: Register and discover remote tools

The plugin administrator SHALL be able to register a workspace-scoped Streamable HTTP endpoint with an authentication mode and refresh its tool catalog. Discovery SHALL preserve the identity of each server and tool independently of display names.

#### Scenario: Discover tools without deploying a Worker package

- **WHEN** the administrator registers an anonymous endpoint and refreshes discovery while a Worker is running
- **THEN** the catalog lists all returned tools, including subsequent pages, grouped by server. An authorized Agent can call a selected tool without a Worker restart.
- **AND** an ordinary member cannot register a server or change the catalog through the management API.

#### Scenario: Discover a protected server

- **WHEN** an administrator connects to a protected server and refreshes its catalog
- **THEN** authors can select the published tool descriptions without supplying credentials. Execution uses the requesting member's personal connection.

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

An authenticated thread member without a GitHub connection SHALL be offered “View conversation only” and “Connect GitHub” on first entry to a thread configured with GitHub MCP tools. Connection controls SHALL be available in English and Simplified Chinese.

#### Scenario: Follow a shared conversation without a GitHub account

- **WHEN** an invited member chooses “View conversation only” and later reopens the thread
- **THEN** they can read existing and newly published messages without another entry prompt. Their ordinary posting permissions still apply and they can choose “Connect GitHub” later.
- **AND** the preference belongs to this member and thread. An uninvited account cannot view the history or use the thread link to initiate a connection there.

#### Scenario: Return to the thread after authorization or reconnect

- **WHEN** the member selects “Connect GitHub” and grants access
- **THEN** the browser returns to the original thread with the connected account and a disconnect action. An unusable authorization that cannot be refreshed offers “Reconnect GitHub”.
- **AND** opening a thread that has no GitHub MCP tools does not trigger the GitHub entry choice.

### Requirement: Configure credentials by purpose

Each member SHALL be able to configure, replace and disconnect their own Sync and Execution credentials independently for the same provider. Background PR reads SHALL use only the selected Sync connection. Approving a review or external publication SHALL use only the approver's Execution connection and the Agent's bound tool grants.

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
- **THEN** the Agent runs once as that approver. Missing Execution authorization prompts that member to connect. Two simultaneous approvals cannot create two runs. Publishing to the PR requires explicit approval of that destination and provider write permission. Approval for a thread-only review does not authorize an external write.

#### Scenario: A teammate clarifies an approved review

- **WHEN** a member approves a review and a different thread member answers the Agent's clarification
- **THEN** the thread attributes the answer to its author. The review continues with the original approver's Execution connection and the approved destination.
- **AND** if that connection is unavailable, the review waits for the original approver to reconnect. Resuming on another Worker preserves the same approval.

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

- **WHEN** a member reads a child assignment in the parent thread's Delegated tasks section
- **THEN** the accepted member response and the child Agent's question or result have separate sender rows with avatars and timestamps. The Delegated tasks panel applies the same disclosure rules independently, using the most recent visible child question, answer or result across assignments.
- **AND** the question input, choices and child-thread link remain usable with the preview collapsed.

#### Scenario: Follow an active review in the conversation

- **WHEN** a member opens or reloads a thread with an active run
- **THEN** a status row above the composer shows the assigned Agent, three dots, and the current execution stage in the selected language. The row distinguishes queued work, model waits, active tools and waits for delegated work. Elapsed time derives from persisted event timestamps.
- **AND** the dots respect reduced-motion preferences and disappear on a question, completion or failure. The execution log retains the underlying events.

### Requirement: Scope discovered MCP guidance to its server

The workspace SHALL retain optional server usage instructions from successful MCP discovery alongside the tool catalog. Model-facing guidance SHALL identify its server and apply only to that server's tools selected for the executing Agent. Servers that omit instructions SHALL remain usable through their selected tool descriptions and schemas.

#### Scenario: Isolate guidance across servers and selections

- **WHEN** two registered servers provide different conventions and an Agent has selected a tool from just one
- **THEN** the model receives the selected tool definition and its server's convention, with no guidance from the unselected server
- **AND** an Agent with tools from both receives each convention scoped to its originating tools.

#### Scenario: Refresh or remove optional guidance

- **WHEN** a successful discovery refresh changes a server's instructions and a subsequent refresh omits them
- **THEN** a new run after each refresh uses the updated or absent guidance respectively, and the selected tool remains callable through its own definition.

### Requirement: Manage connections from a responsive server list

Connections SHALL show each server's identity, endpoint, authentication mode, account when known, connection state and active tool count. Administrators SHALL be able to reveal a registration form with a server-specific submit label. Members SHALL retain access to personal connection actions and GitHub Sync settings. Controls SHALL remain usable in English and Simplified Chinese at desktop and phone widths.

#### Scenario: Register a server from the list
- **WHEN** an administrator opens Connections and chooses Add server
- **THEN** a labeled registration form appears, supports the GitHub preset and closes upon successful registration
- **AND** a regular member sees personal connection controls without registration or discovery controls

#### Scenario: Refresh a catalog
- **WHEN** an administrator discovers tools for a server
- **THEN** the selected Discover tools button indicates activity with a spinning refresh icon, is disabled and exposes its busy state to assistive technology
- **AND** the result region stays empty during discovery and shows the total, added and removed counts after success, including zero changes
- **AND** on failure it displays a localized error and permits a retry

#### Scenario: Preserve an open registration during a redraw
- **WHEN** an administrator enters connection details and changes the interface language or refreshes another server on the same page
- **THEN** the registration form remains open with the entered values and the selected authentication fields available
- **AND** canceling, leaving Connections, or registering successfully clears the draft

### Requirement: Discover selected operations on demand
The native Worker SHALL limit disclosure to active operations of the bound Agent and scope shared guidance once per visible server. Discovery MUST NOT authorize dispatch.

#### Scenario: Load a selected operation from a large catalog
- **WHEN** at least eight active selected MCP operations are available to a native Agent outside a restricted delegation join
- **THEN** the model may distinguish them by server, operation, bounded purpose and read/write hint and load an individual schema through a read-only entry
- **AND** a subsequent call uses the original tool authorization and receipt path
- **AND** the execution log distinguishes available tools from actual MCP results

#### Scenario: Protect selection across reuse
- **WHEN** a tool is unavailable, a published skill attempts to expose another operation, or the Worker closes tools
- **THEN** discovery cannot add the unavailable operation or restore a closed tool
- **AND** smaller catalogs continue to expose selected schemas directly without repeated server guidance

### Requirement: Correct missing MCP inputs before remote execution

The platform SHALL check required model-supplied fields against the selected MCP tool schema before an external operation. It SHALL preserve the native scheduling, bound permissions, approvals and budget checks. A rejected call SHALL give the model safe corrective feedback and a separate diagnostic without creating a failed remote observation or pending effect.

#### Scenario: Correct an incomplete read

- **WHEN** an authorized model requests a read with a missing required field
- **THEN** the server receives no request for that call and the model can correct the missing input on its next turn
- **AND** a corrected request follows ordinary authorization and accounting and produces its own receipt

#### Scenario: Keep operation boundaries and server-provided values

- **WHEN** a batch includes valid siblings, an incomplete mutation or an unavailable tool
- **THEN** a local rejection cannot dispatch the mutation, create an uncertain external write, grant access or reveal hidden tool definitions
- **AND** a present false or zero value is not missing, platform-supplied idempotency inputs remain platform-owned and independent valid calls retain their normal ordering
- **AND** diagnostics exclude argument values, raw server messages and credentials

### Requirement: Preserve loaded MCP operations across history reduction

The native Worker SHALL keep successfully loaded MCP operations available in their own execution context while they remain eligible, even when the provider receives a reduced history. Discovery SHALL remain separate from execution authorization.

#### Scenario: Continue using a loaded operation after reduction

- **WHEN** a successful directory read falls outside the retained turns during semantic summarization or degraded reduction
- **THEN** the next decision and later decisions can use the same operation without a new directory read
- **AND** the outbound history stays reduced, each eligible schema appears once and execution still produces normal receipts

#### Scenario: Recover availability within the originating context

- **WHEN** a compacted context resumes from a checkpoint or an isolated subagent continues working
- **THEN** that context retains its own successful discoveries under the currently bound catalog
- **AND** a separate task, parent or sibling gains no availability from another context's reads

#### Scenario: Keep unavailable operations closed

- **WHEN** a directory read fails, a summary mentions a tool, the selected catalog loses an operation or a tool-free response is required
- **THEN** history reduction cannot use that condition to enable the operation
- **AND** ordinary authorization, audit, request limits and direct binding for small catalogs remain in effect

### Requirement: Renew continuing evidence authorization

The Worker SHALL attempt to renew expiring OAuth access for retained MCP evidence at native execution and evaluation boundaries using the original member's refresh grant. A successful renewal of the same grant SHALL preserve receipt continuity and use fresh credentials on later remote calls.

#### Scenario: Access expires during an assessment

- **WHEN** an eligible access token expires before a decision or while grading, revising or rechecking
- **THEN** renew and revalidate the original grant before further use and publication without repeating the model decision or source operation
- **AND** a clean renewal keeps the same receipt authority and the refreshed session replaces stale transport credentials

#### Scenario: Renewal cannot establish continuity

- **WHEN** a grant is removed, replaced, rejected, changes scope or cannot be refreshed after expiry
- **THEN** no stale result is disclosed and no newer credential is overwritten or removed by a stale refresh
- **AND** authorization remains scoped to the original workspace and executing member with no credential contents in logs
