# Spec Delta

## ADDED Requirements

### Requirement: Enforce exact OAuth callback paths, public discovery isolation, and channel revocation

OAuth MCP server registration SHALL require `callback` to carry an exact `/api/mcp/callback` path without query strings, fragments, or userinfo. Public OAuth servers outside `AGENTOS_MCP_ALLOWED_HOSTS` SHALL NOT resolve `.well-known` discovery, authorization, or token endpoints to loopback, private networks, or internal allowlisted hosts. Interactive runs on repository-linked threads SHALL verify current channel access before opening personal MCP consent waits.

#### Scenario: Block off-path OAuth callbacks, internal discovery redirects, and revoked channel waits

- **WHEN** an administrator submits an OAuth callback with extra path segments or query parameters, a public MCP server returns `.well-known` OAuth metadata pointing to `127.0.0.1` or an internal `AGENTOS_MCP_ALLOWED_HOSTS` service, or a member removed from `AGENTOS_CHANNEL_MAP` triggers a personal MCP tool or resource read on an interactive run inside a repository-linked thread
- **THEN** registration rejects the malformed callback with HTTP 422, OAuth discovery fails closed with HTTP 502 before contacting loopback or internal hosts, and the revoked channel-thread run fails closed without creating a personal authorization wait.
