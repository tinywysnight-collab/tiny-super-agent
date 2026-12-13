## ADDED Requirements

### Requirement: Match each native grading allowance to effective main turns

For a newly frozen draft the Worker SHALL set each grading round's maximum total model requests to the greater of four and the number of effective main Agent turns in the current run. The verdict MUST count toward this total. This rule supersedes the half-turn calculation in `scale-native-grader-budget` and the 13-request example for 32 turns in `separate-native-stage-budgets`.

#### Scenario: Match the completed main work with a four-request minimum

- **WHEN** the main Agent completes 1, 3, 4, 5, 17, 27, 32 or 64 effective turns
- **THEN** each grading round allows up to 4, 4, 4, 5, 17, 27, 32 or 64 total requests respectively
- **AND** a successful tool decision, a parallel batch or a final answer counts once while child work, failed or incomplete attempts, compaction, grading and revision do not increase the allowance

#### Scenario: Reserve the last request for the verdict

- **WHEN** a grader inspects evidence, requests a correction of a tool call or submits a verdict
- **THEN** it may finish early and every physical model request consumes one slot in that round
- **AND** at the final slot only the verdict is available, the notice shows one usable step and an extra inspection cannot execute or extend the round
- **AND** authorization, lease, cooldown, context, cumulative input, shared ceilings and time may restrict requests earlier

#### Scenario: Keep each frozen allowance across recovery and recheck

- **WHEN** a Worker resumes grading or a permitted correction leads to a recheck
- **THEN** prior reservations stay charged to their own round and the recheck receives a fresh allowance at the same frozen ceiling without restoring spent input
- **AND** older drafts retain their stored ceiling, including 13, or four requests if none was stored
