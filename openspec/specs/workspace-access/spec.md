# workspace-access Specification

## Purpose

Users sign in to their own Agent workspace and can resume the same work across sign-in sessions. The server identifies who initiated a task, which workspace owns its data and which operations are permitted.

## Requirements

### Requirement: Sign in and sign out

The platform MUST provide a provisioned account and workspace and allow independently authenticated member accounts in the same workspace. The server protects the workspace web interface, data API and real-time subscriptions using valid sign-in sessions.

#### Scenario: Enter the workspace with the provisioned account

- **WHEN** the user submits valid credentials for a workspace administrator account
- **THEN** the administrator enters the workspace, sees the provisioned general-purpose Agent and can create or edit Agents, while an ordinary non-administrator member entering the workspace can view and start conversations with Agents without permission to create or edit them.

#### Scenario: Invalid credentials and a signed-out session

- **WHEN** the user submits incorrect credentials or tries to reopen a protected thread with the original session after signing out
- **THEN** the web interface requires sign-in, and the data API denies requests to read history or submit messages.

#### Scenario: Provision a second independent account

- **WHEN** the administrator adds another member to an existing workspace
- **THEN** each user can sign in independently. Signing out ends real-time updates for that session while the other account continues working. Existing accounts, credentials and task history are preserved.

### Requirement: Workspace ownership and continuity across sessions

The platform MUST derive the user and workspace from the authenticated session and persist the ownership or initiator relationships for Agents, Router sessions, threads and tasks.

#### Scenario: Resume the original task after signing in again

- **WHEN** the user creates an Agent, assigns a task, receives a question, signs out, and signs in to the same account in another browser
- **THEN** the user can find the same Agent, task and history, open the original thread and answer the original question.

#### Scenario: A request specifies a different workspace

- **WHEN** the client supplies a workspace that does not match the authenticated session or requests a resource outside that workspace
- **THEN** the server rejects the operation and does not create a run under the identity specified by the client.

### Requirement: Share a thread by invitation

Tasks and threads MUST be visible only to their creator by default, including tasks created before the upgrade. Only the creator may invite accounts from the same workspace. Invited members can read the entire thread and reply. Router, lists, details, usage and real-time notifications use the same visibility rules.

#### Scenario: Invite a colleague to an existing task

- **WHEN** user A has submitted two tasks and subsequently invites user B to one of their threads
- **THEN** user B can find the invited task in their own Router and task list, see user A's published messages and the Agent's history, and reply. Inviting the same user again leaves one task and one membership record.

#### Scenario: Private tasks and invitation permissions

- **WHEN** an uninvited account views the list, opens a known link, sends a reply or subscribes to updates
- **THEN** that account cannot see the thread's content, status or usage, or submit a message to it. Invited members can post, only the creator can add participants, and accounts from other workspaces cannot join.

### Requirement: Invitation submission feedback

The workspace MUST update the invitation dialog according to the result and display feedback in the current interface language.

#### Scenario: Continue the original conversation after a successful invitation

- **WHEN** the creator submits an invitation from the thread and the server confirms the specified member has access
- **THEN** the invitation dialog closes automatically. The creator stays in the original thread, sees a success message that includes the invited username, and can continue the conversation.

#### Scenario: Correct the username after a failed invitation

- **WHEN** the creator submits a sign-in username that does not belong to this workspace
- **THEN** the dialog stays open with the entered username and shows the reason, allowing the creator to correct the username and submit again.

### Requirement: View the members of the current thread

The workspace MUST show participants the members of the thread they have open, identify its creator, and provide the creator with an invitation action with a leading icon in the same section. The list reflects actual memberships, including members who have yet to post.

#### Scenario: View members and the creator on desktop

- **WHEN** the creator or an invited member opens a thread
- **THEN** the thread members' usernames appear below the top navigation and above the right-hand Task threads list, with the creator clearly identified. Only the creator sees the invite button with a leading icon in the member section.

#### Scenario: Update the member list after an invitation

- **WHEN** the creator successfully invites a colleague to the current thread
- **THEN** participants who already have the thread open see the new member without refreshing. Inviting the same person again leaves a single list entry. Other workspace accounts that have not been invited are absent from the list and cannot read it.

#### Scenario: View members on a narrow screen

- **WHEN** the user opens a thread they can access on a narrow-screen device
- **THEN** the creator and members are available in the current conversation through the Task threads button on phones and directly on wider screens. The creator can invite colleagues from the same member section.

### Requirement: Separate workspace administrator authority from member read-only visibility

Authenticated sessions SHALL expose `admin` alongside `plugin_admin` on `/api/login` and `/api/me`: the provisioned workspace `owner` (`id="owner"`) and any configured `AGENTOS_PLUGIN_ADMIN` account SHALL hold `admin=true`, while only the explicit `AGENTOS_PLUGIN_ADMIN` account holds `plugin_admin=true`. All members SHALL view Agents, Models, MCP Servers, Skills, and Plugins read-only without secret disclosure; mutations require `admin` (or `plugin_admin` for wheel packages).

#### Scenario: Ordinary member inspects platform configuration read-only

- **WHEN** an ordinary workspace member (`admin=false`, `plugin_admin=false`) signs in and opens Agents, Models, MCP Servers, Skills, or Plugins, or submits a direct `POST`, `PUT`, `PATCH`, or `DELETE` request to mutate any of those resources
- **THEN** every read endpoint and view renders the workspace's configured items without exposing API keys, OAuth client secrets, shared tokens, or raw Worker plugin diagnostics, hides creation and edit controls, and rejects every mutation request with HTTP 403 (`access_denied`).

#### Scenario: Provisioned owner retains workspace admin authority while wheel upload stays gated on plugin_admin

- **WHEN** a workspace runs with `AGENTOS_PLUGIN_ADMIN` unset or pointing to another developer account
- **THEN** the provisioned `owner` retains `admin: true` (able to manage Agents, Models, MCP Servers, and Skills) with `plugin_admin: false` (`403` on Python wheel uploads/retries), any account matching `AGENTOS_PLUGIN_ADMIN` receives both `admin: true` and `plugin_admin: true`, and all other members receive `admin: false, plugin_admin: false`.
