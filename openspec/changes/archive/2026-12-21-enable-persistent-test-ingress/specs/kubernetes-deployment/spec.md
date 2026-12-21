# Kubernetes deployment

## ADDED Requirements

### Requirement: Discover local Ingresses across reusable environments

A single local Traefik controller SHALL continuously watch dev, uat and test-1 through test-10 with namespace-scoped read access. Operator-owned access MUST survive trial cleanup. The allocator SHALL accept the designated persistent reader binding in an otherwise empty test namespace and reject unrelated or mismatched bindings. Application Ingress remains opt-in.

#### Scenario: Reuse a slot with a persistent reader

- **WHEN** the operator reserves and releases a slot containing only namespace defaults and the expected permanent Traefik reader
- **THEN** the reservation is exclusive, cleanup retains the same reader and the slot becomes available again.

#### Scenario: Reject an unexpected occupant

- **WHEN** another object, a reservation, a trial-owned binding or a binding with the wrong release, role or subjects is present
- **THEN** automatic allocation skips that slot and explicit allocation refuses it without changing the occupant.

#### Scenario: Discover and retire a test route

- **WHEN** an operator creates a matching Traefik Ingress and Service in a reserved test namespace and then removes them
- **THEN** the selected test host serves and retires the route without a controller restart or a change to development. The initial conversion retains the development release image, data, Workers, exact proxy trust and HTTPS access after the agreed transition.
