# workspace-access Specification

## ADDED Requirements

### Requirement: Separate workspace administrator authority from member read-only visibility

Authenticated sessions SHALL expose `admin` alongside `plugin_admin` on `/api/login` and `/api/me`: the provisioned workspace `owner` (`id="owner"`) and any configured `AGENTOS_PLUGIN_ADMIN` account SHALL hold `admin=true`, while only the explicit `AGENTOS_PLUGIN_ADMIN` account holds `plugin_admin=true`. All members SHALL view Agents, Models, MCP Servers, Skills, and Plugins read-only without secret disclosure; mutations require `admin` (or `plugin_admin` for wheel packages).

#### Scenario: Ordinary member inspects platform configuration read-only

- **WHEN** an ordinary workspace member (`admin=false`, `plugin_admin=false`) signs in and opens Agents, Models, MCP Servers, Skills, or Plugins, or submits a direct `POST`, `PUT`, `PATCH`, or `DELETE` request to mutate any of those resources
- **THEN** every read endpoint and view renders the workspace's configured items without exposing API keys, OAuth client secrets, shared tokens, or raw Worker plugin diagnostics, hides creation and edit controls, and rejects every mutation request with HTTP 403 (`access_denied`).

#### Scenario: Provisioned owner retains workspace admin authority while wheel upload stays gated on plugin_admin

- **WHEN** a workspace runs with `AGENTOS_PLUGIN_ADMIN` unset or pointing to another developer account
- **THEN** the provisioned `owner` retains `admin: true` (able to manage Agents, Models, MCP Servers, and Skills) with `plugin_admin: false` (`403` on Python wheel uploads/retries), any account matching `AGENTOS_PLUGIN_ADMIN` receives both `admin: true` and `plugin_admin: true`, and all other members receive `admin: false, plugin_admin: false`.

## MODIFIED Requirements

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
