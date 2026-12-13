## ADDED Requirements

### Requirement: Navigate the current verification snapshot

The Worker SHALL present a bounded directory of authorized receipt identifiers and one-based segment ranges to the native grader alongside its first evidence tool. The directory SHALL distinguish search-only content and disclose omissions without supplying source text, executing tools or granting access. One batch SHALL allow the grader to choose a literal or an exact receipt range for each check independently of answer citations.

#### Scenario: Locate an observation without an answer citation

- **WHEN** the grader requests a complete range such as `[R37:L2-L4]` in the initial batch or as a new replacement for a gap
- **THEN** the tool returns the exact authorized lines with their check and section, alongside any literal results
- **AND** the shared limits remain 16 checks and 48 passages including automatic citations and both lookups

#### Scenario: Keep positions within authorized segments

- **WHEN** a position is malformed, unknown, blank, crosses segments, exceeds 40 lines or 2200 characters, targets a partial observation or repeats a prior check during repair
- **THEN** the lookup cannot enable a verdict, revision or fresh read
- **AND** the directory and generated metadata cannot themselves match any check

### Requirement: Assess valid partial evidence with the native rubric

After one valid batch with at least one complete check and at least one unresolved check, the grader SHALL replace only the gaps once. After a valid replacement the Worker SHALL permit a final native assessment of the delivered matches even if literal checks still miss or exceed the passage limit. This rule supersedes the complete-repair prerequisite for grading in the pending changes `improve-native-evidence-verification` and `recover-required-grader-tools`.

#### Scenario: Grade a covered answer with residual search gaps

- **WHEN** both valid searches are delivered exactly and every numbered answer section has at least one resolved check
- **THEN** the native grader can pass a fully supported answer only if all required criteria pass and no independent blocker applies
- **AND** the grader must treat missing evidence as unknown, fail unsupported claims and never use a broad sample as proof

#### Scenario: Preserve an unsupported section and allow evidence-based correction

- **WHEN** a section has no resolved check after a valid follow-up
- **THEN** an optimistic verdict remains unverified and missing evidence alone cannot establish a contradiction
- **AND** a valid native negative evaluation may identify a conflict or request one eligible tool-free correction followed by fresh evaluation with frozen criteria

#### Scenario: Bound navigation and reject invalid sequences

- **WHEN** the Worker admits grader requests
- **THEN** each round allows at most two physical requests normally or three with a valid partially matched initial batch, plus at most one metered retry for an omitted mandatory tool only
- **AND** all misses in the initial batch, invalid replacements, altered history, repeated omissions, additional searches, revoked access or exhausted budgets cannot unlock extra sends or a pass
- **AND** each send retains the existing snapshot, lease, deadline, context, usage and recovery checks

### Requirement: Report partial evidence assessments

The Worker SHALL distinguish actual assessment with unresolved checks from a blocked lookup and complete retrieval, recording only delivered receipt identifiers as checked. The interface SHALL explain the result in both supported languages without exposing source content, search terms or private reasoning.

#### Scenario: Inspect the evidence used to assess an answer

- **WHEN** a member opens the execution log after a partial assessment
- **THEN** they can identify the assessment, resolved count, remaining section numbers and actual outcome
- **AND** older records remain readable and a fresh recheck cannot inherit earlier checked receipts or gaps
