# interface-localization Specification Delta

## MODIFIED Requirements

### Requirement: Localize Watchdog diagnostics, recovery controls, and trace filters

The workspace UI SHALL localize `#observability` Worker mode and 24-hour Watchdog cards, Trace Explorer and execution/step table Watchdog filters and badges, `Execution log` reasons, and system-generated Watchdog wait banners and recovery buttons (`Continue`, `Finish with available evidence`) in English and Simplified Chinese, submitting canonical option values while preserving drafts and untranslated `ask_user` options.

#### Scenario: Switch languages in place on a Watchdog pause without altering ask_user options

- **WHEN** an active-supervision task enters `waiting` on a Watchdog pause alongside another thread waiting on a model-authored `ask_user` question with custom options, and the member types an unsent custom reply draft and switches between English and Simplified Chinese
- **THEN** the Watchdog diagnosis banner, evidence link caption, and `Continue` / `Finish with available evidence` button labels switch immediately to the selected language (submitting the canonical English instruction if clicked) while preserving the unsent draft, whereas the `ask_user` thread retains its original untranslated option text.

### Requirement: Present tool descriptions in both languages

Every system capability group (`files_read`, `files_write`, `web`, `collaboration`, `conversation`), external tool, and server resource permission SHALL have a localized name and functional description visible on the new, edit and read-only Agent screens. The interface MUST preserve third-party descriptions as supplied, localize their surrounding labels and missing-description fallback, and keep identifiers and checkbox states stable on a language change.

#### Scenario: Compare tool descriptions on a phone and desktop

- **WHEN** an administrator switches language after clearing `web` and a member opens the saved definition on a phone
- **THEN** both can read what each capability group and external tool does without hovering, including its covered operations, data scope and material effects. `web` stays unchecked and third-party text remains unchanged, with no clipped descriptions or horizontal scrolling.

#### Scenario: Preserve visible tool state while redrawing the form

- **WHEN** an administrator changes a system capability group and an MCP selection, switches languages and receives a catalog refresh before saving
- **THEN** all five capability groups retain their states. The four automatic core runtime operations (`tool_search`, `context_info`, `write_todos`, `compact_conversation`) stay absent from individual checkboxes in both languages. Focus, other fields and external selections survive. New external choices start unchecked.
- **AND** the warning about clearing all system capability groups follows the active language. Actual internal calls still have localized labels in authorized execution records.

### Requirement: Distinguish peer waits from member actions in both languages

The live workspace SHALL identify the waiting caller and its requested peers, show progress, continuation, cancellation and safe errors in English and Simplified Chinese, and reserve reply or consent controls for actual member actions. Switching languages SHALL preserve the thread, draft, selected mentions, answers and Agent-authored text.

#### Scenario: Follow a peer question while the caller waits

- **WHEN** Architect awaits two peers, Perf has finished, Security asks for a city and the member switches languages with an unsent draft
- **THEN** the member sees who is waiting on whom and which response is outstanding. Only Security has a question control. The question, options, handles, draft and selected mentions retain their content. After an answer, progress and resumption appear without a second prompt.

#### Scenario: Answer the caller during a consultation

- **WHEN** the waiting caller also asks a genuine question and a member changes languages before and after answering it
- **THEN** both languages show peer progress separately from the one actionable question. The accepted answer removes its control while unresolved peer progress remains. Reloading cannot recreate the control.

#### Scenario: Act on a mixed question regardless of thread status or roster size

- **WHEN** a peer is running or the caller is awaiting peers with a pending rename confirmation, or the last peer leaves before the caller's question is answered
- **THEN** the creator can confirm the exact title from the visible card during either state. A permitted member can still answer the remaining caller by question ID on a one-Agent roster. Each action appears once in both languages and disappears after settlement. No internal wait receives a reply control.

#### Scenario: Inspect cancelled and failed requests in either language

- **WHEN** a member reopens a cancelled wait or a wait with a failed peer and switches between English and Simplified Chinese
- **THEN** the thread and execution log translate the system status and safe reason in place. Identifiers and authored content stay unchanged. A closed wait has no live controls and changing language sends no new request.

#### Scenario: Explain the built-in helper on Agent screens

- **WHEN** an administrator edits an Agent and a member inspects its saved definition in both languages
- **THEN** the `collaboration` capability group description explains the built-in `general-purpose` helper and multi-Agent thread coordination. No specialist selector, per-Agent Watchdog selector, or empty specialist section appears. Existing capability-group choices and unsaved edits survive a language switch.
