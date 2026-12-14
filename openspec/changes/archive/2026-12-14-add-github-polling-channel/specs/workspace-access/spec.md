# workspace-access Specification

## MODIFIED Requirements

### Requirement: Share a thread by invitation

Ordinary tasks and threads MUST be visible only to their creator by default, and only the creator may invite same-workspace accounts. Channel-created repository threads (`channel_threads`) SHALL instead derive non-owner, non-admin member visibility dynamically from `AGENTOS_CHANNEL_MAP` and reject manual invitations (`403`). Lists, details, replies, reruns, usage, and live events use the same visibility rules.

#### Scenario: Invite a colleague to an existing task

- **WHEN** user A has submitted two ordinary workspace tasks and subsequently invites user B to one of their threads, and separately attempts to manually invite user B to a Channel-created repository thread
- **THEN** user B can find the invited ordinary task in their Conductor and task list, read its history, and reply (with duplicate invitations idempotent), while the manual invitation request on the Channel-created thread is rejected with HTTP 403 (`channel_membership_managed`).

#### Scenario: Private tasks and invitation permissions

- **WHEN** an account outside a thread's authorized visibility (uninvited on an ordinary thread, or neither `admin`, thread `owner`, nor currently authorized for that repository in `AGENTOS_CHANNEL_MAP` on a Channel thread) views the task list, opens a known thread link, posts a message, triggers rerun, or subscribes to live updates
- **THEN** that account cannot see the thread's content, status, or usage, or submit messages or reruns to it, and accounts from other workspaces cannot join.

### Requirement: Separate workspace administrator authority from member read-only visibility

Authenticated sessions SHALL expose `admin` alongside `plugin_admin` on `/api/login` and `/api/me` (`owner` and `AGENTOS_PLUGIN_ADMIN` hold `admin=true`; only `AGENTOS_PLUGIN_ADMIN` holds `plugin_admin=true`). All members SHALL view Agents, Models, MCP Servers, Skills, Plugins, and currently YAML-authorized Channels read-only without secret disclosure; mutations require `admin` (or `plugin_admin` for wheel packages).

#### Scenario: Ordinary member inspects platform configuration read-only

- **WHEN** an ordinary workspace member (`admin=false`, `plugin_admin=false`) signs in and opens Agents, Models, MCP Servers, Skills, Plugins, or Channels, or submits a direct `POST`, `PUT`, `PATCH`, or `DELETE` request to mutate any of those resources
- **THEN** every read endpoint and view renders the workspace's configured items (dynamically filtering Channels and Channel-created threads to repositories currently authorized for that member in `AGENTOS_CHANNEL_MAP`) without exposing API keys, OAuth client secrets, shared tokens, Channel PATs, or raw Worker plugin diagnostics, hides creation and edit controls, and rejects every mutation request with HTTP 403 (`access_denied`).

#### Scenario: Provisioned owner retains workspace admin authority while wheel upload stays gated on plugin_admin

- **WHEN** a workspace runs with `AGENTOS_PLUGIN_ADMIN` unset or pointing to another developer account
- **THEN** the provisioned `owner` retains `admin: true` (able to manage Agents, Models, MCP Servers, Skills, and Channels) with `plugin_admin: false` (`403` on Python wheel uploads/retries), any account matching `AGENTOS_PLUGIN_ADMIN` receives both `admin: true` and `plugin_admin: true`, and all other members receive `admin: false, plugin_admin: false`.
