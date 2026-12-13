## ADDED Requirements

### Requirement: Correct missing MCP inputs before remote execution

The platform SHALL check required model-supplied fields against the selected MCP tool schema before an external operation. It SHALL preserve the native scheduling, bound permissions, approvals and budget checks. A rejected call SHALL give the model safe corrective feedback and a separate diagnostic without creating a failed remote observation or pending effect.

#### Scenario: Correct an incomplete read

- **WHEN** an authorized model requests a read with a missing required field
- **THEN** the server receives no request for that call and the model can correct the missing input on its next turn
- **AND** a corrected request follows ordinary authorization and accounting and produces its own receipt

#### Scenario: Keep operation boundaries and server-provided values

- **WHEN** a batch includes valid siblings, an incomplete mutation or an unavailable tool
- **THEN** a local rejection cannot dispatch the mutation, create an uncertain external write, grant access or reveal hidden tool definitions
- **AND** a present false or zero value is not missing, platform-supplied idempotency inputs remain platform-owned and independent valid calls retain their normal ordering
- **AND** diagnostics exclude argument values, raw server messages and credentials
