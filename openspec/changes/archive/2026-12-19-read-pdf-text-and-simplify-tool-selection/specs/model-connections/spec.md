# Spec Delta

## MODIFIED Requirements

### Requirement: Declare supported media inputs per model connection revision

Only administrators SHALL set optional `input_media` per connection. Image and PDF uploads default to disabled. PNG and JPEG share one switch. PDF has three exclusive choices, Disabled, Extract text only and Send original PDF. Edits publish revisions and preserve omitted settings. Each accepted run pins its revisions. The Worker MUST check the actual target on every attempt, including fallback, summarization and resumed runs.

#### Scenario: Enable image input without enabling PDF

- **WHEN** an administrator enables only `image`, saves an unrelated edit without the field and later adds `pdf` while an image-only run is active
- **THEN** the active run retains image-only support across its remaining turns, the next accepted user message or rerun binds the updated revision, and ordinary members can view but cannot edit the setting.

#### Scenario: Choose upload permissions in Model connections

- **WHEN** an administrator opens Platform, selects Model connections and creates a connection without changing its media settings
- **THEN** image input is unchecked and PDF is Disabled. The two controls are independent. A connection without a media declaration, including an environment-only model, allows neither. Neither model names nor earlier successful requests enable uploads.
- **WHEN** the administrator edits a connection and saves
- **THEN** the list and reopened editor reflect the saved choices. Ordinary members can inspect the choices but cannot change them. Existing `image` and `pdf` flags retain image and original PDF permissions. Missing PDF permission stays Disabled.
- **AND** `pdf_text` authorizes local text only. A request containing both `pdf` and `pdf_text` or an unknown value fails with HTTP 422 without publishing a revision. An empty list disables both inputs.

#### Scenario: Try the original PDF before local extraction

- **WHEN** an administrator selects Send original PDF and the assigned Agent performs an authorized read
- **THEN** the first eligible request includes the complete original, even if it has no embedded text, with no extracted duplicate. An accepted request triggers no automatic second request. Transport acceptance alone does not establish that the contents were understood.
- **WHEN** the administrator instead selects Extract text only
- **THEN** only bounded local text or an extraction limitation reaches the model. The original never reaches the provider in this mode. If PDF is Disabled, neither representation may be supplied.

#### Scenario: Avoid incompatible media dispatch

- **WHEN** a text-only connection encounters a media read, a provider rejects its declared format or fallback selects a connection without the required capability
- **THEN** each attempt excludes unsupported binary inputs. Disabled media produce an explicit, file-specific error visible to the member. The platform never infers permission to extract PDF text from a missing flag or silently presents a partial result as complete.
- **AND** an explicit native format rejection shows a delivery error and permits one disclosed text-only recovery for that turn. A PDF permitted for original delivery can supply a local text window or a limitation. A rejected image gets a separate limitation. The rejected binary is never automatically resent on that turn. Ordinary provider errors retain their existing retry and fallback policy.

#### Scenario: Choose the representation for the actual target

- **WHEN** a model reads a PNG and a PDF together and a provider switch changes the target
- **THEN** a compatible fallback receives one permitted representation per requested file, preserving call order and one receipt per read. A switch can reduce original PDF delivery to text only. It cannot escalate a text-only PDF read to sending the original.
- **AND** a fallback that cannot handle the complete requested set receives no partial request. The run reports an actionable delivery error if no eligible target remains. A fallback cannot make an unsupported primary eligible for a new upload.

## ADDED Requirements

### Requirement: Account for transient PDF text without retaining a copy

The platform SHALL deliver local PDF text only to the model attempt answering the authorized read and account for the actual input representation within the run budget. Diagnostics MUST distinguish reference lookup, native delivery, local text, partial coverage and unavailability without recording the extracted body.

#### Scenario: Protect document content across turns and traces

- **WHEN** a PDF contains a unique marker absent from the question and model output, and the model receives the text and later continues without another read
- **THEN** the marker occurs only in the original file and the intended transient request. It is absent from later unrelated inputs, routing, evaluation, summarization, checkpoints, tool receipts, progress, event exports, traces and logs.
- **AND** diagnostic metadata can establish the actual mode and coverage per attempt. A new explicit read can retrieve another window after a restart.

#### Scenario: Respect the budget for every representation

- **WHEN** a text request includes one or more extracted windows or a fallback changes the representation
- **THEN** the Worker estimates each attempt using its actual text, labels and notices plus any native media cost. It enforces the remaining budget before sending, preserves provider-reported usage against that attempt and avoids counting a PDF twice.
- **AND** insufficient budget cannot trigger an unmetered dispatch, a false success or silent content loss.
