# Spec Delta

## MODIFIED Requirements

### Requirement: Provide a restricted GitHub CONNECT service on explicit opt-in

The local support release SHALL optionally provide a separate CONNECT service reachable only by `agentos-role: execute` sandboxes with `approved_https`, attested by `sandbox-inventory` when active, allowing only `github.com:443` with client TLS verification, while the application chart SHALL offer optional `NetworkPolicy` templates isolating API and Worker tiers.

#### Scenario: Clone an allowed repository and deny other traffic
- **WHEN** an approved execution sandbox clones the public octocat Hello-World repository after `sandbox-inventory` attests both package cache and `osb-squid` endpoints, and attempts other hosts, subdomains, IP literals, ports, or direct egress
- **THEN** the verified clone succeeds through the attested proxy, missing `osb-squid` endpoints fail attestation before command dispatch, and all off-policy requests fail while package endpoints remain intact.

#### Scenario: Preserve package-only isolation
- **WHEN** an unapproved package-only sandbox or a non-`execute` (`prepare` or `snapshot`) workload knows the proxy address, or an operator renders optional application `NetworkPolicy` templates
- **THEN** non-approved and non-`execute` sandbox workloads cannot reach `osb-squid:3128`, and enabled application `NetworkPolicy` templates deny Worker ingress, restrict API ingress, and block cloud metadata (`169.254.169.254/32`) egress without breaking disabled-by-default renders.
