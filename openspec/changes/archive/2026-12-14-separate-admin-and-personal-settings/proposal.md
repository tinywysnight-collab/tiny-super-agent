# Proposal

## Why

The current workspace mixes daily conversation views, platform infrastructure administration, and per-user credential forms into a single flat sidebar, while lacking system-level shared MCP credentials (forcing every member to configure personal tokens repeatedly) and allowing non-administrators to mutate shared Agent definitions while hiding read-only Model and Plugin visibility from them. Separating workspace conversations, read-only-for-members / admin-editable platform configuration, and a dedicated Personal Settings page makes governance transparent and daily usage clean while enabling zero-setup system-level shared MCP servers.

## What Changes

- **BREAKING**: Restrict Agent creation, editing, and renaming (`POST /api/agents`, `PUT /api/agents/{agent}`, `PATCH /api/agents/{agent}`) to workspace administrators (`admin`, returning HTTP `403 access_denied` for ordinary members), while keeping `GET /api/agents`, Agent detail inspection, and starting/continuing conversations available to all authenticated workspace members.
- Define workspace administrator (`admin` on `/api/login` and `/api/me`) cleanly without locking out the workspace owner:
  - `plugin_admin` remains strictly gated on explicit `AGENTOS_PLUGIN_ADMIN` (`username == AGENTOS_PLUGIN_ADMIN` in `"workspace"`), guarding executable Python wheel code uploads, per-Worker diagnostics, and retries.
  - `admin` is `true` for the provisioned workspace `owner` (`id == "owner"`) **and** for any configured `plugin_admin` account (`admin = is_owner or plugin_admin`), governing Agents, Models, MCP Servers, Skills, and upcoming Channels.
- Make all Platform configuration views (**Models**, **MCP Servers**, **Skills**, and **Plugins**) visible to all authenticated workspace members in read-only mode (never exposing API keys, OAuth client secrets, shared tokens, unpublished wheel failures, or raw Worker plugin diagnostics), while showing and permitting mutation controls only to administrators (`admin` for Agents/Models/MCP/Skills; `plugin_admin` for Python wheel uploads and retries).
- Introduce **system-level** vs **personal-level** MCP authentication via `credential_scope` (`"system"` vs `"personal"`, keeping `scope` exclusively for OAuth authorization scopes):
  - Add general-purpose `workspace_bearer` (`credential_scope: "system"`) alongside `anonymous` (`credential_scope: "system"`), storing a Fernet-encrypted workspace-shared bearer token on `mcp_servers`. Ordinary tasks, thread-only PR reviews, and approved PR diff reads can invoke Agent-enabled `workspace_bearer` tools without per-member credentials, while actual external PR comment publication (`add_issue_comment` / `post_comment` under `approval_scope`) continues requiring the approver's personal Execution connection (`mcp_personal_execution_required`).
  - Surface missing, corrupt, or upstream-401 shared credentials with distinct fatal error codes (`mcp_shared_credential_invalid`, `mcp_shared_auth_failed`) and a localized administrator-action message instead of entering personal consent (`mcp_waits`) or deleting the stored shared token.
  - Add administrator `PUT /api/mcp/servers/{server_id}` and soft-deletion `DELETE /api/mcp/servers/{server_id}` (`deleted=1`): clear personal credentials and pending OAuth consents on URL/auth/OAuth-client changes, verify target server configuration inside write transactions so late submissions from stale forms cannot save endpoint A's credentials onto endpoint B (`409 mcp_server_changed`), preserve historical `tool_calls` server/tool names, and keep a manual "View conversation only" skip button (`/api/mcp/servers/{id}/view`) for any open personal authorization wait without auto-enqueueing messages on behalf of members.
- Reorganize signed-in navigation into three localized sections (**Workspace**: Conductor, Tasks, Agents; **Platform**: Models, MCP Servers, Skills, Plugins; **Personal**: Personal Settings), add a dedicated **Personal Settings** (`#settings`) page (also linked from the account menu) housing language preference, personal-level MCP credentials, personal GitHub Sync polling settings, and sign-out, and return personal OAuth callbacks to `#settings` when initiated outside a thread (or back to `#thread/<id>` when initiated from a thread).

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `workspace-access`: Expose `admin` (`is_owner or plugin_admin`) alongside `plugin_admin`, allow all workspace members to inspect platform configuration views read-only without secret disclosure, and restrict configuration mutations to administrators.
- `agent-configuration`: Restrict Agent creation, editing, and renaming to workspace administrators while preserving member read and conversation-dispatch access.
- `workspace-skills`: Align skill preview, publication, and Agent skill selection under workspace `admin` authority while allowing all members to inspect published skills read-only.
- `http-mcp-connections`: Add `credential_scope` (`system` vs `personal`) and general-purpose `workspace_bearer` shared credentials with distinct fatal auth error codes, reject stale credential forms after URL changes, soft-delete servers while preserving historical receipt names and manual wait skip controls, and route personal OAuth callbacks to `#settings` or `#thread/<id>`.
- `model-connections`: Allow ordinary workspace members to view configured Model connections read-only without credentials while keeping creation and edits administrator-only.
- `tool-plugin-management`: Allow ordinary workspace members to view sanitized published plugin summaries read-only while keeping wheel upload, diagnostics, and per-Worker retry restricted to `plugin_admin`.
- `workspace-branding`: Group sidebar navigation into Workspace, Platform, and Personal sections and link the provider-neutral account menu to the Personal Settings page.

## Impact

- **Backend (`src/agentos/`)**: Updates `api.py`, `model_connections.py`, `skills.py`, `mcp_api.py`, `mcp_connections.py`, `mcp_oauth.py`, `deep_execution.py`, `plugin_api.py`, `store.py`, and `schema.sql` (rebuilding `mcp_servers` in `Store._migrate` to add `shared_secret`, `shared_revision`, `deleted` with partial unique index `WHERE deleted = 0`, and adding `invalidated` to `mcp_waits`; zero new tables).
- **Frontend (`src/agentos/static/`)**: Updates `workspace.js`, `models.js`, `mcp.js`, `mcp-callback.js`, `skills.js`, `strings.js`, and `workspace.css` (plus cache-busting `?v=` hashes).
- **Tests (`tests/`)**: Updates and expands `test_plugin_api.py`, `test_workspace.py`, `test_scoped_instructions.py`, `test_mcp_connections.py`, `acceptance_ui.py`, and `acceptance_mcp_skills.py`.
