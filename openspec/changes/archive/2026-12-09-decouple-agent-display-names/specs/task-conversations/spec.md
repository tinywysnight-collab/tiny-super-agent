# Agent identity in conversations

## ADDED Requirements

### Requirement: Routing and historical records after an Agent rename

The platform MUST dispatch tasks with a selected target by workspace Agent ID and resume them with their bound ID and configuration version. The current interface uses the latest display name. Published message bodies and execution events retain the content recorded at the time.

#### Scenario: Resume a waiting task after renaming its Agent

- **WHEN** an Agent waiting for a city is renamed and the user reopens the original thread from its Router card or the task list and replies with “Shanghai”
- **THEN** the task list, the card in the parent conversation and the task thread heading show the new name. The reply continues with the same task, thread, Agent ID and bound version. The previously posted mention, the question text and the names in existing logs retain their original wording.

#### Scenario: Select a candidate before a rename and submit after it

- **WHEN** the user selects Agent A from the candidate menu, A is renamed before submission and Agent B then adopts A's old name
- **THEN** the selected assignment still submits A's ID. A newly opened candidate menu shows current names. A unique @name typed without selecting a candidate resolves to the current display name. If it is unknown or ambiguous, the user is prompted to select again.

#### Scenario: Rename during automatic dispatch or a retry

- **WHEN** Router has recorded the candidate versions and an Agent is renamed during selection, or an already selected task is retried after a rename
- **THEN** dispatch or retry still uses the original candidate IDs and the determined version. The rename creates no second task. An authorized member opening the task sees the current display name of the same Agent.
