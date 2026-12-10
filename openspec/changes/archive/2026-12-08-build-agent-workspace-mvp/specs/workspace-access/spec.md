# Single-user workspace

## Purpose

Users sign in to their own Agent workspace and can resume the same work across sign-in sessions. The server identifies who initiated a task, which workspace owns its data and which operations are permitted.

## ADDED Requirements

### Requirement: Sign in and sign out

The platform MUST provide one provisioned account and one workspace and protect the workspace web interface and data API with a valid sign-in session.

#### Scenario: Enter the workspace with the provisioned account

- **WHEN** the user submits valid credentials
- **THEN** the user enters the workspace, sees the provisioned general-purpose Agent and can create an Agent.

#### Scenario: Invalid credentials and a signed-out session

- **WHEN** the user submits incorrect credentials or tries to reopen a protected thread with the original session after signing out
- **THEN** the web interface requires sign-in, and the data API denies requests to read history or submit messages.

### Requirement: Workspace ownership and continuity across sessions

The platform MUST derive the user and workspace from the authenticated session and persist the ownership or initiator relationships for Agents, Router sessions, threads and tasks.

#### Scenario: Resume the original task after signing in again

- **WHEN** the user creates an Agent, assigns a task, receives a question, signs out, and signs in to the same account in another browser
- **THEN** the user can find the same Agent, task and history, open the original thread and answer the original question.

#### Scenario: A request specifies a different workspace

- **WHEN** the client supplies a workspace that does not match the authenticated session or requests a resource outside that workspace
- **THEN** the server rejects the operation and does not create a run under the identity specified by the client.
