# Interface localization

## ADDED Requirements

### Requirement: Present tool descriptions in both languages

Every system tool and server resource permission SHALL have a localized name and functional description visible on the new, edit and read-only Agent screens. The interface MUST preserve third-party descriptions as supplied, localize their surrounding labels and missing-description fallback, and keep identifiers and checkbox states stable on a language change.

#### Scenario: Compare tool descriptions on a phone and desktop

- **WHEN** an administrator switches language after clearing Web fetch and a member opens the saved definition on a phone
- **THEN** both can read what each tool does without hovering, including its data scope and material effects. Web fetch stays unchecked and third-party text remains unchanged, with no clipped descriptions or horizontal scrolling.

### Requirement: Localize tool choices and file interactions in place

The live interface SHALL present new platform tool labels, sources, descriptions, model media settings, attachment controls, delivery states, title confirmations, progress labels and safe system errors in English and Simplified Chinese. Switching language MUST preserve focus, selections, drafts, file identities, thread, original content and pending actions.

#### Scenario: Switch language during configuration and upload

- **WHEN** an administrator switches to Simplified Chinese with unsaved grants, then a member switches languages while composing with an attachment and a validation error
- **THEN** controls, limits and the visible error change in place. The same grant selection, text, valid attachment, filename and active conversation remain. The keyboard can reach removal, retry and download on desktop and narrow screens.

#### Scenario: Translate system states without changing content

- **WHEN** a member switches language while reviewing progress, a title confirmation, an unavailable tool and a delivered report
- **THEN** system labels and actions change immediately. User and Agent prose, proposed title, identifiers, external labels and downloaded bytes remain identical. No duplicate request, confirmation or delivery occurs.
