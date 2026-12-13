## ADDED Requirements

### Requirement: Admit native grading file calls without a fixed batch count

The Worker SHALL admit valid native read-only file proposals for any task during initial assessment and recheck without a fixed per-response or cumulative file operation count. The prompt SHALL omit the former count limit. This supersedes "Reject an oversized single batch before dispatch" in `scale-native-grader-budget` and "Reject a batch beyond the inspection limit" and the batch-size rejection clause in `recover-native-grader-calls`. Existing historical failure labels remain readable.

#### Scenario: Inspect more than sixteen files in one response

- **WHEN** a grader requests 18 or more valid inspections in one response during an inspection step
- **THEN** the native graph accepts the complete batch as one model decision, preserves each call and result identity and permits subsequent inspection or scoring within the existing limits
- **AND** only delivered source text can support a verdict

#### Scenario: Reject invalid operations anywhere in a large batch

- **WHEN** a later call has invalid arguments, a duplicate identity, an unavailable operation or an incompatible verdict
- **THEN** the entire proposal is rejected before dispatch with the original specific diagnostic and recovery policy
- **AND** verdict-only closure, access, output, context, time, request and input allowances still apply

#### Scenario: Retry a previously interrupted recheck

- **WHEN** the initiating member retries a saved recheck following a historical batch rejection
- **THEN** use the saved correction, model and authorized evidence with the remaining cumulative allowance and normal round rules
- **AND** skip collection, external business operations, initial grading and revision
