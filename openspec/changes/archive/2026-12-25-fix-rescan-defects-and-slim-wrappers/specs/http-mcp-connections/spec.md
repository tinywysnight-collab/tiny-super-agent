# Spec Delta

## MODIFIED Requirements

### Requirement: Validate MCP and OAuth network destinations and discovery metadata

The API and Workers SHALL pin outbound MCP and OAuth discovery or token connections to verified public IPs, blocking private, link-local, metadata, and DNS-rebinding hosts. Loopback HTTP SHALL be allowed only outside deployed mode or via `AGENTOS_MCP_ALLOWED_HOSTS`. OAuth discovery SHALL prevent public servers (even with a pinned public issuer) from redirecting OAuth endpoints to internal hosts, cap metadata/token bodies, and verify callback origins.

#### Scenario: Block private, loopback, and pre-pin OAuth discovery SSRF

- **WHEN** discovery or OAuth authorization targets a private or unallowlisted deployed loopback address, a public-PKCE MCP server (with or without a pinned public `issuer`) whose metadata points `token_endpoint` or `authorization_endpoint` to an internal `AGENTOS_MCP_ALLOWED_HOSTS` or loopback target, an oversized metadata payload, or an off-origin `/api/mcp/callback` URL
- **THEN** the platform refuses the disallowed destination before sending credentials, blocks cross-zone public-to-internal OAuth endpoint redirection regardless of whether a public `issuer` was pinned, bounds discovery and token responses, and rejects mismatched callback origins.

#### Scenario: Reject malformed OAuth metadata and enforce exact RFC 8414 issuer validation

- **WHEN** an OAuth-protected MCP server returns non-JSON content, an empty `authorization_servers` list, missing `issuer`/`authorization_endpoint`/`token_endpoint` fields, or a path-suffixed `issuer` whose trailing slash mismatches the discovered authorization server URL
- **THEN** the API returns a structured client/upstream error (`mcp_oauth_discovery_invalid`) rather than an unhandled HTTP 500, and accepts both `client_secret_basic` and `client_secret_post` token exchanges for valid servers.
