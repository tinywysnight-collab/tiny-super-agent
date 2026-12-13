## ADDED Requirements

### Requirement: Renew continuing evidence authorization

The Worker SHALL attempt to renew expiring OAuth access for retained MCP evidence at native execution and evaluation boundaries using the original member's refresh grant. A successful renewal of the same grant SHALL preserve receipt continuity and use fresh credentials on later remote calls.

#### Scenario: Access expires during an assessment

- **WHEN** an eligible access token expires before a decision or while grading, revising or rechecking
- **THEN** renew and revalidate the original grant before further use and publication without repeating the model decision or source operation
- **AND** a clean renewal keeps the same receipt authority and the refreshed session replaces stale transport credentials

#### Scenario: Renewal cannot establish continuity

- **WHEN** a grant is removed, replaced, rejected, changes scope or cannot be refreshed after expiry
- **THEN** no stale result is disclosed and no newer credential is overwritten or removed by a stale refresh
- **AND** authorization remains scoped to the original workspace and executing member with no credential contents in logs
