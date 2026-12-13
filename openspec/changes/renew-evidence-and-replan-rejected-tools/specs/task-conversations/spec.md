## ADDED Requirements

### Requirement: Replan an unexecuted native tool batch

During ordinary native collection the Worker SHALL allow one metered corrective decision for a complete proposal rejected before dispatch due to an unavailable tool or malformed JSON arguments. It SHALL keep every existing authority and resource boundary.

#### Scenario: Replace a rejected proposal

- **WHEN** a collection decision proposes an unavailable tool or invalid arguments and nothing in the batch has run
- **THEN** no proposed action runs and the next admissible decision receives concise feedback at the request tail with the failing position and reason
- **AND** the model can use available tools, discover a tool normally, ask for clarification or finish
- **AND** corrections use the original accepted history without repeating rejected arguments, fabricating receipts or extending the budget

#### Scenario: Preserve hard stops

- **WHEN** an ID is missing or duplicated, the model repeats an invalid proposal, the request is tool-free or the budget is exhausted
- **THEN** no further corrective request is granted for this decision
- **AND** denied execution, ambiguous effects, refusals, incomplete streams and protected stages keep their original handling

### Requirement: Recover an interrupted initial assessment after evidence expiry

The platform SHALL allow the initiating member to explicitly recover a failed initial assessment whose private retry record was cleared on source expiry only after restoring the same authorization and matching the original checking digest.

#### Scenario: Resume only an identical assessment

- **WHEN** a standalone task has one failed initial assessment, one native checkpoint lineage with a complete draft and an exact match for the original draft, evidence, authority and criteria after renewal
- **THEN** queue one linked initial assessment using the original model, remaining budget and existing retry machinery without replaying collection

#### Scenario: Stop when identity cannot be established

- **WHEN** authority, membership, checkpoint, receipt, draft, evidence, criteria, budget or stage eligibility fails validation
- **THEN** do not enqueue a recovery, change the failed result or run collection
