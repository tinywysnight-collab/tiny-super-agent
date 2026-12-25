# http-mcp-connections Specification

## Purpose

Give workspace members access to remote MCP tools under their own credentials while preserving invitation-only conversation history and asynchronous task execution.

## Requirements

### Requirement: Register and discover remote tools

The workspace administrator (`admin`) SHALL be able to register, update, soft-delete, and refresh workspace-scoped Streamable HTTP MCP endpoints across system-level (`anonymous`, `workspace_bearer`, `credential_scope="system"`) and personal-level (`bearer`, `oauth`, `credential_scope="personal"`) modes. Discovery SHALL preserve the identity of each server and tool independently of display names.

#### Scenario: Discover tools without deploying a Worker package

- **WHEN** the administrator registers an anonymous or `workspace_bearer` endpoint and refreshes discovery while a Worker is running
- **THEN** the catalog lists all returned tools, including subsequent pages, grouped by server. An authorized Agent can call a selected tool without a Worker restart.
- **AND** an ordinary member can inspect the server and tool count read-only on the MCP Servers page but cannot register, edit, delete, or refresh a server through the UI or management API.

#### Scenario: Discover a protected server

- **WHEN** an administrator connects to a personal-level protected server (`bearer` or `oauth`) and refreshes its catalog
- **THEN** administrators can select the published tool descriptions on Agents without supplying personal credentials for other users, and execution uses the requesting member's personal connection configured in Personal Settings or authorized inline.

### Requirement: Authorize a personal connection

Authenticated members SHALL be able to connect within their workspace using a bearer token or an OAuth authorization code flow, including GitHub PAT and GitHub OAuth. Calls SHALL remain within the initiating user's provider permissions and bound Agent grants.

#### Scenario: Use a personal token for a private read

- **WHEN** a user requests a fresh private PR read with their GitHub PAT
- **THEN** the Worker uses that connection and records the actual result. A second member requesting the same read with insufficient repository access receives the provider denial without receiving a fresh privileged result.
- **AND** provider secrets are excluded from shared history, execution evidence and client-readable connection details.

#### Scenario: Reuse and disconnect a personal connection

- **WHEN** a user connects through OAuth and opens another thread using the same server and sufficient scopes
- **THEN** the thread shows the connected account and permits authorized calls without another consent prompt.
- **WHEN** the user disconnects GitHub
- **THEN** new protected calls using that connection and purpose across that user's workspace require authorization again. Their other connection, other users' connections and existing thread access remain available.

### Requirement: Choose how to enter a GitHub-enabled thread

An authenticated thread member without a personal GitHub connection SHALL be offered “View conversation only” and “Connect GitHub” on first entry to a thread configured with active personal-level (`bearer` or `oauth`) GitHub MCP tools. Threads using only system-level (`anonymous` or `workspace_bearer`) MCP tools SHALL NOT prompt members for personal GitHub connections. Connection controls SHALL be available in English and Simplified Chinese.

#### Scenario: Follow a shared conversation without a GitHub account

- **WHEN** an invited member chooses “View conversation only” on a thread with personal-level GitHub MCP tools and later reopens the thread
- **THEN** they can read existing and newly published messages without another entry prompt. Their ordinary posting permissions still apply and they can choose “Connect GitHub” later.
- **AND** the preference belongs to this member and thread. An uninvited account cannot view the history or use the thread link to initiate a connection there.

#### Scenario: Return to the thread after authorization or reconnect

- **WHEN** the member selects “Connect GitHub” from a thread or from Personal Settings (`#settings`), or cancels/fails an OAuth attempt
- **THEN** completing authorization from a thread returns the browser to the original `#thread/<id>` with the connected account and a disconnect action (and an unusable authorization offers “Reconnect GitHub”), completing or canceling authorization from Personal Settings returns to `#settings` instead of `#connections`, and opening a thread with only `workspace_bearer` or `anonymous` GitHub tools triggers no personal entry prompt.

### Requirement: Resume authorized work on any Worker

A protected call awaiting personal authorization SHALL release its Worker and preserve its initiating user, task, tool and original thread. Only that user's authorization for the intended server may resume that operation.

#### Scenario: Replace the Worker during consent

- **WHEN** Worker A releases a pending request, A stops, the initiator completes authorization and Worker B starts
- **THEN** B continues the same operation, posts the result in the original thread and records one successful tool call. Reopening the callback does not enqueue another execution.
- **AND** a delegated or peer-consulted call retains the original requester's identity and the executing scope's pinned Agent version tool grants.

#### Scenario: Decline a pending connection

- **WHEN** the requester chooses to continue viewing instead of connecting for a pending call
- **THEN** the pending operation ends without contacting the protected tool. Later connecting from the thread controls does not execute that declined request.

### Requirement: Identify thread senders and preview assistant replies

Thread messages SHALL prominently identify the member, responding Agent, or external GitHub author, with a decorative avatar and secondary timestamp. Channel-ingested GitHub PR/Issue cards and comments SHALL show the GitHub login, a GitHub source badge, and a labeled source link.

#### Scenario: Scan a conversation and expand a reply

- **WHEN** a member opens a thread containing Channel-ingested GitHub PR/Issue summaries, external comments, and assistant replies
- **THEN** the member can distinguish each sender in either locale, including external GitHub PR/Issue summary cards and comments with their original author login and labeled source URL.
- **AND** the latest thread message starts fully expanded. Earlier assistant replies exceeding three rendered lines start collapsed to three lines. A new message updates these defaults, preserving explicit user choices. Long replies have a keyboard-operable expand and collapse control. Short replies are fully visible. The state is independent per message and survives live updates and language changes in the open thread. Question controls remain available.

#### Scenario: Read a delegated reply in the parent thread

- **WHEN** a member reads a synthesized reply produced after built-in `general-purpose` subagent delegation (or views any historical delegated thread record)
- **THEN** the parent thread displays the responding Agent's sender row with avatar, timestamp and three-line disclosure behavior, while tool calls and usage record the subagent's executed operations on the run.

#### Scenario: Follow an active review in the conversation

- **WHEN** a member opens or reloads a thread with an active run
- **THEN** a status row above the composer shows the assigned Agent, three dots, and the current execution stage in the selected language. The row distinguishes queued work, model waits and active tools. Elapsed time derives from persisted event timestamps.
- **AND** the dots respect reduced-motion preferences and disappear on a question, completion or failure. The execution log retains the underlying events.

### Requirement: Scope discovered MCP guidance to its server

The workspace SHALL retain optional server usage instructions from successful MCP discovery alongside the tool catalog. Model-facing guidance SHALL identify its server, apply only to that server's tools selected for the executing Agent, and appear at most once per active server in each model request regardless of how many tools from that server are enabled. Servers that omit instructions SHALL remain usable through their selected tool descriptions and schemas.

#### Scenario: Isolate guidance across servers and selections

- **WHEN** two registered servers provide different conventions and an Agent selects ten tools from server A and zero from server B
- **THEN** the model receives the ten tool definitions from server A with server A's convention included once rather than repeated ten times, and receives no guidance from server B
- **AND** an Agent with tools from both servers receives each server's convention once, scoped to its originating server.

#### Scenario: Refresh or remove optional guidance

- **WHEN** a successful discovery refresh changes a server's instructions and a subsequent refresh omits them
- **THEN** a new run after each refresh uses the updated or absent guidance respectively, and the selected tool remains callable through its own definition.

### Requirement: Manage connections from a responsive server list

The Platform MCP Servers page SHALL show each server's identity, endpoint, `credential_scope` (`system` or `personal`), authentication mode, readiness, and active tool count to all members, while restricting registration, editing, deletion, and discovery controls to administrators. Personal MCP credentials SHALL live on Personal Settings (`#settings`), usable in English and Simplified Chinese at desktop and phone widths.

#### Scenario: Register a server from the list

- **WHEN** an administrator opens MCP Servers and chooses Add server
- **THEN** a labeled registration form appears supporting system-level (`anonymous`, `workspace_bearer`) and personal-level (`bearer`, `oauth`) modes plus the GitHub preset, and closes upon successful registration
- **AND** a regular member viewing MCP Servers sees the read-only server catalog without registration, edit, delete, discovery, or inline personal-token forms, and manages their own personal MCP connections in Personal Settings

#### Scenario: Refresh a catalog

- **WHEN** an administrator discovers tools for a server
- **THEN** the selected Discover tools button indicates activity with a spinning refresh icon, is disabled and exposes its busy state to assistive technology
- **AND** the result region stays empty during discovery and shows the total, added and removed counts after success, including zero changes
- **AND** on failure it displays a localized error and permits a retry

#### Scenario: Preserve an open registration during a redraw

- **WHEN** an administrator enters connection details and changes the interface language or refreshes another server on the same page
- **THEN** the registration form remains open with the entered values and the selected authentication fields available
- **AND** canceling, leaving MCP Servers, or registering successfully clears the draft

### Requirement: Disclose large MCP toolsets on demand across summarization

With `files_read` (`read_file`) enabled and eight or more selected MCP tools, the Worker SHALL mount a read-only `/mcp-tools/main/` catalog, bind each tool after `read_file`, and retain unlocked tools across turns and summarization even when a provider reuses sequential `tool_call_id` values. Unread authorized deferred calls SHALL return `tool_not_enabled` with the `SKILL.md` path; unauthorized calls SHALL fail with `invalid_tool`.

#### Scenario: Unlock selected MCP tools lazily and retain them after summarization

- **WHEN** an Agent with ten selected MCP tools starts a run, reads `/mcp-tools/main/<operation>/SKILL.md` with tool call ID `call_1` to unlock one operation, reads another virtual file on a subsequent pre-summarization turn reusing tool call ID `call_1`, and later triggers automatic conversation summarization
- **THEN** turn one omits the ten full MCP JSON schemas, the read operation becomes callable on the next turn, remains bound across the pre-summarization `call_1` collision turn, and stays bound and callable on turns after summarization compacts earlier messages.

#### Scenario: Recover when an authorized deferred MCP tool is called before unlock

- **WHEN** an Agent with eight or more selected MCP tools invokes one of its authorized deferred MCP tools before (or in the same turn as) reading its `/mcp-tools/main/<slug>/SKILL.md` entry, and in a separate run attempts to invoke an unauthorized tool
- **THEN** the premature authorized deferred call returns a structured `tool_not_enabled` error `ToolMessage` pointing to its `SKILL.md` path without aborting the run so the unlocked tool succeeds on the next turn, while the unauthorized tool call fails the run with `invalid_tool`.

#### Scenario: Enforce per-agent isolation on lazy MCP tool mounts

- **WHEN** an Agent or its built-in `general-purpose` helper mounts eight or more MCP tools under `/mcp-tools/main/` and attempts to write, edit, patch, or delete inside `/mcp-tools/` or access a foreign mount path
- **THEN** both scopes can read and unlock only authorized `/mcp-tools/main/` entries and receive permission denied on any write, edit, patch, delete, or unmounted `/mcp-tools/` path.

#### Scenario: Keep independently granted MCP tools usable without file reads

- **WHEN** an administrator selects eight active MCP tools and clears the `files_read` capability group on that version
- **THEN** the Worker binds only the selected active schemas directly, mounts no discovery index and never restores file reads. Offloaded results still yield bounded previews without suggesting inaccessible operations. Re-enabling `files_read` on a new version restores deferred discovery.

### Requirement: Reuse MCP sessions within a run and report recoverable tool errors

The Worker SHALL reuse an initialized Streamable HTTP MCP session per server and credential revision within one run and close sessions on exit. Missing required top-level fields or read-only MCP failures/timeouts SHALL return a structured error `ToolMessage` without aborting the run. Tool outputs exceeding 4,000 tokens (~16 KB) SHALL offload to `/large_tool_results/` for paged `grep` and `read_file` access.

#### Scenario: Multiple reads to one MCP server share a run session

- **WHEN** an Agent invokes three tools on the same MCP server under the same member credential during a single run
- **THEN** the Worker initializes the MCP session once for that server during the run, reuses it for all three calls, and closes it on run exit.

#### Scenario: Missing required argument or read-only tool failure allows model recovery

- **WHEN** the model calls an enabled MCP tool while omitting a required top-level input field or calls a read-only MCP tool that times out or returns a remote error
- **THEN** the Worker returns a structured error result to the model without terminating the run so the model can supply the missing argument or report the unavailable source in its reply.

#### Scenario: Offload mid-size tool outputs at the 4,000-token eviction threshold

- **WHEN** a tool returns a ~20 KB text payload (exceeding the 4,000-token eviction threshold) during a run
- **THEN** `MeteredFilesystemMiddleware` offloads the payload to `/large_tool_results/<call_id>` and returns a compact preview with paging guidance instead of keeping the full payload inline in subsequent model turns.

### Requirement: Fail closed on uncertain in-flight write tool outcomes

Before dispatching any non-read-only business tool, the Worker SHALL persist a `pending` write reservation under the active Run lease. Reservation transitions (`complete`, `release`, `uncertain`) MUST verify active lease ownership and update only `pending` rows. Pre-effect rejections (`401`, `403`, `400`/`422`) SHALL release the reservation; post-dispatch timeouts, drops, `408`/`502`/`503`/`504`, or orphaned `pending` rows on takeover SHALL mark it `uncertain` (`tool_outcome_unknown`).

#### Scenario: Non-read-only MCP timeout stops blind model retry

- **WHEN** an Agent invokes a non-read-only MCP tool and the transport times out or drops after the request is sent
- **THEN** the Worker records the reservation as uncertain with its idempotency key and fails the run with `tool_outcome_unknown` instead of returning a recoverable tool error to the model.

#### Scenario: Sudden Worker exit leaves an in-flight write reservation

- **WHEN** Worker A persists a `pending` write reservation and exits or loses its Run lease mid-request, Worker B reclaims the expired lease and promotes the leftover `pending` reservation to `uncertain`, and Worker A subsequently receives a late HTTP 200 or error
- **THEN** Worker B fails the run with `tool_outcome_unknown` without re-dispatching the external write, and Worker A's late completion or release attempt is rejected by active-lease and `state = 'pending'` guards so the `uncertain` reservation is never overwritten.

#### Scenario: Definite pre-effect rejection releases write reservation

- **WHEN** a non-read-only MCP call is rejected before side effects with `401` consent required, `403` access denied, or `400`/`422` schema rejection under an active Run lease
- **THEN** the Worker releases the `pending` reservation without `tool_outcome_unknown` and either enters personal OAuth consent (`401`) or reports the definite rejection.

### Requirement: Configure system-level shared bearer MCP credentials

Administrators SHALL be able to register `auth="workspace_bearer"` (`credential_scope="system"`) MCP servers with a Fernet-encrypted workspace token. All members, Channel-dispatched tasks, and Workers SHALL invoke Agent-enabled tools using that shared token without per-member setup. Missing, corrupt, or 401 shared tokens SHALL fail with distinct admin-action errors without personal waits.

#### Scenario: Register and execute a system-level shared MCP server across ordinary and approved runs

- **WHEN** an administrator registers a `workspace_bearer` server with a shared token, refreshes discovery, and enables tools on an Agent, and an ordinary member or a mapped GitHub Channel `@mention` event runs a task on that Agent
- **THEN** both ordinary workspace tasks and Channel-dispatched PR/Issue runs execute the Agent's enabled tools with the encrypted workspace token without personal prompts (`credential_scope: "system"`, `connected: true`, zero secret disclosure), while the Channel subsystem itself performs no automatic outbound GitHub comment publication.

#### Scenario: Fail cleanly on missing, corrupt, or unauthorized shared credentials

- **WHEN** a `workspace_bearer` server's encrypted token is missing, fails decryption, or receives HTTP 401 from the upstream MCP server during a task
- **THEN** the run fails with `mcp_shared_credential_invalid` or `mcp_shared_auth_failed` and displays a localized message telling the member to contact an administrator, without creating a personal `mcp_waits` prompt and without deleting the stored shared credential, and members can run tasks again once the administrator updates the token.

### Requirement: Update and soft-delete MCP servers without leaking credentials or stranding waiting threads

Administrators SHALL be able to edit (`PUT /api/mcp/servers/{id}`) and soft-delete (`DELETE /api/mcp/servers/{id}`) MCP servers while keeping OAuth `scope` separate from `credential_scope`. Same-URL name edits or token rotations SHALL preserve connections and catalogs; changing `url`, `auth`, or OAuth client settings SHALL clear credentials/consents, reject stale form submissions, and keep a manual skip option for open waits. Soft deletion SHALL preserve receipt names.

#### Scenario: Reject stale credential forms and in-flight requests after a same-mode URL change

- **WHEN** an administrator renames a server or rotates `shared_token` at the same `url`, and in another edit changes a `bearer` or `oauth` server's `url` from endpoint A to endpoint B while a member still has endpoint A's credential form or OAuth/discovery flow open
- **THEN** same-URL edits preserve OAuth `scope` and apply token rotation on the next run without restarting Workers, whereas changing to endpoint B clears stored personal credentials and pending consents, deactivates old tools, and rejects late form submissions, discovery writes, or OAuth callbacks tied to endpoint A (`409 mcp_server_changed`) so endpoint B never receives endpoint A's credentials.

#### Scenario: Preserve historical receipt names and manual skip after mode switch, URL edit, or soft deletion

- **WHEN** a thread is waiting on a requester's personal MCP authorization and an uninvited administrator changes the server's `url`, switches its `auth` to `workspace_bearer`, or soft-deletes the server (`DELETE /api/mcp/servers/{id}`)
- **THEN** no user message or run is auto-enqueued, stale OAuth callbacks and `/resume` attempts are rejected, other members still cannot answer on the requester's behalf (`403 personal_authorization_required`), historical thread receipts still display the original server and tool names, and the original requester retains the manual "View conversation only" skip action (`/api/mcp/servers/{id}/view`) to end the wait and continue conversing in the thread.

### Requirement: Discover and read resources on selected MCP servers

Each endpoint-bound server resource grant SHALL enable paginated `list_mcp_resources`, `list_mcp_resource_templates` and bounded `read_mcp_resource` for that server alone, using its live endpoint identity, initiating principal and existing consent, credential revision and session rules. Changing `url`, `auth` or OAuth client settings or deleting the server retires the grant until rediscovered and reselected. Neither tool grants nor resource grants imply the other.

#### Scenario: Read a resource and inspect a template

- **WHEN** a member lists two pages, inspects a template and reads an advertised text URI on an authorized server
- **THEN** the results identify the server, URI and media type, reuse the authorized session and provide bounded text. A supported template can supply a concrete URI. Listing a second server requires its own grant, and an ordinary MCP operation still needs its own selection.

#### Scenario: Deny resource access after a credential or server change

- **WHEN** another member lacks personal consent, a URI is outside the advertised set, or the configured server is replaced or removed
- **THEN** personal authorization can resume once for the right initiator. Unauthorized reads and stale references cannot reach a different server or cause a direct URL or local file read. Unsupported protocol methods yield a recoverable unavailable result.

### Requirement: Receive image output from an authorized MCP operation

For selected MCP tools returning PNG or JPEG image blocks, the Worker SHALL validate and bound the image, make it available as a read-only file in the invoking scope and return a safe reference. Generation or editing requires an actual provider operation and its own grant. The system MUST preserve existing non-read-only dispatch and uncertain-outcome protection.

#### Scenario: Deliver an image produced by a selected tool

- **WHEN** a member asks an Agent with a selected image generation tool and file export to generate an icon and deliver it in this thread
- **THEN** a valid image from the provider is readable by a compatible model and downloadable after export. The receipt identifies the server and tool. A separate Agent without the tool cannot generate an image.

#### Scenario: Reject an invalid image without repeating the provider action

- **WHEN** a completed generation returns invalid or excessive image data, or transport is lost after dispatch of a non-read-only operation
- **THEN** invalid data produces no file and the member sees a result-validation failure distinct from an unknown outcome. A lost response preserves the uncertain write restriction. Neither case automatically repeats the operation.

### Requirement: Validate MCP and OAuth network destinations and discovery metadata

The API and Workers SHALL pin outbound MCP and OAuth discovery or token connections to verified public IPs, blocking private, link-local, metadata, and DNS-rebinding hosts. Loopback HTTP SHALL be allowed only outside deployed mode or via `AGENTOS_MCP_ALLOWED_HOSTS`. OAuth discovery SHALL verify any pinned issuer before contacting an authorization server, enforce RFC 8414 issuer matching, and reject malformed metadata cleanly without HTTP 500s.

#### Scenario: Block private, loopback, and pre-pin OAuth discovery SSRF

- **WHEN** an administrator or member triggers discovery or OAuth authorization against an internal RFC 1918 or link-local HTTPS address, a loopback HTTP port in deployed HTTPS mode not listed in `AGENTOS_MCP_ALLOWED_HOSTS`, or a remote MCP server whose protected-resource metadata advertises an `authorization_servers` URL differing from the server's pinned `issuer` or pointing to an internal/loopback `token_endpoint`
- **THEN** the platform refuses the disallowed destination before establishing a connection, aborts OAuth discovery on a pinned-issuer mismatch before sending any HTTP request to the advertised authorization server, validates public PKCE `token_endpoint` targets under the same network rules, and leaks zero internal responses.

#### Scenario: Reject malformed OAuth metadata and enforce exact RFC 8414 issuer validation

- **WHEN** an OAuth-protected MCP server returns non-JSON content, an empty `authorization_servers` list, missing `issuer`/`authorization_endpoint`/`token_endpoint` fields, or a path-suffixed `issuer` whose trailing slash mismatches the discovered authorization server URL
- **THEN** the API returns a structured client/upstream error (`mcp_oauth_discovery_invalid`) rather than an unhandled HTTP 500, and accepts both `client_secret_basic` and `client_secret_post` token exchanges for valid servers.

### Requirement: Enforce exact OAuth callback paths, public discovery isolation, and channel revocation

OAuth MCP server registration SHALL require `callback` to carry an exact `/api/mcp/callback` path without query strings, fragments, or userinfo. Public OAuth servers outside `AGENTOS_MCP_ALLOWED_HOSTS` SHALL NOT resolve `.well-known` discovery, authorization, or token endpoints to loopback, private networks, or internal allowlisted hosts. Interactive runs on repository-linked threads SHALL verify current channel access before opening personal MCP consent waits.

#### Scenario: Block off-path OAuth callbacks, internal discovery redirects, and revoked channel waits

- **WHEN** an administrator submits an OAuth callback with extra path segments or query parameters, a public MCP server returns `.well-known` OAuth metadata pointing to `127.0.0.1` or an internal `AGENTOS_MCP_ALLOWED_HOSTS` service, or a member removed from `AGENTOS_CHANNEL_MAP` triggers a personal MCP tool or resource read on an interactive run inside a repository-linked thread
- **THEN** registration rejects the malformed callback with HTTP 422, OAuth discovery fails closed with HTTP 502 before contacting loopback or internal hosts, and the revoked channel-thread run fails closed without creating a personal authorization wait.

### Requirement: Support RFC 6570 URI template expansion within advertised resource origins

MCP resource template reading and matching SHALL expand advertised RFC 6570 URI templates across path and query expressions while verifying that every template and expanded URI retains a non-`file` scheme, preserves the advertised authority, and rejects control characters or relative path-traversal segments.

#### Scenario: Read an advertised RFC 6570 resource template and reject origin or traversal escapes

- **WHEN** an Agent lists an advertised MCP resource template (including standard path or query variable expressions) and calls `read_mcp_resource` with valid scalar arguments versus traversal (`..`) or authority-altering values
- **THEN** valid scalar arguments expand to the exact RFC 6570 URI and return the resource content, while missing arguments, non-scalar values, `file://` schemes, authority changes, or `..` segments fail closed with HTTP 422 before contacting the server.
