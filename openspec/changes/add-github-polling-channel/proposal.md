# Proposal

## Why

The workspace still relies on an interim per-member personal GitHub Sync token (`track_pull_request`, `pr_tracks`, and manual `pr_actions` approval cards) that forces individual users to register personal polling tokens per pull request, cannot watch whole repositories for new Pull Requests or Issues, and lacks identity mapping between GitHub logins and workspace accounts. Replacing personal PR Sync with an administrator-managed **Platform → Channels** system backed by a read-only GitHub polling Channel and a YAML user/repository role map lets teams automatically open access-scoped threads for new PRs and Issues and trigger Agent runs directly from `@mention` comments in GitHub without repeating personal setup or duplicating polling machinery.

## What Changes

- Introduce **Platform → Channels** (`#channels`, `/api/channels`) for workspace-level inbound external event ingestion, starting with a **GitHub Read-Only Polling Channel**:
  - Administrators (`user["admin"]`) create, edit, pause/resume, and delete GitHub Channels with a Fernet-encrypted read-only GitHub PAT (never exposed to browser responses, logs, or receipts), watched `owner/repo` repositories (enforcing at most one Channel per repository within a workspace, `409 channel_repo_in_use`), a configurable trigger handle (such as `@agent`), enabled mention event types (`pr_mention`, `issue_mention`), a default target Agent (`agent_id` for newly created threads, while existing canonical threads retain their pinned Agent and version), and a polling interval.
  - Modifying, pausing, or deleting a Channel invalidates any in-flight poller lease so stale poll responses never commit after configuration changes.
  - Non-administrator members (`admin=false`) inspect `#channels` read-only (`403 access_denied` on `POST`, `PUT`, `DELETE`), seeing only Channels and repositories currently authorized for their username in the YAML repository map.
- Add a local YAML identity and repository-role configuration (`AGENTOS_CHANNEL_MAP`, defaulting to `./channel-map.yaml`):
  - Maps workspace `username` accounts (such as `owner`, `gb1`, `gb2`) to GitHub logins (`users` / `user_map`) so future SSO migration shares the same identity boundary.
  - Maps each `owner/repo` (`repositories`) to per-repository role lists (`developers`, `testers`, `reviewers`, and optional `members`, such as `gb1` and `gb2`).
- Implement repository-level incremental GitHub polling in the Worker (`GET` only; the Channel subsystem never posts assistant replies back to GitHub, while business tool execution inside a run remains governed by the bound Agent version's selected tools and MCP credentials):
  - **Automatic thread creation on new PRs and Issues**: Discovering a newly opened PR or Issue (`created_at >= baseline_ts`) in a watched repository creates one canonical AgentOS thread per `(ws, provider, repo, number)` containing an initial external summary card (title, body, author login, and HTML link) without consuming model tokens unless the initial body contains the `@trigger` handle from a mapped workspace user.
  - **Creator-owned, dynamically enforced repository thread visibility**: The thread `owner` is the workspace user mapped to the PR/Issue's GitHub creator (falling back to workspace `owner` when the GitHub creator is unmapped). Channel threads disable ad-hoc manual member invitations (`POST /api/threads/{thread}/members`) and evaluate access dynamically against `{workspace admins} ∪ {thread owner} ∪ {current valid YAML repository members}` across task lists, thread reads, replies, reruns, and live WebSocket updates—so removing a member from `channel-map.yaml` or breaking YAML syntax immediately revokes their access to historical Channel threads, and restoring the YAML immediately restores access.
  - **Sequential `@trigger` task dispatch for mapped users without deadlocks**: When an enabled PR comment (general or inline diff review comment) or Issue comment contains the Channel's `@trigger` handle—including on a pre-existing PR or Issue (`created_at < baseline_ts`) whose canonical thread is lazily initialized on first new mention without firing on its old body—and the comment's GitHub author maps in YAML to a provisioned workspace user, the Worker appends the external comment and dispatches a run attributed to that mapped workspace user:
    - If the canonical thread currently has active or pending work (`queued`, `running`, `waiting`, or `awaiting_children`), incoming `@trigger` dispatches queue sequentially in `channel_events` and promote one by one only when the thread is idle (preventing `ask_user` reply absorption into `state='included'`).
    - If an out-of-repository mapped user triggers a run whose Agent invokes a personal-level MCP tool lacking credentials, the Worker fails that call cleanly without creating an unresolvable `mcp_waits` deadlock.
    - Comments from unmapped external GitHub logins never trigger Agent runs.
- **BREAKING**: Retire and remove the interim personal PR Sync subsystem (`track_pull_request` built-in model tool / `track_pr` callback, `src/agentos/pr_tracking.py`, `src/agentos/pr_actions.py`, `GET/PUT/DELETE /api/connections/github/sync`, `POST /api/pr-tracking/{track}/takeover`, `POST /api/pr-actions/{message}`, and **Personal Sync Credentials** in `#settings`), failing any unfinished pre-upgrade `pr_approval_runs` cleanly during database migration (`retired_pr_approval`).

## Capabilities

### New Capabilities

- `event-channels`: Administrator-configured inbound read-only GitHub polling Channels, YAML workspace-to-GitHub user and per-repository role mapping (`AGENTOS_CHANNEL_MAP`), dynamic repository-scoped canonical PR/Issue thread visibility, and sequential deadlock-free mapped-author `@mention` task dispatch.

### Modified Capabilities

- `http-mcp-connections`: Retire the four interim personal PR Sync and external PR approval-card requirements (`Configure credentials by purpose`, `Poll a tracked pull request into its thread`, `Recover a paused tracking task`, `Approve work requested by an external comment`) and align shared `workspace_bearer` MCP execution, `#settings` personal MCP credentials, and external GitHub thread message badges with inbound Channel ingestion.
- `workspace-access`: Extend administrator governance (`admin`) to `Channels`, define dynamic YAML repository authorization (and disabled manual invitations) for Channel-created threads as a deliberate exception to general thread invitations, and keep creator/admin access intact.
- `workspace-branding`: Add **Channels** (`#channels`) to the **Platform** sidebar navigation group and remove the retired interim GitHub Sync polling section from **Personal Settings** (`#settings`).

## Impact

- **Backend (`src/agentos/`)**: Extracts `crypto.py`, adds `channels.py` and `channel_api.py`, removes `pr_tracking.py`, `pr_actions.py`, and the built-in `track_pull_request` graph tool, adds 4 compact Channel tables and legacy `pr_approval_runs` migration cleanup in `schema.sql` and `Store._migrate`, enforces dynamic YAML membership on `channel_threads` in `store.py` and non-member `mcp_connection_required` guard in `deep_execution.py`, and replaces `GitHubPoller` in `main.py` with `ChannelPoller`.
- **Frontend (`src/agentos/static/`)**: Adds `#channels` UI (`channels.js`), updates **Platform** sidebar navigation in `index.html` and `workspace.js`, hides manual invite controls on Channel threads, removes legacy `trackingCards`, `reviewCard`, and `personalSyncSection` from `mcp.js` and `workspace.js`, updates `strings.js` (English and Simplified Chinese), and refreshes `?v=` cache-busting asset hashes.
- **Tests & Docs (`tests/`, `README.md`)**: Replaces `test_pr_tracking.py` with `test_channels.py`, updates `test_worker_plugins.py` (removing `track_pull_request` from built-in tool assertions), `test_mcp_connections.py`, `test_slim_review_regressions.py`, `mcp_fixture.py`, `acceptance_ui.py`, and `README.md`.
