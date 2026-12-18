# workspace-access Specification

## MODIFIED Requirements

### Requirement: Share a thread by invitation

Ordinary tasks and threads MUST be visible only to their creator by default, and only the creator may invite same-workspace accounts. Channel-created repository threads (`channel_threads`) SHALL instead derive non-owner, non-admin member visibility dynamically from `AGENTOS_CHANNEL_MAP` and reject manual invitations (`403`). Lists, details, execution traces, replies, reruns, usage, and live events (including live streaming trace frames) use the same visibility rules.

#### Scenario: Invite a colleague to an existing task

- **WHEN** user A has submitted two ordinary workspace tasks and subsequently invites user B to one of their threads, and separately attempts to manually invite user B to a Channel-created repository thread
- **THEN** user B can find the invited ordinary task in their Conductor and task list, read its history and per-turn execution traces (`GET /api/threads/{thread}/traces` and live streaming trace updates), and reply (with duplicate invitations idempotent), while the manual invitation request on the Channel-created thread is rejected with HTTP 403 (`channel_membership_managed`).

#### Scenario: Private tasks and invitation permissions

- **WHEN** an account outside a thread's authorized visibility (uninvited on an ordinary thread—including an uninvited same-workspace administrator or another workspace's administrator—signed out while live frames are queued, or neither `admin`, thread `owner`, nor currently authorized for that repository in `AGENTOS_CHANNEL_MAP` on a Channel thread) views the task list, opens a known thread link, requests `GET /api/threads/{thread}/traces`, inspects `GET /api/observability`, posts a message, triggers rerun, or subscribes to live updates
- **THEN** that account cannot see the thread's content, private `active_run` identifier (on `GET /api/observability`, only summary Worker state and `has_active_run` appear until an administrator holds access to that same-workspace thread), execution traces, live streaming reasoning chunks (with any queued frames purged immediately upon sign-out or repository revocation), status, or usage, or submit messages or reruns to it, and accounts from other workspaces cannot join.

### Requirement: Separate workspace administrator authority from member read-only visibility

Sessions SHALL expose `admin` and `plugin_admin` on `/api/login` and `/api/me` (`owner` and `AGENTOS_PLUGIN_ADMIN` hold `admin=true`; only `AGENTOS_PLUGIN_ADMIN` holds `plugin_admin=true`). All members SHALL view Observability, Agents, Models, MCP Servers, Skills, Plugins, and YAML-authorized Channels read-only without secret or private-run disclosure; mutations require `admin` (`plugin_admin` for wheels), and `GET /metrics` requires `AGENTOS_METRICS_TOKEN` or an `admin` session.

#### Scenario: Ordinary member inspects platform configuration read-only

- **WHEN** an ordinary workspace member (`admin=false`, `plugin_admin=false`) signs in and opens Observability, Agents, Models, MCP Servers, Skills, Plugins, or Channels, requests `GET /metrics` without a valid `AGENTOS_METRICS_TOKEN`, or submits a direct `POST`, `PUT`, `PATCH`, or `DELETE` request to mutate any platform resource
- **THEN** every read endpoint and view renders the workspace's configured items and live operational gauges (dynamically filtering Channels, Channel-created threads, and Observability Channel rows to repositories currently authorized for that member in `AGENTOS_CHANNEL_MAP`, reporting only Worker summary state and `has_active_run` without exposing unshared private `active_run` IDs, task titles, or credentials), hides creation and edit controls, and rejects `GET /metrics` and every mutation request with HTTP 403 (`access_denied`; unauthenticated or invalid bearer requests to `GET /metrics` return HTTP 401).

#### Scenario: Provisioned owner retains workspace admin authority while wheel upload stays gated on plugin_admin

- **WHEN** a workspace runs with `AGENTOS_PLUGIN_ADMIN` unset or pointing to another developer account, or an external scraper calls `GET /metrics` with `Authorization: Bearer <AGENTOS_METRICS_TOKEN>`
- **THEN** the provisioned `owner` retains `admin: true` (able to manage Agents, Models, MCP Servers, Skills, and Channels, view `active_run` IDs on Observability only for same-workspace tasks the administrator is authorized to access, and read `GET /metrics` via session) with `plugin_admin: false` (`403` on Python wheel uploads/retries), any account matching `AGENTOS_PLUGIN_ADMIN` receives both `admin: true` and `plugin_admin: true`, external scrapers presenting a matching non-empty `AGENTOS_METRICS_TOKEN` receive `200` on `GET /metrics` without a browser session, and all other members receive `admin: false, plugin_admin: false`.
