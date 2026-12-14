# Manual End-to-End Acceptance Cases — Separate Admin Governance and Personal Settings

Follow the shared QA workspace setup in `testcases/README.md` (`owner` is the provisioned workspace owner; `teammate` and `outsider` are provisioned per `testcases/README.md`, and add an `ops` member via `uv run agentos add-user --username ops --password ops-pass` when testing delegated wheel administration). Both the API server and Worker MUST run with the same `AGENTOS_CREDENTIAL_KEY` (see `README.md`). Start the local MCP fixture and deterministic model fixture from the repository root when exercising live runs:

```zsh
uv run python tests/mcp_fixture.py --port 5191
uv run python testcases/model_fixture.py --port 5196
```

Fixture reference (`tests/mcp_fixture.py`):
- Protected bearer endpoint: `http://127.0.0.1:5191/bearer` with tokens `alice-read` (can read private `demo/billing` PR `#17` `"Fix checkout totals"` and PR `#18`), `alice-write` (can comment on PR `#17` after `op=write`), and `bob-read` (denied on PR `#17`, allowed on PR `#18`). Ledger entries record `"user"` (`"alice"` or `"bob"`), `"tool"`, and `"args"`.
- OAuth endpoint: `http://127.0.0.1:5191/oauth` (`client_id: workspace-test`, callback `http://127.0.0.1:5194/api/mcp/callback`).

---

## APS-01 — `admin` vs `plugin_admin` permissions, grouped navigation, and read-only member views

- **Spec scenarios**:
  - *Navigate grouped sections as an ordinary member or administrator* (`workspace-branding`)
  - *Ordinary member inspects platform configuration read-only* and *Provisioned owner retains workspace admin authority while wheel upload stays gated on plugin_admin* (`workspace-access`)
  - *Create a GitHub assistant in the web interface* (`agent-configuration`)
  - *A member opens the configuration* (`model-connections`)
  - *Review a new release* (`workspace-skills`)
  - *An ordinary account requests administrative operations directly* (`tool-plugin-management`)
- **Prerequisites & role**: QA workspace on `http://127.0.0.1:5194` with `owner`, `ops`, `teammate`, and `outsider` (in a second workspace), plus one configured Model (`Hosted GLM`, `http://127.0.0.1:5196/v1`, key `sk-secret-do-not-leak`), one Agent (`Code Reviewer`), one published Skill, one MCP server, one published Plugin wheel, and one failed/unpublished Plugin wheel.
- **Actions**:
  1. Start the API without `AGENTOS_PLUGIN_ADMIN`: verify `/api/login` and `GET /api/me` report `admin: true, plugin_admin: false` for `owner` (`owner` can save Agents/Models/MCP and publish Skills, receives only sanitized published plugin summaries on `GET /api/plugins`, and gets `403` on `POST /api/plugins` upload/retry). Restart the API with `AGENTOS_PLUGIN_ADMIN=ops`: verify `ops` gets `admin: true, plugin_admin: true` (sees failed rollouts, Worker diagnostics, and retry controls), `owner` retains `admin: true, plugin_admin: false` and can still save Agent/Model changes, `teammate` gets `admin: false, plugin_admin: false`, and `outsider` sees `[]` on `GET /api/plugins`.
  2. Sign in as `teammate` (`admin=false, plugin_admin=false`) and inspect the sidebar in both English and Simplified Chinese.
  3. As `teammate`, open **Agents** (`#agents`), click `Code Reviewer` (`#agent/<id>`), verify `#start-agent` opens a conversation while `#new-agent` and `#edit/<id>` are absent (and manual `#new` redirects to `#agents`), then open **Models** (`#models`), **MCP Servers** (`#connections`), **Skills** (`#skills`), and **Plugins** (`#plugins`) and inspect DevTools Network payloads (`GET /api/models`, `GET /api/tools`, `GET /api/mcp/servers`, `GET /api/skills`, `GET /api/plugins`).
  4. From `teammate`'s session, send valid direct requests to `POST /api/agents`, `PUT /api/agents/general`, `PATCH /api/agents/general`, `POST /api/model-connections`, `PUT /api/model-connections/<id>`, `POST /api/mcp/servers`, `POST /api/mcp/servers/<id>/refresh`, `POST /api/skills/preview`, `POST /api/skills/publish`, `POST /api/plugins`, and `POST /api/plugins/<digest>/retry/<worker>` with `X-Workspace-Request: 1`.
- **Expected results**:
  - `owner` always retains `admin: true` while wheel uploads/retries/diagnostics remain restricted to `plugin_admin: true`.
  - Both roles see localized **Workspace**, **Platform**, and **Personal** sidebar groups in English and Simplified Chinese.
  - `teammate` views Agents, Models, MCP Servers, Skills, and published-only sanitized Plugin summaries read-only without JS errors, zero secrets (`sk-secret-do-not-leak` absent from `/api/models` and `/api/tools`), and zero unpublished/Worker diagnostic data; every direct mutation returns HTTP `403` (`{"error": "access_denied"}`).
- **Evidence to record**: `/api/login` and `/api/me` JSON across configurations, sidebar DOM in both locales, Network payloads for `/api/models`, `/api/tools`, and `/api/plugins`, and `403` responses.

---

## APS-02 — Administrator manages Agents, Models, Skills, and Plugins

- **Spec scenarios**:
  - *Create a GitHub assistant in the web interface* and *Rename an Agent in an existing workspace* (`agent-configuration`)
  - *Configure two services concurrently* (`model-connections`)
  - *Upgrade one Agent* (`workspace-skills`)
  - *Upload once and see the deployment targets* (`tool-plugin-management`)
- **Prerequisites & role**: Signed in as `owner` with `AGENTOS_PLUGIN_ADMIN=owner` and two Workers (`worker-a`, `worker-b`) running against the QA database and `testcases/model_fixture.py` on `http://127.0.0.1:5196/v1`.
- **Actions**:
  1. On **Models** (`#models`), add `Local Fixture` (`http://127.0.0.1:5196/v1`, model `gpt-test`, `context_window: 64000`, default) and a secondary connection, and save.
  2. On **Skills** (`#skills`), preview and publish a valid skill ZIP (`review-guide v1`), then on **Agents** (`#agents`) create `PR Helper` bound to `Local Fixture` and `review-guide v1`, and edit/rename it to `PR Reviewer`.
  3. On **Plugins** (`#plugins`), upload a valid tool wheel once and observe rollout progress across both `worker-a` and `worker-b` while toggling between English and Simplified Chinese.
- **Expected results**:
  - `owner` creates, edits, and publishes across all Platform pages and Agents; both Workers reach `2/2` ready on `#plugins`; `teammate` immediately sees the updated read-only configurations.
- **Evidence to record**: `GET /api/agents`, `GET /api/models`, `GET /api/skills`, and `GET /api/plugins` (`2/2` ready) outputs.

---

## APS-03 — System-level (`workspace_bearer`) execution, shared read + personal PR publish, and error handling

- **Spec scenarios**:
  - *Register and execute a system-level shared MCP server across ordinary and approved runs* and *Fail cleanly on missing, corrupt, or unauthorized shared credentials* (`http-mcp-connections`)
  - *Approve or ignore the proposed action* and *A teammate clarifies an approved review* (`http-mcp-connections`)
- **Prerequisites & role**: `tests/mcp_fixture.py` running on `http://127.0.0.1:5191` (reset via `POST http://127.0.0.1:5191/reset`); API and Worker sharing `AGENTOS_CREDENTIAL_KEY`. Window 1 signed in as `owner`, Window 2 signed in as `teammate` (zero personal credentials).
- **Actions**:
  1. As `owner` on **MCP Servers** (`#connections`), register `Team GitHub` (`http://127.0.0.1:5191/bearer`, `auth="workspace_bearer"`, `github=true`, shared token `alice-read`), refresh discovery (including adding an unannotated extra tool via fixture `op=tool`), and enable `read_pr`, `read_diff`, and the unannotated extra tool (leaving `merge_pull_request` unselected) on `General Agent`.
  2. As `teammate`, verify `GET /api/mcp/servers` shows `credential_scope: "system"`, `connected: true` with no secret exposed, `#settings` omits `Team GitHub`, and opening a `General Agent` thread shows no GitHub consent prompt. Run `read_pr` (and the unannotated extra tool) on `demo/billing` PR `#17`: verify `"Fix checkout totals"` succeeds (fixture ledger records `"user": "alice"`), while calling unselected `merge_pull_request` is rejected (`invalid_tool`).
  3. Configure an Agent with `read_diff` from `Team GitHub` (`workspace_bearer`) and `post_comment` from a personal `bearer` server (`Personal GitHub Write`). On a tracked PR `#17` external comment, approve **Review & publish to PR** (`destination="pr"`) as `owner` (connected with `alice-write` after fixture `op=write, number=17, who=alice`), including having `teammate` answer a clarification: verify `read_diff` runs via shared `Team GitHub` without AttributeError and `post_comment` publishes once under `owner`'s personal Execution token (whereas attempting `post_comment` via `workspace_bearer` or `anonymous` fails closed with `mcp_personal_execution_required` and writes zero `pr_publications` rows).
  4. Rotate `Team GitHub`'s shared token to `invalid-token` (upstream HTTP `401`), and in an isolated test DB also test `NULL` and corrupt `shared_secret` ciphertext; then restore `alice-read` and re-run `read_pr` as `teammate`.
- **Expected results**:
  - Ordinary tasks and approved PR diff reads work zero-setup via `workspace_bearer` (without AttributeError on `approval_scope=None`), while external PR comment publication uses the approver's personal Execution identity at most once.
  - Upstream `401` fails with `mcp_shared_auth_failed` and missing/corrupt ciphertext fails with `mcp_shared_credential_invalid`, displaying localized admin-contact guidance with **zero** `mcp_waits` prompts and keeping `shared_secret` intact until updated by an administrator.
- **Evidence to record**: Fixture ledger `"user"` records, `tool_calls` receipts, run failure codes (`mcp_shared_auth_failed`, `mcp_shared_credential_invalid`, `mcp_personal_execution_required`), and zero `mcp_waits` rows.

---

## APS-04 — Same-URL rotation, late-form protection on same-mode URL edit, and manual wait skip after mode change or soft deletion

- **Spec scenarios**:
  - *Rotate shared token on same URL versus changing server endpoint or OAuth client settings*, *Reject stale credential forms and in-flight requests after a same-mode URL change*, and *Preserve historical receipt names and manual skip after mode switch, URL edit, or soft deletion* (`http-mcp-connections`)
- **Prerequisites & role**: Continuing with `tests/mcp_fixture.py` on `http://127.0.0.1:5191` and running Worker (do **not** restart the Worker during step 1). Also register an OAuth server `OAuth Server` (`http://127.0.0.1:5191/oauth`, `client_id="workspace-test"`, `scope="repo read:org"`, callback `http://127.0.0.1:5194/api/mcp/callback`).
- **Actions**:
  1. **Same-URL name edit & shared token rotation**:
     - Rename `OAuth Server` via `PUT /api/mcp/servers/<oauth_id>` and verify `scope="repo read:org"` is preserved.
     - Rename `Team GitHub` to `Team GitHub Review` with blank `shared_token` at `http://127.0.0.1:5191/bearer` (verify `alice-read` still reads PR `#17`), then rotate `shared_token` to `bob-read` at the same URL without restarting the Worker (including overlapping a concurrent display-name edit that omits `shared_token`): verify the rotated `bob-read` token is retained, PR `#17` is denied, PR `#18` succeeds, and fixture ledger records `"user": "bob"`.
  2. **Same-mode URL change, credential isolation, in-flight catalog check & late stale-form rejection**:
     - Register personal `bearer` server `Bearer A` (`http://127.0.0.1:5191/bearer`). Open `#settings` as `teammate` so `Bearer A`'s token form is rendered against `/bearer` (do **not** submit yet).
     - In `owner`'s window, keep `auth="bearer"` on `Bearer A` and change only its `url` to `https://example.invalid/mcp-b` (`PUT /api/mcp/servers/<bearer_id>`). Verify stored credentials are cleared, tools are deactivated (`tool_count: 0`), and any in-flight task still holding `Bearer A`'s pre-edit tool definition is rejected (`409 mcp_server_changed`) with zero requests sent to `mcp-b`.
     - Now submit `alice-read` from `teammate`'s already-open old form in Window 2, also test a legacy unrefreshed request omitting `url`, and test an in-flight OAuth callback or discovery request started before the URL edit (even after a new token is saved for `mcp-b`): verify the API rejects every stale request with HTTP `409` (`mcp_server_changed`), `mcp-a` never receives `mcp-b`'s new token, and `mcp-b` receives **zero** credentials from `mcp-a`.
  3. **Pending personal wait -> rename, mode switch to `workspace_bearer`, or soft deletion by uninvited admin**:
     - Provision `ops` (`AGENTOS_PLUGIN_ADMIN=ops`, **not** invited to `teammate`'s private thread). Bind `OAuth Server`'s `read_pr` to `OAuth Agent`. As `teammate`, run 1 authorizes `alice` and reads PR `#17` (recording a historical receipt under `"OAuth Server"`), then `teammate` disconnects in `#settings` and starts run 2 so `teammate`'s private thread pauses in `status="waiting"` (`mcp_waits`) and captures an uncompleted OAuth callback URL.
     - As uninvited admin `ops`, first switch `OAuth Server` to `workspace_bearer` (or change its URL) on one waiting thread, and on a second waiting thread rename `"OAuth Server"` to `"Retired OAuth"`, change its URL, and soft-delete (`DELETE /api/mcp/servers/<oauth_id>`)—confirming neither admin edit auto-enqueues a message or run, the captured OAuth callback returns HTTP `409` (`mcp_server_changed`) for `teammate` (while unknown, expired, or other-user states return `404`), and another member cannot answer (`403 personal_authorization_required`).
     - Reload `teammate`'s thread: verify both pre-upgrade and post-upgrade historical receipts on run 1 still display the original `"OAuth Server"` and `"read_pr"` names even after the rename and deletion, run 2 shows the manual **View conversation only** skip button (`/api/mcp/servers/<oauth_id>/view`), clicking it skips the wait without calling the server, and `teammate` can immediately send a normal follow-up message; also verify `ops` can register a new active MCP server reusing `"OAuth Server"` without granting its new tool IDs to older Agent versions.
- **Expected results**:
  - Late form submissions and in-flight OAuth/discovery writes from pre-edit URLs are rejected (`409 mcp_server_changed`).
  - Uninvited admin mode switches, URL edits, and soft deletions never forge member messages, preserve historical server/tool receipt names, allow reusing soft-deleted server names on new IDs, and keep the manual skip button available so the original requester can exit the wait and continue chatting.
- **Evidence to record**: `409 mcp_server_changed` response on stale form submit, historical `tool_calls` JSON after `DELETE`, successful manual skip + follow-up reply in `teammate`'s private thread, and new server creation reusing `"OAuth Server"`.

---

## APS-05 — Personal Settings (`#settings`) and OAuth callback return routing

- **Spec scenarios**:
  - *Navigate grouped sections as an ordinary member or administrator* and *Keep the account menu provider-neutral* (`workspace-branding`)
  - *Return to the thread after authorization or reconnect* and *Register a server from the list* (`http-mcp-connections`)
- **Prerequisites & role**: `owner` registers personal `bearer` server (`Personal Bearer`, `http://127.0.0.1:5191/bearer`, `github=true`) and personal `oauth` server (`Personal OAuth`, `http://127.0.0.1:5191/oauth`, `github=true`, `client_id="workspace-test"`, callback `http://127.0.0.1:5194/api/mcp/callback`), authorizes `owner` in `#settings`, refreshes `Personal OAuth` tool discovery, and binds `read_pr` to `OAuth Reader Agent`. Sign in as `teammate`.
- **Actions**:
  1. Open the bottom account menu as `teammate`: verify its three provider-neutral tiers are the language selector, **Personal Settings**, and **Sign out**, and click **Personal Settings** (`#settings`).
  2. Switch language between English and Simplified Chinese on `#settings` and verify sidebar groups (rendered in English as `Workspace` / `Platform` / `Personal` and in Simplified Chinese with localized group labels) and `#settings` cards localize in place while `#connections` remains a read-only catalog without inline personal token inputs.
  3. On `#settings`, save and disconnect `teammate`'s bearer token (`bob-read`) on `Personal Bearer`, and configure/disconnect the interim GitHub Sync polling token under **Personal Sync Credentials**.
  4. On `#settings`, click **Connect GitHub** on `Personal OAuth`: first test a canceled callback (`/api/mcp/callback?error=access_denied`) and verify it returns to `/#settings`; then retry and authorize `bob`, verifying return to `/#settings` with connected account `bob` and a disconnect control.
  5. Disconnect `Personal OAuth` in `#settings`, start a new thread on `OAuth Reader Agent`, test both canceling and completing **Connect GitHub** from the thread prompt (verifying both return to `/#thread/<thread_id>` with connected account `bob` and disconnect action), and revoke OAuth grants on the fixture (`POST http://127.0.0.1:5191/revoke`) to verify an unusable grant offers **Reconnect GitHub**.
- **Expected results**:
  - `#settings` centralizes language preference, personal `bearer` and `oauth` credentials, personal Sync polling credentials, and sign-out in both locales, and OAuth callbacks return to `#settings` or `#thread/<thread_id>` on both completion and cancel/error.
- **Evidence to record**: Account menu DOM, browser URL transitions (`/api/mcp/callback` -> `/#settings` and `/#thread/<thread_id>`), connected login display, and reconnect prompt after grant revocation.
