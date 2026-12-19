# thread-files Specification

## Purpose

Members can supply source material with a message and ask an Agent to make coordinated changes to the thread's working files without changing the originals.

## Requirements

### Requirement: Attach validated media to one accepted message

The Router, new-task and reply composers SHALL support attaching and removing up to two PNG, JPEG, PDF or UTF-8 text, Markdown, CSV or JSON files of at most 5 MiB each alongside text. Uploads MUST remain private to the authenticated uploader until an authorized submission binds them to a message. The server SHALL validate content, enforce limits and expire unclaimed uploads.

#### Scenario: Submit attachments and recover a lost acknowledgement

- **WHEN** a member removes one selection, sends an image and PDF, loses the acknowledgement, reloads and retries with the original request ID
- **THEN** both files appear once on one message in one task with their original display names. A changed attachment list with that request ID conflicts. A later reply can reference the same files after a Worker restart.

#### Scenario: Reject invalid or misbound uploads

- **WHEN** a member submits a disguised file, malformed or encrypted PDF, oversized image, more than two files, or expired, duplicate, already-bound or foreign upload IDs in a new submission
- **THEN** the platform rejects the invalid upload or submission, preserves the unsent text and valid selections, and creates no partial message or run. An accepted retry of the original request remains valid.

### Requirement: Read authorized attachments on demand

The assigned Agent SHALL access accepted media via `read_file` under `/attachments/` (or a persisted collision-free per-thread prefix when a pre-upgrade thread already occupies `/attachments/`), binding manifests, permissions and export checks to that resolved root. Only current thread participants may retrieve original bytes. The Worker MUST exclude bytes from routing, unrequested model inputs and other tasks, and treat file content as untrusted input.

#### Scenario: Read a screenshot and PDF by distinct paths

- **WHEN** a model with image and PDF support reads a screenshot showing `GREEN-17` and a PDF showing `BLUE-29`
- **THEN** each requested file reaches the supported model in its original modality, the reply can identify both codes and the two reads have separate receipts. Equal display names on later messages never overwrite earlier paths.

#### Scenario: Enforce thread visibility and immutable originals

- **WHEN** the creator invites a colleague, an uninvited administrator tries the download URL, and a different thread tries to read the same path
- **THEN** the invited colleague can retrieve the original, unauthorized attempts return no data, and edit, delete and patch attempts leave the attachment unchanged. Channel threads use current repository visibility.

### Requirement: Apply changes to virtual text files as one operation

An Agent granted `apply_patch` SHALL be able to add, update, move and delete ordinary UTF-8 files in its current virtual scope in a single all-or-nothing call. Validate every source, destination and hunk before publishing. Existing write restrictions MUST apply to aliases and normalized paths. Return a bounded change summary or a specific failure without partial writes.

#### Scenario: Update several files and verify the result

- **WHEN** an Agent adds a file, updates a line in another, renames a third and deletes a fourth in one patch
- **THEN** subsequent `ls`, `glob`, `grep` and `read_file` calls and a resumed conversation see the entire change and one patch receipt. Other threads remain unchanged.

#### Scenario: Reject an unsafe or conflicting patch atomically

- **WHEN** any operation contains a protected path, traversal, conflicting destination, binary content, malformed or oversized patch, stale or ambiguous context, or conflicts with another write in the same batch
- **THEN** none of that patch's changes are visible. The Agent can read the current state and submit a corrected patch without undoing partial work.

### Requirement: Deliver immutable files inside the current thread

An authorized main Agent SHALL use `export_file(path)` to deliver a bounded snapshot of an ordinary supported text file or validated generated image as a downloadable thread file. Access MUST follow the current thread visibility rules. The operation MUST reject protected sources, oversized output and arbitrary URLs. Later edits SHALL leave the delivered version intact.

#### Scenario: Turn a data attachment into a downloadable report

- **WHEN** a member attaches a CSV containing `A,7` and `B,11`, asks for a Markdown total, then asks the Agent to edit the working copy
- **THEN** the Agent can read the text via `read_file`, deliver a report containing 18 and change its working file. The original download still contains 18 after refresh, while an unauthorized member cannot retrieve it.

#### Scenario: Deny a protected export and retry with a working file

- **WHEN** an Agent tries to export a skill, raw receipt, another scope's file or a remote URL and then exports its own valid text report
- **THEN** only the valid snapshot appears in the thread, with a safe display name and download disposition. No public link or external upload is created.
