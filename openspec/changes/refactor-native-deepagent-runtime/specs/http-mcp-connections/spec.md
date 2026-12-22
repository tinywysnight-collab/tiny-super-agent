# http-mcp-connections Specification Delta

## ADDED Requirements

### Requirement: Validate MCP and OAuth network destinations and discovery metadata

The API and Workers SHALL pin outbound MCP and OAuth discovery or token connections to verified public IPs, blocking private, link-local, metadata, and DNS-rebinding hosts. Loopback HTTP SHALL be allowed only outside deployed mode or via `AGENTOS_MCP_ALLOWED_HOSTS`. OAuth discovery SHALL verify any pinned issuer before contacting an authorization server, enforce RFC 8414 issuer matching, and reject malformed metadata cleanly without HTTP 500s.

#### Scenario: Block private, loopback, and pre-pin OAuth discovery SSRF

- **WHEN** an administrator or member triggers discovery or OAuth authorization against an internal RFC 1918 or link-local HTTPS address, a loopback HTTP port in deployed HTTPS mode not listed in `AGENTOS_MCP_ALLOWED_HOSTS`, or a remote MCP server whose protected-resource metadata advertises an `authorization_servers` URL differing from the server's pinned `issuer` or pointing to an internal/loopback `token_endpoint`
- **THEN** the platform refuses the disallowed destination before establishing a connection, aborts OAuth discovery on a pinned-issuer mismatch before sending any HTTP request to the advertised authorization server, validates public PKCE `token_endpoint` targets under the same network rules, and leaks zero internal responses.

#### Scenario: Reject malformed OAuth metadata and enforce exact RFC 8414 issuer validation

- **WHEN** an OAuth-protected MCP server returns non-JSON content, an empty `authorization_servers` list, missing `issuer`/`authorization_endpoint`/`token_endpoint` fields, or a path-suffixed `issuer` whose trailing slash mismatches the discovered authorization server URL
- **THEN** the API returns a structured client/upstream error (`mcp_oauth_discovery_invalid`) rather than an unhandled HTTP 500, and accepts both `client_secret_basic` and `client_secret_post` token exchanges for valid servers.

## MODIFIED Requirements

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
