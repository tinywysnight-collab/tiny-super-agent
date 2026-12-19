# Model connections

## ADDED Requirements

### Requirement: Declare supported media inputs per model connection revision

Administrators SHALL be able to declare image and PDF input independently through an optional `input_media` selection on a model connection. Existing and new connections default to text only. Edits publish a revision and omitted settings retain their values. Each accepted run pins its connection revisions, and the Worker MUST verify target capability on every dispatch attempt, including fallback, summarization and resumed runs.

#### Scenario: Enable image input without enabling PDF

- **WHEN** an administrator enables only `image`, saves an unrelated edit without the field and later adds `pdf` while an image-only run is active
- **THEN** the active run retains image-only support across its remaining turns, the next accepted user message or rerun binds the updated revision, and ordinary members can view but cannot edit the setting.

#### Scenario: Avoid incompatible media dispatch

- **WHEN** a text-only connection encounters a media read, a provider rejects its declared format or fallback selects a connection without the required capability
- **THEN** known-incompatible endpoints receive no media. The Agent receives a safe limitation with the file reference and can request a text alternative. An explicit format rejection suppresses automatic resubmission of that payload and cannot produce a claim that the file was understood.
