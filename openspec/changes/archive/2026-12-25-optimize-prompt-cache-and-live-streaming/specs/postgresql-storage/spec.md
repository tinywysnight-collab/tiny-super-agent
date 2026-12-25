# Spec Delta

## ADDED Requirements

### Requirement: Push workspace revision wakeups via database notifications and reuse async checkpoint pools

Workspace event subscriptions SHALL deliver an immediate initial revision snapshot upon connection, wake reactively via schema-scoped PostgreSQL commit notifications rather than sub-second idle polling, batch active sandbox-operation checks, verify live trace frame authorization in a consolidated query, and reuse loop-scoped asynchronous checkpoint connection pools across consecutive runs until database close.

#### Scenario: Deliver cross-process Worker updates via push notification and reuse the Worker async pool

- **WHEN** two browser windows subscribe to `/api/events`, an independent Worker commits a run transition in PostgreSQL, and the same Worker executes two consecutive runs before closing its store
- **THEN** each window receives its initial revision immediately on connect and receives the Worker's committed revision wakeup without waiting for a sub-second polling timer, active sandbox operations resolve in a single batched query, live frame delivery enforces immediate logout revocation, and both runs share one open asynchronous checkpoint pool.
