## ADDED Requirements

### Requirement: Preserve loaded MCP operations across history reduction

The native Worker SHALL keep successfully loaded MCP operations available in their own execution context while they remain eligible, even when the provider receives a reduced history. Discovery SHALL remain separate from execution authorization.

#### Scenario: Continue using a loaded operation after reduction

- **WHEN** a successful directory read falls outside the retained turns during semantic summarization or degraded reduction
- **THEN** the next decision and later decisions can use the same operation without a new directory read
- **AND** the outbound history stays reduced, each eligible schema appears once and execution still produces normal receipts

#### Scenario: Recover availability within the originating context

- **WHEN** a compacted context resumes from a checkpoint or an isolated subagent continues working
- **THEN** that context retains its own successful discoveries under the currently bound catalog
- **AND** a separate task, parent or sibling gains no availability from another context's reads

#### Scenario: Keep unavailable operations closed

- **WHEN** a directory read fails, a summary mentions a tool, the selected catalog loses an operation or a tool-free response is required
- **THEN** history reduction cannot use that condition to enable the operation
- **AND** ordinary authorization, audit, request limits and direct binding for small catalogs remain in effect
