# Design

## Context

Following the `slim-native-deep-agent` archive, the runtime is lean, but the web UI and management APIs still reflect incremental prototype growth:
- Sidebar navigation is an ungrouped flat list that conditionally hides `models` and `plugins` from non-admins while exposing `agents`, `connections`, and `skills` side-by-side with `router` and `tasks`.
- Any member can create, overwrite, or rename shared workspace Agents (`POST/PUT/PATCH /api/agents`), while ordinary members cannot view configured Models (`#models` redirects away) or Plugins (`GET /api/plugins` returns `403`).
- `AGENTOS_PLUGIN_ADMIN` defaults to `""`, so in deployments that omit `AGENTOS_PLUGIN_ADMIN`, even the provisioned `owner` account has `plugin_admin=False`.
- MCP servers (`mcp_servers.auth`) only support `anonymous`, personal `bearer`, and personal `oauth`, forcing every member to enter a personal PAT even for shared team MCP servers, and `#connections` mixes admin server registration with per-user token forms and GitHub Sync polling settings.

See `proposal.md` for motivation and capability scope.

## Goals / Non-Goals

**Goals:**
- Establish a uniform governance model across all workspace configuration resources (**Agents**, **Models**, **MCP Servers**, **Skills**, **Plugins**, and upcoming **Channels**): every authenticated member can inspect configurations read-only (with zero secret or raw Worker diagnostic exposure), while only administrators can mutate them (`admin` for workspace configuration; `plugin_admin` for executable Python wheels).
- Keep `owner` always functional as workspace `admin` out of the box (`admin = is_owner or plugin_admin`) without stripping `owner`'s workspace administration rights when `AGENTOS_PLUGIN_ADMIN` designates a developer account for Python wheel uploads.
- Support general-purpose system-level shared bearer MCP servers (`auth="workspace_bearer"`, `credential_scope="system"`) alongside personal-level (`bearer`, `oauth`, `credential_scope="personal"`) with **zero new database tables**, distinct fatal auth error codes, write-transaction URL/config validation against stale credential forms, lightweight soft-deletion (`deleted=1`) preserving historical receipt names, and manual skip recovery for open authorization waits.
- Group sidebar navigation into **Workspace**, **Platform**, and **Personal** sections, move personal preferences, personal-level MCP credentials, and personal Sync polling settings into **Personal Settings** (`#settings`), and route OAuth callbacks back to `#settings` or `#thread/<id>`.

**Non-Goals:**
- Multi-role RBAC hierarchies or custom per-Agent ACLs beyond workspace administrator (`admin` / `plugin_admin`) vs workspace member.
- Hard-locking `workspace_bearer` to `annotations.readOnlyHint: true` tools at the engine level (`readOnlyHint` is optional in MCP and omitted by many real-world servers).
- Channel event polling and the standalone read-only GitHub Review MCP server (scheduled directly after this change as Step 2 and Step 3).

## Decisions

### 1. Clean Two-Flag Permission Rule: `admin` vs `plugin_admin` (`api.py`, `model_connections.py`, `skills.py`, `mcp_api.py`, `plugin_api.py`)

**Choice:** Compute both booleans in `create_app`'s `permissions(user)` helper and return both on `/api/login` and `/api/me`:
- `plugin_admin`: `bool(administrator) and user["ws"] == "workspace" and user["username"] == administrator` (unchanged—uploading executable `.whl` code requires explicit `AGENTOS_PLUGIN_ADMIN` opt-in).
- `admin`: `(user["ws"] == "workspace" and user["id"] == "owner") or user["plugin_admin"]`.
- **Authorization matrix:**
  - Read endpoints (`GET /api/agents`, `GET /api/models`, `GET /api/model-connections`, `GET /api/tools`, `GET /api/mcp/servers`, `GET /api/skills`, `GET /api/plugins`): require `Depends(auth)`. On `GET /api/plugins`, `plugin_admin` receives full `rollouts.list()` (including unpublished/failed rollouts and per-Worker `workers` diagnostics); non-`plugin_admin` viewers in `"workspace"` receive sanitized summaries of `published == 1` releases only (`digest`, `name`, `version`, `state`, `ready`, `total`, `tools`, omitting `workers` and unpublished failures; non-`"workspace"` tenants receive `[]`).
  - Workspace configuration write endpoints (`POST/PUT/PATCH /api/agents*` in `api.py`, `POST/PUT /api/model-connections*` in `model_connections.py`, `POST/PUT/DELETE /api/mcp/servers*` and `POST /api/mcp/servers/{id}/refresh` in `mcp_api.py`, `POST /api/skills/preview|publish` in `skills.py`): check `user["admin"]` (`403 access_denied` otherwise).
  - Executable wheel upload & retry (`POST /api/plugins`, `POST /api/plugins/{digest}/retry/{worker_id}` in `plugin_api.py`): check `user["plugin_admin"]` (`403 access_denied` otherwise).

### 2. Zero-Table System-Level MCP (`workspace_bearer`), Concurrency-Safe Edits, Soft Deletion, and Manual Wait Skip (`schema.sql`, `store.py`, `mcp_connections.py`, `mcp_api.py`, `mcp_oauth.py`, `deep_execution.py`)

**Choice:**
- **Schema Migration Order (`schema.sql` & `Store._migrate`):**
  - Keep `schema.sql` safe for `executescript` on pre-migration databases (do not reference new columns in `schema.sql` top-level `CREATE INDEX` before `_migrate` runs), and use explicit column names on all `INSERT INTO mcp_servers(...)` statements across code and tests.
  - In `Store._migrate` (with foreign-key table rebuild when `mcp_servers` still carries the legacy table-wide `UNIQUE(ws,name)` or lacks `deleted`), rebuild `mcp_servers` once to add `shared_secret BLOB`, `shared_revision TEXT`, and `deleted INTEGER NOT NULL DEFAULT 0` without inline `UNIQUE(ws,name)`, create `CREATE UNIQUE INDEX IF NOT EXISTS mcp_servers_active_name ON mcp_servers(ws, name) WHERE deleted = 0`, and add `invalidated INTEGER NOT NULL DEFAULT 0` to `mcp_waits`. Zero new tables are created.
- **`credential_scope` vs OAuth `scope`:**
  - Keep `scope` exclusively for OAuth authorization scopes (`Registration.scope` / `mcp_oauth_settings.scope`).
  - Expose `credential_scope: "system" | "personal"` (`"system"` for `anonymous` and `workspace_bearer`; `"personal"` for `bearer` and `oauth`), plus `has_shared_token: bool` / `has_client_secret: bool`. For `admin` viewers, `list_servers` also returns non-secret OAuth configuration (`client_id`, `callback`, `issuer`, `scope`, `has_client_secret`) so display-name edits preserve OAuth `scope`.
- **General-Purpose `workspace_bearer` Execution, PR Publication Identity, and Distinct Error Codes:**
  - Any tool enabled on the Agent (`entry["id"] in run["tools"] and entry["active"]`) can run on a `workspace_bearer` server during ordinary runs, thread-only PR reviews, and the read steps (`read_pr`, `read_diff`, `pull_request_read`) of an approved PR publication run.
  - Check publication identity only at the actual external PR comment publication step (`mcp_connections.py` where `scope := run.get("approval_scope")` is non-`None` and `entry["name"] in {"add_issue_comment", "post_comment"}`): first check `if scope is not None` (avoiding `None` attribute errors on ordinary tasks where `run["approval_scope"]` is `None`), and if `srv["auth"] == "workspace_bearer"`, raise `Problem(403, "mcp_personal_execution_required", definite=True)` so external PR comment publication uses the approver's personal Execution connection while shared read steps in the same run succeed.
  - Missing or undecryptable (`InvalidToken`) `shared_secret` raises `Problem(503, "mcp_shared_credential_invalid", definite=True)`. Upstream HTTP `401` on `workspace_bearer` translates to `Problem(502, "mcp_shared_auth_failed", definite=True)` without deleting `srv["shared_secret"]` and without calling `invalidate(...)`.
  - In `deep_execution.py`, `mcp_shared_credential_invalid`, `mcp_shared_auth_failed`, and `mcp_personal_execution_required` raise `BusinessToolError(code)` directly (recording the failed `tool_calls` receipt and releasing any write reservation) so the run fails cleanly with a localized administrator-action message (`strings.js`) instead of entering a personal `interrupt(...)` / `mcp_waits` deadlock.
  - Use `pool_member = "__workspace__"` for `anonymous` and `workspace_bearer` in `invoke` so `RunSessions` pools one session per run keyed by `shared_revision`.
- **Write-Transaction Stale-Config Checks & Credential Cleanup (`PUT /api/mcp/servers/{id}`, `/credential`, `/refresh`, OAuth `complete`):**
  - On `PUT /api/mcp/servers/{id}`:
    - Do not carry over `shared_secret` when `url` changes (`422` if `workspace_bearer` omits `shared_token` on URL change or switches into `workspace_bearer` without `shared_token`), and do not carry over `client_secret` when `url`, `client_id`, or `issuer` changes unless a new `client_secret` is supplied.
    - Display-name-only edits or same-URL `shared_token` rotations preserve active tool catalogs, personal credentials, open waits, and OAuth `scope`.
    - When `url`, `auth`, or OAuth client settings (`client_id`, `callback`, `issuer`, `scope`, `client_secret`) change, delete `mcp_credentials` (cascading `mcp_accounts`), `mcp_consents`, and `mcp_view_choices`, and mark `UPDATE mcp_waits SET invalidated=1 WHERE server=?` in the same transaction; when `url` or `auth` changes, also set `UPDATE mcp_tools SET active=0 WHERE server=?`, clear `mcp_server_guidance`, and bump `mcp_catalog_revision`.
  - **Preventing late submissions from saving endpoint A's credentials or catalog onto endpoint B:**
    - `PersonalToken` (`PUT /api/mcp/servers/{id}/credential`) accepts `url: str | None = None` (always sent by the Personal Settings and thread `.mcp-credential` forms from `data-server-url`). Inside the SQLite write transaction, verify `NOT srv["deleted"]`, `srv["auth"] == "bearer"`, and (when `body.url` is provided) `mcp.endpoint(body.url) == srv["url"]`, raising `Problem(409, "mcp_server_changed")` if the server's URL or auth changed after the member opened the form.
    - `POST /api/mcp/servers/{id}/refresh` and `mcp_oauth.complete` verify inside their commit transaction that the server is still `NOT deleted` and its `(url, auth, client_id)` still match the snapshot read before network I/O (`409 mcp_server_changed` otherwise), preventing an in-flight discovery or OAuth exchange for endpoint A from reactivating tools or storing tokens after an edit to endpoint B.
- **Soft Deletion & Manual Skip Entry for Open Authorization Waits (`DELETE /api/mcp/servers/{id}`, `Store.thread`, `/view`):**
  - `DELETE /api/mcp/servers/{id}` sets `deleted=1, shared_secret=NULL, shared_revision=NULL, client_secret=NULL`, `UPDATE mcp_tools SET active=0 WHERE server=?`, `UPDATE mcp_waits SET invalidated=1 WHERE server=?`, clears `mcp_server_guidance`, `mcp_credentials`, `mcp_consents`, and `mcp_view_choices`, and bumps `mcp_catalog_revision`—**without** auto-enqueueing messages on behalf of members.
  - Retain `mcp_servers`, `mcp_tools`, and `mcp_waits` rows so historical `tool_calls` keep `server_name` and `remote_name` (`store.py:1871`) and third-party replies remain blocked (`403 personal_authorization_required`).
  - In `Store.thread`, `mcp_servers` lists active personal servers (`NOT s.deleted AND tool.active AND s.auth IN ('bearer','oauth')`) **plus** any server with an active `mcp_waits` question (`w.question IN active_qids`) for the viewing `user["id"]` on that task, attaching `skip_only: True` whenever `w.invalidated` or `s.deleted` or `s.auth not in ('bearer', 'oauth')`.
  - When `s.skip_only` is true, `threadConnections` (`mcp.js`) hides Connect/Resume/Token inputs and renders only the `"View conversation only"` (`data-mcp-action="view"`) manual skip button for the original requester. `POST /api/mcp/servers/{id}/view` (when `body.question` is supplied) looks up the server in the workspace even if `deleted=1` and allows only the matching `mcp_waits.member` to decline the stale wait and continue the thread conversation, while `/resume` and `/authorize` reject `invalidated=1` or `deleted=1` waits (`409` / `404`).

### 3. Grouped Sidebar, Read-Only Platform Views, Personal Settings (`#settings`), and OAuth Callback Return (`static/`)

**Choice:**
- **Grouped Sidebar (`workspace.js`, `workspace.css`, `strings.js`):** Render three labeled `<div class="nav-group">` sections in `#workspace-menu` for every signed-in user in English and Simplified Chinese:
  1. **Workspace**: Conductor (`#router`), Tasks (`#tasks`), Agents (`#agents`)
  2. **Platform**: Models (`#models`), MCP Servers (`#connections`), Skills (`#skills`), Plugins (`#plugins`)
  3. **Personal**: Personal Settings (`#settings`)
- **Read-Only vs Editable Platform Views:**
  - **Agents (`#agents`, `#agent/<id>`)**: Hide `#new-agent` and `#edit/<id>` unless `user.admin`; redirect `#new` and `#edit/<id>` to `#agents` if `!user.admin`. Keep `#start-agent` available to everyone.
  - **Models (`models.js`)**: Render collapsible edit forms and `+ Add model` when `user.admin` is true; render read-only summary cards when `user.admin` is false.
  - **MCP Servers (`mcp.js`)**: Render the workspace MCP catalog (`credential_scope` badge, auth mode, URL, readiness, active tool count), exposing `Add server`, `Edit`, `Delete`, and `Discover tools` only when `user.admin` is true, and moving personal credential forms and `pollingSettings` to `#settings`.
  - **Skills (`skills.js`)**: Gate upload/preview/publish on `user.admin`.
  - **Plugins (`workspace.js`)**: Gate `#upload-wheel`, per-Worker `workers` list, diagnostics, and retry buttons on `user.plugin_admin`; render standalone read-only release summary cards (without accessing `release.workers`) when `user.plugin_admin` is false.
- **Personal Settings (`#settings`), Account Menu, and OAuth Return (`mcp-callback.js`):**
  - Bottom account menu tiers: Language selector, **Personal Settings** (`#settings`), and Sign out.
  - `#settings` renders **Account & Preferences**, **Personal MCP Connections** (`credential_scope === "personal"` servers, with `data-server-url` on bearer forms), and **Personal Sync Credentials** (`pollingSettings`).
  - Store `mcp_oauth_return` in `sessionStorage` when starting OAuth (`/#thread/<id>` from a thread, `/#settings` from Personal Settings) so `mcp-callback.js` returns to `/#thread/<id>` or `/#settings` on both completion and cancel/error.

## Risks / Trade-offs

- **[Risk] Late form submission or in-flight discovery/OAuth after an admin edits an MCP server's URL in the same auth mode** → **Mitigation:** Compare the form's `url` (and discovery/OAuth snapshot `(url, auth, client_id)`) inside the SQLite write transaction and reject stale submissions with `409 mcp_server_changed`.
- **[Risk] Pre-existing SQLite databases failing `schema.sql` index creation before `_migrate` runs** → **Mitigation:** Rebuild `mcp_servers` and create the partial unique index `WHERE deleted = 0` inside `Store._migrate`, and use explicit column lists on all `INSERT INTO mcp_servers` statements.

## Migration Plan

1. `Store._migrate` rebuilds legacy `mcp_servers` tables under `PRAGMA foreign_keys=OFF` to drop table-wide `UNIQUE(ws,name)`, add `shared_secret BLOB`, `shared_revision TEXT`, and `deleted INTEGER NOT NULL DEFAULT 0`, create `mcp_servers_active_name ON mcp_servers(ws, name) WHERE deleted = 0`, and add `invalidated INTEGER NOT NULL DEFAULT 0` to `mcp_waits`.
2. Existing `anonymous`, `bearer`, and `oauth` servers and historical receipts remain intact across repeated initializations.
3. Refresh static asset `?v=<sha256[:12]>` cache-busting query strings in `index.html`, `mcp_api.py`, and `workspace.js`.
