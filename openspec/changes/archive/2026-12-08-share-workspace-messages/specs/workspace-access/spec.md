# Workspace access delta

## MODIFIED Requirements

### Requirement: Sign in and sign out

The platform MUST provide a provisioned account and workspace and allow independently authenticated member accounts in the same workspace. The server protects the workspace web interface, data API and real-time subscriptions using valid sign-in sessions.

#### Scenario: Enter the workspace with the provisioned account

- **WHEN** the user submits valid credentials
- **THEN** the user enters the workspace, sees the provisioned general-purpose Agent and can create an Agent.

#### Scenario: Invalid credentials and a signed-out session

- **WHEN** the user submits incorrect credentials or tries to reopen a protected thread with the original session after signing out
- **THEN** the web interface requires sign-in, and the data API denies requests to read history or submit messages.

#### Scenario: Provision a second independent account

- **WHEN** the administrator adds another member to an existing workspace
- **THEN** each user can sign in independently. Signing out ends real-time updates for that session while the other account continues working. Existing accounts, credentials and task history are preserved.

## ADDED Requirements

### Requirement: Share a thread by invitation

Tasks and threads MUST be visible only to their creator by default, including tasks created before the upgrade. Only the creator may invite accounts from the same workspace. Invited members can read the entire thread and reply. Router, lists, details, usage and real-time notifications use the same visibility rules.

#### Scenario: Invite a colleague to an existing task

- **WHEN** user A has submitted two tasks and subsequently invites user B to one of their threads
- **THEN** user B can find the invited task in their own Router and task list, see user A's published messages and the Agent's history, and reply. Inviting the same user again leaves one task and one membership record.

#### Scenario: Private tasks and invitation permissions

- **WHEN** an uninvited account views the list, opens a known link, sends a reply or subscribes to updates
- **THEN** that account cannot see the thread's content, status or usage, or submit a message to it. Invited members can post, only the creator can add participants, and accounts from other workspaces cannot join.
