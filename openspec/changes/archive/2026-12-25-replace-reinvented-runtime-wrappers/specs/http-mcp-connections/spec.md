# Spec Delta

## ADDED Requirements

### Requirement: Support RFC 6570 URI template expansion within advertised resource origins

MCP resource template reading and matching SHALL expand advertised RFC 6570 URI templates across path and query expressions while verifying that every template and expanded URI retains a non-`file` scheme, preserves the advertised authority, and rejects control characters or relative path-traversal segments.

#### Scenario: Read an advertised RFC 6570 resource template and reject origin or traversal escapes

- **WHEN** an Agent lists an advertised MCP resource template (including standard path or query variable expressions) and calls `read_mcp_resource` with valid scalar arguments versus traversal (`..`) or authority-altering values
- **THEN** valid scalar arguments expand to the exact RFC 6570 URI and return the resource content, while missing arguments, non-scalar values, `file://` schemes, authority changes, or `..` segments fail closed with HTTP 422 before contacting the server.
