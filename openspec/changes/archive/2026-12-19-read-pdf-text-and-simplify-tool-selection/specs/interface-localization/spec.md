# Spec Delta

## MODIFIED Requirements

### Requirement: Present tool descriptions in both languages

Every member-facing system tool and server resource permission SHALL have a localized name and functional description visible on the new, edit and read-only Agent screens. The interface MUST preserve third-party descriptions as supplied, localize their surrounding labels and missing-description fallback, and keep identifiers and checkbox states stable on a language change.

#### Scenario: Compare tool descriptions on a phone and desktop

- **WHEN** an administrator switches language after clearing Web fetch and a member opens the saved definition on a phone
- **THEN** both can read what each tool does without hovering, including its data scope and material effects. Web fetch stays unchecked and third-party text remains unchanged, with no clipped descriptions or horizontal scrolling.

#### Scenario: Preserve visible tool state while redrawing the form

- **WHEN** an administrator changes a system choice and an MCP selection, switches languages and receives a catalog refresh before saving
- **THEN** all 17 visible system choices retain their states. The six internal operations stay absent from Agent screens in both languages. Focus, other fields and external selections survive. New external choices start unchecked.
- **AND** the warning about clearing all system grants follows the active language without naming the internal tools. Actual internal calls still have localized labels in authorized execution records.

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
