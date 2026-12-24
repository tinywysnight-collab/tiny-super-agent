# Spec Delta

## ADDED Requirements

### Requirement: Provide a restricted GitHub CONNECT service on explicit opt-in

The local support release SHALL optionally provide a separate CONNECT service reachable only by approved execution sandboxes in the configured namespace. It MUST allow only the exact public GitHub host on port 443 with ordinary client TLS verification and deny all other destinations. Existing deployments MUST retain their network policy unless explicitly opted in.

#### Scenario: Clone an allowed repository and deny other traffic
- **WHEN** an approved execution sandbox clones the public octocat Hello-World repository and attempts other hosts, a subdomain, an IP literal, a different port and direct egress
- **THEN** the verified clone succeeds through the dedicated proxy and all control requests fail. The package endpoints and cache remain intact.

#### Scenario: Preserve package-only isolation
- **WHEN** an unapproved package-only sandbox knows the proxy address
- **THEN** it cannot use the proxy even by explicit selection. No sandbox receives a general Internet or DNS grant. The operator can remove the optional service without deleting existing projects.
