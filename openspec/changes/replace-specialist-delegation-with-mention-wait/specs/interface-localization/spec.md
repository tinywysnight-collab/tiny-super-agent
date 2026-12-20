# Interface localization changes

## ADDED Requirements

### Requirement: Distinguish peer waits from member actions in both languages

The live workspace SHALL identify the waiting caller and its requested peers, show progress, continuation, cancellation and safe errors in English and Simplified Chinese, and reserve reply or consent controls for actual member actions. Switching languages SHALL preserve the thread, draft, selected mentions, answers and Agent-authored text.

#### Scenario: Follow a peer question while the caller waits

- **WHEN** Architect awaits two peers, Perf has finished, Security asks for a city and the member switches languages with an unsent draft
- **THEN** the member sees who is waiting on whom and which response is outstanding. Only Security has a question control. The question, options, handles, draft and selected mentions retain their content. After an answer, progress and resumption appear without a second prompt.

#### Scenario: Inspect cancelled and failed requests in either language

- **WHEN** a member reopens a cancelled wait or a wait with a failed peer and switches between English and Simplified Chinese
- **THEN** the thread and execution log translate the system status and safe reason in place. Identifiers and authored content stay unchanged. A closed wait has no live controls and changing language sends no new request.

#### Scenario: Explain the built-in helper on Agent screens

- **WHEN** an administrator edits an Agent and a member inspects its saved definition in both languages
- **THEN** the `task` description explains the built-in helper. No specialist selector or empty specialist section appears. Existing tool choices, the internal tool visibility rule and unsaved edits survive a language switch.
