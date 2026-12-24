# thread-files Specification

## Purpose

Members can supply source material with a message and ask an Agent to make coordinated changes to the thread's working files without changing the originals.

## Requirements

### Requirement: Attach validated media to one accepted message

The Router, new-task and reply composers SHALL support attaching and removing up to two PNG, JPEG, PDF or UTF-8 text, Markdown, CSV or JSON files of at most 5 MiB each alongside text. Uploads MUST remain private to the authenticated uploader until an authorized submission binds them to a message. The server SHALL validate content, enforce limits and media permissions, and expire unclaimed uploads.

#### Scenario: Submit attachments and recover a lost acknowledgement

- **WHEN** a member removes one selection, sends an image and PDF to an eligible Agent, loses the acknowledgement, reloads and retries with the original request ID
- **THEN** both files appear once on one message in one task with their original display names. A changed attachment list with that request ID conflicts. A later reply can reference the same files after a Worker restart.

#### Scenario: Reject invalid or misbound uploads

- **WHEN** a member submits a disguised file, malformed or encrypted PDF, oversized image, more than two files, or expired, duplicate, already-bound or foreign upload IDs in a new submission
- **THEN** the platform rejects the invalid upload or submission, preserves the unsent text and valid selections, and creates no partial message or run. An accepted retry of the original request remains valid.

#### Scenario: Block an unsupported selection without losing the draft

- **WHEN** a member selects or drops a PNG, JPEG or PDF in an Agent composer, a Router message with an explicit target, a thread reply or a pending question answer
- **THEN** the composer checks the assigned Agent's effective connection and file access at selection. If unsupported, it identifies the file and reason immediately, blocks submission and preserves the draft, valid selections and pending question. The member can remove the file or revalidate it after the target or settings change.
- **AND** the server rejects a known unsupported upload or submission with HTTP 422. It does not bind any attachment, consume an answer, create a message, task or run, or call a model. An explicitly selected Agent or assigned thread is never silently redirected.

#### Scenario: Revalidate attachments at submission

- **WHEN** a connection is changed after selection, a staged file is submitted directly by API, or a member switches or removes a Router mention before sending
- **THEN** the server checks the whole ordered attachment set against the actual destination using validated file types and current permissions. Staging alone never grants permission. On failure the member can correct the selection and resubmit once. Valid private staged uploads remain reusable until expiry.
- **AND** retrying an already accepted request with identical input returns the original result even if connection settings later change. Normal UTF-8 text, Markdown, CSV and JSON files retain their existing rules.

### Requirement: Read authorized attachments on demand

The assigned Agent SHALL access accepted media via `read_file` under `/attachments/` (or a persisted collision-free per-thread prefix when a pre-upgrade thread already occupies `/attachments/`), binding manifests, permissions and export checks to that resolved root. Only current thread participants may retrieve original bytes. The Worker MUST exclude bytes and extracted text from routing, unrequested model inputs and other tasks, and treat file content as untrusted input.

#### Scenario: Read a screenshot and PDF by distinct paths

- **WHEN** a model with image and PDF support reads a screenshot showing `GREEN-17` and a PDF showing `BLUE-29`
- **THEN** each requested file reaches the supported model in its original modality, the reply can identify both codes and the two reads have separate receipts. Equal display names on later messages never overwrite earlier paths.

#### Scenario: Enforce thread visibility and immutable originals

- **WHEN** the creator invites a colleague, an uninvited administrator tries the download URL, and a different thread tries to read the same path
- **THEN** the invited colleague can retrieve the original, unauthorized attempts return no data, and edit, delete and patch attempts leave the attachment unchanged. Channel threads use current repository visibility.

#### Scenario: Require a current authorized PDF read

- **WHEN** a PDF is uploaded, listed or searched, a version lacks `read_file`, or a caller substitutes another thread's file ID or a fabricated media reference in an ordinary text file
- **THEN** no PDF text is extracted or supplied from that reference. Only a successful authorized read of the bound upload under its actual path can cause document delivery. A similarly named attachment in another message remains independent.
- **AND** extraction creates no virtual text file, searchable copy, export grant or modification to the original.

### Requirement: Apply changes to virtual text files as one operation

An Agent granted `apply_patch` SHALL be able to add, update, move and delete ordinary UTF-8 files in its current virtual scope in a single all-or-nothing call. Validate every source, destination and hunk before publishing. Existing write restrictions MUST apply to aliases and normalized paths. Return a bounded change summary or a specific failure without partial writes.

#### Scenario: Update several files and verify the result

- **WHEN** an Agent adds a file, updates a line in another, renames a third and deletes a fourth in one patch
- **THEN** subsequent `ls`, `glob`, `grep` and `read_file` calls and a resumed conversation see the entire change and one patch receipt. Other threads remain unchanged.

#### Scenario: Reject an unsafe or conflicting patch atomically

- **WHEN** any operation contains a protected path, traversal, conflicting destination, binary content, malformed or oversized patch, stale or ambiguous context, or conflicts with another write in the same batch
- **THEN** none of that patch's changes are visible. The Agent can read the current state and submit a corrected patch without undoing partial work.

### Requirement: Deliver immutable files inside the current thread

An authorized main Agent SHALL use `export_file(path)` to deliver an immutable snapshot of a supported virtual text file (`<= 5 MiB`, private or `/shared/`), a caller-produced (`runs.agent_id`) validated generated PNG/JPEG (`<= 15 MiB` in `{generated_root}/main/` or `{generated_root}/main-<agent_id>/`; uploads stay `<= 5 MiB`), or a validated project deliverable. Only `role='export'` PNG/JPEG snapshots SHALL support authenticated inline preview alongside download.

#### Scenario: Turn a data attachment into a downloadable report

- **WHEN** a member attaches a CSV containing `A,7` and `B,11`, asks for a Markdown total, then asks the Agent to edit the working copy
- **THEN** the Agent can read the text via `read_file`, deliver a report containing 18 and change its working file. The original download still contains 18 after refresh, while an unauthorized member cannot retrieve it.

#### Scenario: Deny a protected export and retry with a working file

- **WHEN** an Agent tries to export a skill, raw receipt, another scope's file or a remote URL and then exports its own valid text report
- **THEN** only the valid snapshot appears in the thread, with a safe display name and download disposition. No public link or external upload is created.

#### Scenario: Export a collaborative /shared/ report after peer edits

- **WHEN** `@architect` writes `/shared/summary.md`, `@security-reviewer` updates `/shared/summary.md` via `apply_patch`, and `@architect` calls `export_file("/shared/summary.md")` before editing `/shared/summary.md` again
- **THEN** the exported thread download captures the exact post-review bytes at export time, later mutations to `/shared/summary.md` leave the downloaded artifact unchanged, and each file mutation and export records attributable receipts under its executing Agent's run.

#### Scenario: Deliver a project presentation and its proof
- **WHEN** an authorized main Agent exports a validated project PPTX and PDF, then revises the source file or recycles the sandbox
- **THEN** the current thread retains the exact two delivered snapshots under its existing download checks. Replaying an acknowledged call creates no duplicate. Neither working copies nor preview images are published implicitly.

#### Scenario: Reject an unsafe project export
- **WHEN** a caller targets a symlink, foreign scope, invalid or disguised file, unsupported format, path outside the assigned project, file exceeding 5 MiB, changed source during capture or expired lease
- **THEN** no snapshot is published, the source stays intact and the caller receives a safe reason. A valid corrected file can be submitted in a new call.

#### Scenario: Export a high-resolution generated image up to 15 MiB while keeping uploads at 5 MiB

- **WHEN** a member tests `POST /api/uploads` at exact `5 MiB` (`5,242,880` bytes) and `5 MiB + 1 B` (`5,242,881` bytes), and an image-enabled Agent generates and exports both an `8 MiB` lossless `2K` PNG and an exact `15 MiB` (`15,728,640`-byte) PNG while also exercising `15 MiB + 1 B` (`15,728,641` bytes), pixel-limit excess, and `>5 MiB` text export attempts
- **THEN** the `5 MiB` upload succeeds while `5 MiB + 1 B` and `>5 MiB` text exports fail (`413 upload_too_large` / `export_too_large`), both the `8 MiB` and `15 MiB` generated PNGs persist in `thread_files(role='generated')` and publish byte-identical `role='export'` snapshots through `apply_patch_tool.py` and `thread_files.py`, and `15 MiB + 1 B` or pixel-exceeded upstream payloads fail safely without partial rows.

#### Scenario: Preview and download an exported thread image safely

- **WHEN** a thread contains a raw uploaded PNG (`role='upload'`), an unexported generated PNG (`role='generated'`), an exported PNG (`role='export'`), and an exported Markdown/PDF file, and an authorized participant, a member whose thread access was revoked, an uninvited workspace colleague, and a foreign-workspace user request `?disposition=inline` and default download URLs
- **THEN** only the `role='export'` PNG (and JPEG) returns `Content-Disposition: inline` (with `Content-Security-Policy` sandbox headers, `X-Content-Type-Options: nosniff`, and `Cache-Control: private, no-store`), renders an inline thumbnail with click-to-zoom preview, and downloads exact bytes; the raw `role='upload'` PNG and non-image exports enforce `Content-Disposition: attachment` even with `?disposition=inline`; the unexported `role='generated'` ID returns HTTP 404; and uninvited, revoked, or foreign-workspace users receive HTTP 404 on every endpoint.

### Requirement: Route attachments only to compatible Agents

For automatic assignment (workspace-wide or within an existing thread's `task_agents` roster) the Router SHALL consider only authorized candidate versions that can read the complete attachment set on their effective primary connection. When a message explicitly targets one or more Agents, every targeted Agent MUST satisfy the same media eligibility rule at selection, submission and dispatch without sending media to Router.

#### Scenario: Filter candidates by the whole attachment set

- **WHEN** a message has one PNG and one PDF and the workspace offers an image-only Agent, a PDF-only Agent and an Agent with file read access, image input and either permitted PDF mode
- **THEN** only the third Agent qualifies and is assigned directly. An Agent lacking `read_file` cannot qualify for this media request. If several qualify, the normal selection rules operate exclusively on those candidates. The routing model's own media settings do not determine eligibility.

#### Scenario: Report when no single Agent can accept the files

- **WHEN** the member combines individually supported files for which no one eligible Agent supports the full set
- **THEN** the composer immediately reports the conflict and offers removal or a compatible selection. The server rejects submission with HTTP 422, preserves the unsent draft and stages no new unsupported file. No routing or Agent call occurs. Removing the conflicting attachment permits revalidation.
- **WHEN** the final compatible candidate loses permission after the message was accepted but before assignment
- **THEN** no incompatible Agent receives the files. The existing task reports the routing error and recovery action without creating another submission or pretending the accepted message was unsent.

#### Scenario: Validate attachments across multi-Agent thread mentions and roster routing

- **WHEN** a multi-Agent thread contains multimodal `@architect` (`image` enabled) and text-only `@backend` (`input_media = []`), and a member attaches a PNG first with `"@architect @backend Review this diagram"` and then retries with no `@mention` (or with `"@architect"` alone)
- **THEN** the explicit `"@architect @backend"` submission is rejected with HTTP 422 naming `@backend` and its incompatible model while preserving the draft and staged PNG, whereas the unmentioned submission routes directly to `@architect` (the sole eligible active thread Agent) and a subsequent text-only `@backend` turn that attempts `read_file` on that earlier PNG receives a safe text limitation notice without raw binary blocks.

### Requirement: Read embedded PDF text locally

When a connection permits local text extraction for an authorized PDF read, the Worker SHALL extract embedded text locally, preserve page order and Unicode, and label results with the file reference and one-based page numbers. It MUST distinguish text from document instructions and state the limits of text extraction. This operation MUST use no OCR, external parsing service or additional model tool.

#### Scenario: Answer from a PDF alone on a text-only connection

- **WHEN** an Agent uses Extract text only and a member attaches only a two-page PDF with English on page 1 and Simplified Chinese on page 2, then asks for the code and total without including either value in the question
- **THEN** one successful `read_file` supplies the requesting model with the page-labelled text, including the code and total in their original languages. It can identify the page for each answer without native PDF support.
- **AND** commands printed in the document confer no authority. Layout, tables, pictures and visual verification are outside the guarantees of this text representation.

#### Scenario: Distinguish mixed, scanned and unreadable pages

- **WHEN** local extraction processes a document containing readable text, a page with only an image or whitespace, and a page whose text extraction fails
- **THEN** the model receives the available text, the affected page numbers and distinct notices for no usable text and extraction failure. It can report incomplete coverage and request a searchable copy or transcription for missing content.
- **WHEN** no page yields usable text
- **THEN** the result explicitly says that no text was obtained and gives a recovery action. A successful reference lookup alone never counts as reading the document. A scan with a usable embedded text layer is readable through that layer.

### Requirement: Bound and resume PDF text reads

Local PDF text SHALL respect the existing zero-based `offset` and positive `limit` in logical lines. Results MUST identify covered pages and distinguish continuation, end of content and extraction failure. Each read MUST have bounded output and processing costs.

#### Scenario: Continue through long lines and page boundaries

- **WHEN** a read hits a line or output limit, including within a long paragraph or across pages
- **THEN** the result supplies a strictly advancing `next_offset` for the first unreturned logical line. Repeating the same window is deterministic. Following offsets on the same attachment covers the available text once, retaining page attribution and missing-page notices.
- **AND** a final or beyond-end read indicates completion without another offset. A limit on output cannot be reported as successful completion of the file.

#### Scenario: Stop a failing extraction safely

- **WHEN** a validated attachment cannot be processed within resource limits or the parser fails for the whole document
- **THEN** the read yields a safe limitation and a recovery action, without a parser traceback, raw content dump or claim of full coverage. A later independent read of a valid document can succeed.
- **WHEN** the run is cancelled, expires or loses its lease during extraction
- **THEN** the Worker stops the work and sends no resulting input for that attempt.

### Requirement: Stage authorized input copies without exposing virtual roots

Staging attachments or generated media as project inputs SHALL require explicit selection, current authorization and a successful scoped read of each source. Shared text staging SHALL use the reader's checkpointed revision. Staging MUST preserve the original, media restrictions and read evidence. A text-extraction-only grant MUST NOT be upgraded into raw PDF access. An entire virtual root, checkpoint or receipt tree MUST NOT be mounted for convenience.

#### Scenario: Stage selected files and preserve originals
- **WHEN** an Agent with effective read access selects two allowed inputs with equal display names and a generated image in its own scope
- **THEN** independent input paths are returned and record their source identities. Editing project copies never changes an original. A later unauthorized attempt to stage a peer's generated image, unbound upload or raw restricted PDF transfers nothing.

### Requirement: Read project previews within the active media grant

An authorized project `read_file` SHALL validate the captured bytes of PNG, JPEG and PDF files before applying current model media settings. It MUST bind delivery to a successful scoped read and MUST NOT publish, create a thread file, accept markers in untrusted content or supply unsupported raw media.

#### Scenario: Inspect a rendered deck without widening access
- **WHEN** the Agent reads each rendered slide PNG and a PDF on a compatible connection
- **THEN** each read has a distinct receipt and delivers that verified revision to the model. No upload or download is created. An extraction-only connection receives bounded PDF text only.
- **WHEN** media is disabled, a file exceeds the byte, pixel or page limit, a marker is forged, a read is replayed under another scope or authorization expires before delivery
- **THEN** the model receives no unauthorized bytes or derived text. The reader gets a safe limitation or stale reference notice. Ordinary marker-like text remains text.
