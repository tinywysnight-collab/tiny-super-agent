# interface-localization Specification

## Purpose

Users of English and Simplified Chinese can sign in, configure Agents and continue tasks. The account saves their language preference so that switching languages or returning later lets them work with the original content in a familiar interface.

## Requirements

### Requirement: English default and account language preference

The interface MUST offer English and Simplified Chinese, and show English on the first visit when no preference exists. Both the sign-in page and the signed-in user menu provide a language selector.

#### Scenario: Select Chinese on the sign-in page on the first visit

- **WHEN** a user with no saved preference first opens the sign-in page in a browser configured for Chinese, explicitly selects Simplified Chinese and signs in
- **THEN** the sign-in page initially uses English and switches to Chinese immediately after the user selects it. Signing in saves that choice to the account.

#### Scenario: Restore an account preference in another browser

- **WHEN** the account has a saved Simplified Chinese preference and the user signs in from a new browser
- **THEN** the sign-in page initially appears in English. After sign-in, the interface automatically uses the Simplified Chinese preference saved on the account.

### Requirement: Switch the interface language in place

Switching languages MUST update platform text on the sign-in, Agent configuration, Router, task and thread views, including statuses, loading states, empty states and errors. Agent names, instructions, messages, tool data and drafts retain their original text.

#### Scenario: Switch back to English while editing a draft in a thread

- **WHEN** the user creates a GitHub assistant in the Chinese interface, opens its thread, enters a draft and selects English from the user menu
- **THEN** labels and statuses switch to English immediately. The current page, thread, draft, user-entered names and message history are preserved. The next sign-in uses English.

#### Scenario: Loading and error feedback

- **WHEN** the user waits for a task or encounters a request error in either supported language
- **THEN** the platform displays loading states and error messages in that language. External material and tool return values retain their original text.

#### Scenario: Switch languages while an error is visible

- **WHEN** the page shows a system error and the user switches the interface language in place
- **THEN** the same visible error immediately appears in the newly selected language without the user having to trigger it again.

#### Scenario: Historical errors can still be translated after a retry

- **WHEN** a run fails and the user retries in the original thread and switches languages
- **THEN** the historical error uses the current interface language while the new run is queued, while it executes and after it completes. User messages and successful replies retain their original text.

### Requirement: Localize Agent reasoning settings and per-turn chat reasoning selector

The workspace UI SHALL display localized English and Simplified Chinese controls for Model Connection `protocol`, Agent `reasoning_enabled`, default `reasoning_effort`, and `approval_policy`, inline tool-approval review cards (`Approve`, `Edit arguments`, `Reject`), live tool pills, and composer `Plan / Act` mode plus **Approve & Execute Plan**, preserving selections, edited JSON drafts, and unsent messages across language switches.

#### Scenario: Switch language while adjusting per-turn reasoning effort

- **WHEN** a user opens a thread bound to an Agent with `reasoning_enabled=true`, switches the composer between `Act` and `Plan`, changes the composer's reasoning effort selector to `low`, reviews a pending tool-approval card, types an unsent draft, and switches between English and Simplified Chinese
- **THEN** all reasoning, `Plan / Act`, and tool-approval labels update immediately to the chosen language while the `low` effort selection, `Plan / Act` mode, tool-approval argument edits, and unsent composer draft remain intact.

#### Scenario: Localize model connection protocol choices without an Agent API compatibility control

- **WHEN** an administrator selects `Anthropic` or `Gemini` in the Model Connections editor with unsaved edits and opens the Agent editor (including `approval_policy` options), and an ordinary member views Model Connections and Agent details while switching between English and Simplified Chinese
- **THEN** protocol labels, `approval_policy` descriptions, endpoint hints, and protocol errors translate in place while preserving selected values and unsaved form fields, and no `api_compatibility` control appears on Agent views in either language.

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

### Requirement: Localize tool choices and file interactions in place

The live interface SHALL present new platform tool labels, sources, descriptions, model media settings, PDF delivery and extraction limits, attachment controls, delivery states, title confirmations, progress labels and safe system errors in English and Simplified Chinese. Switching language MUST preserve focus, selections, drafts, file identities, thread, original content and pending actions.

#### Scenario: Switch language during configuration and upload

- **WHEN** an administrator switches to Simplified Chinese with unsaved grants, then a member switches languages while composing with an attachment and a validation error
- **THEN** controls, limits and the visible error change in place. The same grant selection, text, valid attachment, filename and active conversation remain. The keyboard can reach removal, retry and download on desktop and narrow screens.

#### Scenario: Translate system states without changing content

- **WHEN** a member switches language while reviewing progress, a title confirmation, an unavailable tool and a delivered report
- **THEN** system labels and actions change immediately. User and Agent prose, proposed title, identifiers, external labels and downloaded bytes remain identical. No duplicate request, confirmation or delivery occurs.

#### Scenario: Explain PDF delivery and missing text in both languages

- **WHEN** a member reviews Read file, inspects a model connection or views a system notice for a PDF read in English and Simplified Chinese
- **THEN** Read file explains permitted scope. Model connections shows a separate image switch and the PDF choices Disabled, Extract text only and Send original PDF. Help explains that disabling blocks uploads, extraction sends only text to the model and cannot interpret pictures, and original delivery sends the whole file and may recover with text after rejection.
- **AND** platform notices distinguish missing text, incomplete coverage, continuation and extraction failure where applicable. They suggest a searchable PDF or transcription for image-only pages. The language switch preserves settings, page numbers, offsets, filenames, file contents, drafts and conversation text.

#### Scenario: Explain unsupported uploads at the point of selection

- **WHEN** a member selects an unsupported file or sends a previously staged file after the connection changed
- **THEN** an accessible inline error names the affected file and type. For a known target it identifies the selected model and blocked type, for example “This model does not accept PDF uploads. Remove the PDF or choose an Agent that accepts it.” The message for a fixed thread offers removal or contacting an administrator.
- **AND** a Router conflict reports that no available Agent accepts all the selected files. A missing file-read grant, a disabled input type, a provider rejection after submission and an unreadable text layer have distinct explanations and recovery actions. An automatic recovery reports what was actually delivered.
- **AND** switching languages translates the active error without clearing the draft or changing the selected files. Correcting the error clears only the resolved notice and re-enables sending when every selection is valid.

### Requirement: Localize multi-Agent thread roster, stage indicators, and handoff controls

The workspace UI SHALL localize multi-Agent selection on new tasks, `+ Invite Agent` and roster removal controls, `@handle` autocomplete captions, speaker and handoff badges, parallel/sequential stage progress banners, `max_hops` autonomous-limit notices, and per-Agent wait/rerun labels in English and Simplified Chinese. Switching languages MUST update all system labels in place while preserving drafts, selected `@mentions`, Agent names, `@handle`s, and message prose.

#### Scenario: Switch languages while managing thread Agents, parallel stages, and pending peer questions

- **WHEN** a member opens a multi-Agent thread with an active or completed parallel stage, one peer waiting on `ask_user`, an autonomous `max_hops` boundary notice, and an unsent composer draft containing `@architect`, then switches between English and Simplified Chinese
- **THEN** roster headings, invite/remove buttons, stage status badges, handoff captions, `max_hops` guidance, and per-Agent question/rerun chrome update immediately in place while `@handle` identifiers, Agent display names, message text, untranslated `ask_user` options, and the unsent `@architect` draft remain intact.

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

### Requirement: Explain sandbox authority and recovery in both interface languages

The live UI SHALL present profile and execution controls, project assignment and visibility, script review, lifecycle state, access errors and recovery options in English and Simplified Chinese. Language changes MUST preserve the selected thread, assignments, draft, inputs, pending operations and user content. A participant row SHALL distinguish the current assignment and compute state from run activity and unassigned history.

#### Scenario: Switch language during a project handoff
- **WHEN** a member switches from English to Simplified Chinese during a wait and back after a rebuild
- **THEN** localized controls explain shared access, current state, last rebuild, lost temporary dependencies and how to resume. Drafts, file names, paths, shell output, scripts and existing history remain unchanged. No action is replayed.

#### Scenario: Distinguish recycling from data deletion
- **WHEN** an owner inspects the controls for an idle project and a member without management rights opens the same thread
- **THEN** both languages explain which action preserves files, which removes them, why execution could be blocked, and what an unknown outcome means. Only the owner has destructive controls and cancelling confirmation changes nothing.

#### Scenario: Tell waiting for first use from sleeping
- **WHEN** an eligible participant has no assignment, an unused assignment, an active instance or a recycled generation
- **THEN** the card distinguishes disabled for this thread, waiting for first use, running with its idle cutoff and sleeping with retained files. Starting, stopping, inspection, paused access, missing storage and deletion each explain their consequence. Inapplicable actions are absent. Authorized tabs automatically reflect reassignment, background cleanup and profile availability without a new message or manual reload. Inaccessible projects never trigger a session update.
- **AND** a shared participant sees the current scope. Only the owner can change assignments or manage the affected project. History and advanced actions do not obscure the current state.

#### Scenario: Explain a model or web failure before sandbox startup
- **WHEN** a model waits, retries after a timeout, fails with HTTP 503, or returns a tool request that encounters a denied web destination
- **THEN** the thread identifies the affected model or web tool and distinguishes retries from terminal errors. The environment stays waiting for first use if no sandbox operation began. A web refusal never implies that sandbox networking blocked the page.
- **AND** a run that completed after a tool failure remains completed. Its failed tool receipt remains visible without disclosing a private query, IP or credential.

#### Scenario: Explain sandbox activity accurately
- **WHEN** an authorized operation starts compute, runs a command or finishes
- **THEN** the UI uses current evidence for startup and execution. It shows installation only for a recognized dependency installation. An ambiguous shell command receives a generic running status. A terminal event, replay or thread switch cannot leave stale progress or expose command text. Overlapping Runs and calls keep distinct activity. Staging alone never implies execution. Compound commands always get a generic label.
- **AND** after reconnecting, both the owner and authorized members see progress only for the current operation, Run attempt and project generation. A superseded phase disappears even when an operation ID is reused.
- **AND** switching languages during a pending operation preserves the selected thread, unsent text, participant choices and confirmation state. It does not repeat a mutation.

### Requirement: Localize image connection controls, inline image previews, and download actions

The workspace UI SHALL localize Model Connection `kind` (`Chat` vs `Image generation`), Agent `image_model_connection` and `max_image_calls` controls, `generate_image` status/error notices, and exported thread image preview cards (zoom and Download actions) in English and Simplified Chinese. Switching languages MUST update system labels in place while preserving unsaved form inputs, active threads, unsent drafts, open previews, and filenames.

#### Scenario: Switch languages while configuring an image connection and previewing an exported image

- **WHEN** an administrator edits a `kind="image"` connection and an Agent's `image_model_connection` with unsaved changes, and a thread member opens an exported PNG's zoom preview with an unsent reply draft while switching between English and Simplified Chinese
- **THEN** connection purpose badges, Agent image-model labels, preview/close/download controls, and image-limit error notices switch immediately to the selected language while preserving unsaved configuration fields, the open image preview, original filenames, and the unsent draft.

### Requirement: Localize decision model connection controls and badges

The `#models` governance view SHALL localize `kind="decision"` labels, Gemini protocol lock guidance, and workspace decision-default badges in English and Simplified Chinese, preserving unsaved form inputs across in-place language switches.

#### Scenario: Switch languages while editing a decision model connection

- **WHEN** an administrator selects the `decision` connection kind in `#models`, enters a name and `gemini-decision-2` model identifier, and toggles the workspace language between English and Simplified Chinese
- **THEN** the connection kind badge, Gemini protocol lock notice, and workspace decision-default checkbox re-render in the chosen language while keeping the unsaved draft values intact and hiding inapplicable media and context-window fields.

### Requirement: Localize embedding model controls and the workspace memory governance view

The `#models` view SHALL localize `kind="embedding"` labels, protocol options (`OpenAI` and `Gemini`), auto-reuse status hints, and workspace embedding-default badges in English and Simplified Chinese, and the `#memory` workspace view SHALL localize scope tabs (`My Memory`, `Agent Memory`, `Workspace Memory`), active retrieval mode badges, file editors, hybrid search controls, and delete/clear confirmations while preserving unsaved drafts and search inputs across language switches.

#### Scenario: Switch languages while configuring an embedding connection and editing memory files

- **WHEN** an administrator selects `kind="embedding"` in `#models` with unsaved fields, then opens `#memory`, types an unsaved Markdown edit in `/memory/user/AGENTS.md` and a hybrid search query, and switches the interface between English and Simplified Chinese
- **THEN** `#models` embedding labels/badges and `#memory` scope tabs, retrieval mode indicators, editor actions, and search headers update immediately in place while preserving unsaved form inputs, the unsaved Markdown memory draft, and the search query text.

### Requirement: Localize the evaluation workspace, trace harvesting, and Agent rollout controls

The `#evals` view, Trace Explorer and thread "Save as Eval Case" controls, `#edit/{id}` release-mode selector, and `#agent/{id}` Version & Rollout panel SHALL render localized English and Simplified Chinese labels, `pass^k` metrics, canary/rollback notices, and rollout validation errors while preserving `seed_files`, `recorded_tools`, extra assertions, unsaved drafts, and CJK IME composition buffers across refreshes and language switches.

#### Scenario: Switch languages while authoring an evaluation case and adjusting Agent canary rollout

- **WHEN** an administrator opens `#evals`, edits an existing seeded or harvested case without losing `seed_files`, `recorded_tools`, or extra assertions (including during live WebSocket refreshes and CJK IME composition), views an A/B report, opens `#edit/{id}` on a staged `0%` draft to promote it, and switches the workspace language between English and Simplified Chinese
- **THEN** navigation items, seed-pack headings, candidate inbox badges, `pass@k` / `pass^k` comparison headers, release-mode choices, canary/rollback controls, and rollout validation notices translate immediately in place while preserving `seed_files`, `recorded_tools`, extra assertions, active draft promotion controls, and unsaved form or IME inputs.
