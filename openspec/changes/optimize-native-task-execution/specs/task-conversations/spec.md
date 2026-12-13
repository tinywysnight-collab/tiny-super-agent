## ADDED Requirements

### Requirement: Native task guidance for independent reads and working notes
The system SHALL guide the primary agent and its general-purpose delegates to request known independent authorized reads in one model turn where useful, keep dependent operations ordered, and use native private files and todos to retain progress on long tasks. Guidance SHALL be domain independent and SHALL preserve native scheduling, tool selection, isolation and recovery.

#### Scenario: Independent and dependent information requests
- **WHEN** an agent can read two records independently and needs their results for a later action
- **THEN** the agent receives guidance to group the reads and wait for the required results before the later action
- **AND** access checks, ordered receipts and individual tool budgets apply to each operation

#### Scenario: Continue from private working notes
- **WHEN** work continues after a long investigation with existing notes
- **THEN** the agent is guided to consult the relevant notes before repeating settled work and to update progress at milestones
- **AND** notes remain private to their native scope and confer no evidence or permissions

### Requirement: Reuse of identical immutable read windows
The system SHALL reduce redundant verbose immutable saved-result windows in eligible older outbound history by referring to recoverable content. It SHALL preserve the recent two complete tool batches, tool pairings, provider reasoning, stored transcript and native summary boundaries. Unrelated turns SHALL keep a stable prefix between clearing triggers.

#### Scenario: Repeated inspection of an immutable result
- **WHEN** the same verbose saved window is read again after the earlier batch is outside the protected recent history
- **THEN** eligible redundant older content is replaced by a recoverable reference and the newer window remains intact
- **AND** other results in the earlier batch remain intact unless independently eligible for clearing

#### Scenario: Different or untrusted windows
- **WHEN** reads differ by path, range or content, lack a recoverable source, are mutable or failed, or occur only in protected batches
- **THEN** duplicate clearing leaves those results unchanged

### Requirement: Bounded streaming transport for native verification
The system SHALL collect streaming grading responses under first-output, inactivity and total deadlines bounded by the remaining task time, and accept complete compatible JSON. Only complete usable responses SHALL enter the native rubric flow. The system SHALL retain authorization, request and correction limits, budget admission, cancellation and privacy, and account for received usage once per physical request.

#### Scenario: Streaming lookup and verdict
- **WHEN** the grading provider streams fragmented function calls for an authorized lookup and then a verdict
- **THEN** each completed response is assembled once for the native grader and meaningful text, reasoning or function fragments count as progress
- **AND** provider reasoning from a lookup is replayed only to the matching next step of the same evaluation
- **AND** the grader receives the ordered criterion prefixes and a search-complete cue without relaxing frozen criterion checks
- **AND** no new external tools or retry allowance is introduced

#### Scenario: Slow, stalled or incomplete grading
- **WHEN** initial output is missing, progress stops, the total deadline expires or a stream terminates without a usable result
- **THEN** the run records safe phase diagnostics and any reported usage once without accepting partial output
- **AND** heartbeat frames cannot extend the deadline and existing verification failure and recovery rules apply

#### Scenario: Compatible JSON and restricted evidence
- **WHEN** a provider returns complete JSON or a grading request exceeds allowed evidence access, budget or attempts
- **THEN** valid complete JSON follows the same native evaluation flow and restricted operations remain blocked
- **AND** a replacement Worker grading a frozen candidate honors the connection's previously negotiated non-streaming mode
- **AND** raw provider chunks, private reasoning and evidence are absent from user-visible diagnostics
