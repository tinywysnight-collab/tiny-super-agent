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

Ordinary tasks and threads MUST be visible only to their creator by default, and only the creator may invite same-workspace accounts. Channel-created repository threads (`channel_threads`) SHALL instead derive non-owner, non-admin member visibility dynamically from `AGENTOS_CHANNEL_MAP` and reject manual invitations (`403`). Lists, details, execution traces, replies, reruns, usage, and live events (including live streaming trace frames) use the same visibility rules.

#### Scenario: Invite a colleague to an existing task

- **WHEN** user A has submitted two ordinary workspace tasks and subsequently invites user B to one of their threads, and separately attempts to manually invite user B to a Channel-created repository thread
- **THEN** user B can find the invited ordinary task in their Conductor and task list, read its history and per-turn execution traces (`GET /api/threads/{thread}/traces` and live streaming trace updates), and reply (with duplicate invitations idempotent), while the manual invitation request on the Channel-created thread is rejected with HTTP 403 (`channel_membership_managed`).

#### Scenario: Private tasks and invitation permissions

- **WHEN** an account outside a thread's authorized visibility (uninvited on an ordinary thread—including an uninvited same-workspace administrator or another workspace's administrator—signed out while live frames are queued, or neither `admin`, thread `owner`, nor currently authorized for that repository in `AGENTOS_CHANNEL_MAP` on a Channel thread) views the task list, opens a known thread link, requests `GET /api/threads/{thread}/traces`, inspects `GET /api/observability`, posts a message, triggers rerun, or subscribes to live updates
- **THEN** that account cannot see the thread's content, private `active_run` identifier (on `GET /api/observability`, only summary Worker state and `has_active_run` appear until an administrator holds access to that same-workspace thread), execution traces, live streaming reasoning chunks (with any queued frames purged immediately upon sign-out or repository revocation), status, or usage, or submit messages or reruns to it, and accounts from other workspaces cannot join.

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

Sessions SHALL expose `admin` and `plugin_admin` on `/api/login` and `/api/me` (`owner` and `AGENTOS_PLUGIN_ADMIN` hold `admin=true`; only `AGENTOS_PLUGIN_ADMIN` holds `plugin_admin=true`). All members SHALL view Observability, Agents, Models, MCP Servers, Skills, Plugins, and YAML-authorized Channels read-only without secret or private-run disclosure; mutations require `admin` (`plugin_admin` for wheels), and `GET /metrics` requires `AGENTOS_METRICS_TOKEN` or an `admin` session.

#### Scenario: Ordinary member inspects platform configuration read-only

- **WHEN** an ordinary workspace member (`admin=false`, `plugin_admin=false`) signs in and opens Observability, Agents, Models, MCP Servers, Skills, Plugins, or Channels, requests `GET /metrics` without a valid `AGENTOS_METRICS_TOKEN`, or submits a direct `POST`, `PUT`, `PATCH`, or `DELETE` request to mutate any platform resource
- **THEN** every read endpoint and view renders the workspace's configured items and live operational gauges (dynamically filtering Channels, Channel-created threads, and Observability Channel rows to repositories currently authorized for that member in `AGENTOS_CHANNEL_MAP`, reporting only Worker summary state and `has_active_run` without exposing unshared private `active_run` IDs, task titles, or credentials), hides creation and edit controls, and rejects `GET /metrics` and every mutation request with HTTP 403 (`access_denied`; unauthenticated or invalid bearer requests to `GET /metrics` return HTTP 401).

#### Scenario: Provisioned owner retains workspace admin authority while wheel upload stays gated on plugin_admin

- **WHEN** a workspace runs with `AGENTOS_PLUGIN_ADMIN` unset or pointing to another developer account, or an external scraper calls `GET /metrics` with `Authorization: Bearer <AGENTOS_METRICS_TOKEN>`
- **THEN** the provisioned `owner` retains `admin: true` (able to manage Agents, Models, MCP Servers, Skills, and Channels, view `active_run` IDs on Observability only for same-workspace tasks the administrator is authorized to access, and read `GET /metrics` via session) with `plugin_admin: false` (`403` on Python wheel uploads/retries), any account matching `AGENTOS_PLUGIN_ADMIN` receives both `admin: true` and `plugin_admin: true`, external scrapers presenting a matching non-empty `AGENTOS_METRICS_TOKEN` receive `200` on `GET /metrics` without a browser session, and all other members receive `admin: false, plugin_admin: false`.

### Requirement: Bound sign-in verification concurrency and rate-limit failed logins

The API SHALL bound concurrent password-hashing verifications on `POST /api/login` so burst requests cannot exhaust server memory, and SHALL enforce sliding-window rate limits per client address and username on repeated failed sign-in attempts, rejecting throttled requests with HTTP 429 (`login_rate_limited`) and a `Retry-After` header before running password verification.

#### Scenario: Throttle repeated failed sign-in bursts without exhausting API memory

- **WHEN** an unauthenticated client submits repeated invalid password attempts for an existing or nonexistent username within a one-minute window or floods `POST /api/login` with concurrent requests exceeding the verification concurrency bound
- **THEN** initial invalid attempts return HTTP 401 without revealing whether the account exists, excess failed or burst requests return HTTP 429 (`login_rate_limited`) with a positive `Retry-After` header before allocating `scrypt` memory, and an authorized account from an unthrottled client continues to sign in normally once verification capacity is free.

### Requirement: Enforce cross-replica login throttling, strict proxy trust, and browser security headers

In HTTPS and deployed modes the API SHALL reject wildcard `*` and `/0` entries in `FORWARDED_ALLOW_IPS`, persist wall-clock UTC timestamps in PostgreSQL per-client and per-(client, account) login throttles without global unauthenticated account lockout DoS, and emit `Content-Security-Policy` (`connect-src 'self'; frame-ancestors 'none'`), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, and HTTPS `Strict-Transport-Security`.

#### Scenario: Coordinate account lockouts across API instances and emit framing protections

- **WHEN** an attacker distributes repeated invalid password attempts from a client address across API replicas on nodes with different OS uptimes, rotates failures across unrelated source IPs while `owner` signs in from a clean IP, sends spoofed `X-Forwarded-For` headers under `FORWARDED_ALLOW_IPS="*"`, or loads `/` over HTTPS
- **THEN** wildcard proxy trust is ignored at both Uvicorn and API layers, cross-replica PostgreSQL throttles evaluate UTC wall-clock windows accurately regardless of node boot uptime, clean IPs signing in as `owner` are not locked out by third-party IPs, and HTTPS responses include `Strict-Transport-Security` alongside tightened CSP (`connect-src 'self'`), `X-Frame-Options: DENY`, and `nosniff`.
