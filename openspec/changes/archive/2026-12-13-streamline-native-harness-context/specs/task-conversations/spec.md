## ADDED Requirements

### Requirement: Keep recoverable context and explain its cost
The native Worker SHALL prefer references for older recoverable bodies before expensive history reduction and report estimated input components separately from provider usage.

#### Scenario: Recover an old passage
- **WHEN** a long task accumulates saved evidence
- **THEN** old recoverable content may leave active context while its authorized source remains readable and recent batches remain protected
- **AND** the execution log shows localized size estimates without adding private text or changing metering

### Requirement: Guide unfinished investigations before protected delivery
The Worker SHALL guide long tasks to maintain working notes and expose actionable remaining work before forced delivery. It MUST preserve existing evidence and revision limits.

#### Scenario: Use a remaining opportunity
- **WHEN** evidence coverage stalls twice with incomplete work
- **THEN** the model can identify an outstanding window or finish with limitations, update its current plan and consult working notes
- **AND** a new search hit counts once across saved items and original source lines, while rereads and note edits alone do not create evidence credit

#### Scenario: Explain a protected or unsuccessful grade
- **WHEN** evaluation encounters protected delivery, failed sources or incomplete checks
- **THEN** the execution log distinguishes revision blockers from the grading outcome without exposing source content
- **AND** eligible corrections continue through the existing bounded rubric recheck
