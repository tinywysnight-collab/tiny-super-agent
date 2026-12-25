# Spec Delta

## ADDED Requirements

### Requirement: Pin GitHub pagination links to the configured API origin

Before following a `Link: <...>; rel="next"` pagination URL while polling a GitHub Channel, the Worker SHALL verify that the target URL uses the exact scheme and authority of the configured GitHub API endpoint and SHALL ignore ambient proxy environment variables, treating cross-origin pagination headers as malformed upstream responses without forwarding the stored PAT.

#### Scenario: Refuse cross-origin pagination links without leaking the Channel PAT

- **WHEN** an upstream GitHub feed page returns a `Link: <https://attacker.example/next>; rel="next"` header (or a mismatched port or scheme) during windowed polling
- **THEN** the Worker aborts the poll as a transient upstream validation failure without sending any request or `Authorization: Bearer` header to the foreign origin and leaves the Channel cursor unchanged.
