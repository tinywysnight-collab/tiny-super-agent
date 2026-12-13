## ADDED Requirements

### Requirement: Identify frozen rubric criteria consistently on recheck

The Worker SHALL give each original check an unambiguous short identifier within the frozen ordered list for a second evaluation. The grader SHALL receive the complete original criteria and the same task and plan obligations. This representation SHALL preserve the native iteration count, evidence checks, authorization, budgets and request limits for every task.

#### Scenario: Evaluate a correction using short identifiers

- **WHEN** a correction follows a valid first evaluation with descriptive names and any required task or plan checks
- **THEN** each short identifier refers to one exact original check, and a complete ordered response receives the ordinary native verdict
- **AND** only an evidence-supported passing verdict can publish the correction, with the existing public criterion labels

#### Scenario: Resume an existing correction on a replacement Worker

- **WHEN** the initiating member requests an eligible recheck saved with original full names
- **THEN** the Worker derives the same references from the saved list, evaluates the retained correction at iteration two and charges only the requested stage against the original allowance
- **AND** it accepts the exact ordered full list for compatibility and preserves the original private names on a recoverable failure

#### Scenario: Reject a changed or ambiguous list

- **WHEN** an evaluation omits, adds, repeats, reorders, renames or mixes identifiers and original descriptions, or the saved list conflicts with the required checks
- **THEN** the system cannot publish the correction or issue a passing decision
- **AND** a platform identity mismatch records a bounded diagnostic without names, descriptions, feedback or private text and creates no extra model call

#### Scenario: Retain a negative decision and enforce recovery rights

- **WHEN** a valid second evaluation has a failing criterion
- **THEN** the Worker preserves the original draft and records the negative evaluation without another revision or manual retry for that decision
- **AND** an unauthorized or stale retry cannot spend tokens or access private grading state
