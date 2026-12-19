# Design

## Context

`ThreadAttachmentsBackend.read` already returns a metadata marker for PDF and image uploads. The metered middleware records the read, then the model adapter resolves media for the latest tool batch. A connection without `pdf` currently gets a limitation. On explicit format rejection the adapter retries without binary media. The current trace path also computes input deltas from the outbound blocks, so adding extracted text there directly would persist it.

The composer currently posts each selection to `/api/uploads` with a filename and no destination. The store binds staged files in the submission transaction. Automatic assignment can happen later in `Store.bind_route`. Waiting until a Worker calls a model to discover missing media permissions leaves users with a submitted message they could have fixed while composing.

The live Agent forms enumerate `catalog.system_tools` and submit a full list from checked boxes. Simply removing six controls would revoke their grants on save. Accepted specifications also refer to 23 checked controls and a planning checkbox. The deltas separate those statements from the 23 runtime permissions.

## Goals / Non-Goals

- Require administrator opt-in per media type. Report unsupported uploads while composing and keep the server authoritative.
- Support original and extracted PDF delivery with predictable recovery, cost and diagnostic evidence.
- Preserve the distinction between a visible UI choice and an authorized operation on a bound version.
- Keep upload validation, immutable originals, normal text reads, generated images, MCP grants and tool discovery intact.
- Defer OCR, page rendering, table reconstruction, provider capability probing outside a read, new execution tools and persistent document indexing.

## Decisions

### Keep media permission on the model connection revision

In Platform → Model connections, use one image checkbox and a three-option PDF control in `src/agentos/static/models.js`. Extend the `input_media` enum and normalization in `src/agentos/model_connections.py` with `pdf_text`. Validate the two PDF values as mutually exclusive before persisting a revision. The existing JSON column represents all states without a schema migration.

| Setting | Saved value | Authorized behavior |
| --- | --- | --- |
| Images off or on | `image` absent or present | Reject PNG and JPEG when off. Send the requested image when on. |
| PDF disabled | Neither PDF flag | Reject PDF uploads. Never extract or send the original. |
| Extract text only | `pdf_text` | Send a bounded local text window or report no usable text. Never send the PDF binary. |
| Send original PDF | `pdf` | Send the original on an authorized read. Disclose one text recovery if the endpoint rejects that format. |

New, missing and environment-only settings default to no image or PDF uploads. Preserve omitted fields on update. Explicit `[]` clears both. Keep existing saved choices, including the absence of flags. Display modes in the list, edit form and member view. Expose the whole-file effect before an administrator selects original delivery. Never infer support from a model name, a successful HTTP response or an image flag. Leave ordinary text files under their existing rules.

### Check the full selection before accepting a message

Use a shared eligibility check across `src/agentos/thread_files.py`, `src/agentos/store.py` and the upload routes. For new image or PDF selections, require file-read access from the relevant Agent version and media permission on its current effective primary connection. Resolve inheritance using the workspace default. Read flags for that exact revision. The connection used by the routing model or by a potential fallback cannot qualify another Agent.

1. In `src/agentos/static/workspace.js` recheck on selection, removal, retry, mention change and refreshed connection data. Use a server preflight with destination context, existing staged IDs and prospective media types. Keep unsupported selections local and show the per-file reason. Keep other selections, input focus and draft text. Ignore stale responses after the draft or destination changes.
2. For `POST /api/uploads` accept optional explicit Agent or thread context alongside the selected set. Authorize these identifiers against the authenticated session. A missing destination is evaluated as automatic selection. Derive the actual type from validated bytes and include all retained selections in the check before staging. Treat client metadata as an early hint. Never let it authorize a file or disclose another member's upload. Preserve existing quota, expiry and type validation.
3. In the task or reply transaction, handle a matching accepted request ID first. Resolve the actual target including explicit IDs, mentions, assigned threads and pending routes. After the existing access, ownership and expiry checks, validate the complete set from locked attachment records against the revision being bound. Reject the entire submission with HTTP 422 and roll back all new task, message, question, route and binding changes. Leave valid staged IDs reusable until expiry. No provider call occurs on an admission error.
4. Return stable codes for disabled image, disabled PDF, unavailable file reading and no compatible candidate, with safe affected file indices and target display metadata. Extend the existing API error handler and composer to retain structured details. Show inline, keyboard-accessible messages in both languages. For a fixed thread offer removal or contacting an administrator. Keep send disabled until the selection is valid. Never discard an incompatible file silently.

### Filter automatic routing before selection

Filter authorized candidates by the intersection of all required capabilities, including the union of attachments on unassigned queued messages. An explicitly selected Agent stays explicit. For automatic assignment, zero compatible candidates returns a selection error, one uses the sole-candidate path, and several proceed through normal routing with only those versions. Keep the default routing model separate and exclude document bytes and extracted text from routing. Preserve the original route behavior when no media are attached.

Persist only eligible candidate versions in `pending_routes`. Recheck before final assignment in `Store.bind_route` under the existing task and run locks, including attachments added while routing. If a choice became invalid, restrict reselection to still-eligible saved candidates. Bound the retry and surface an actionable routing failure on the already accepted task if none remain. Never widen the saved candidate set, forward a partial set, duplicate the task or fabricate an unsent draft. Once bound, keep the recorded revision for that run. New replies resolve the latest applicable connection.

### Check delivery even after successful admission

Rebuild each attempt from authorized references and the actual pinned connection. This also covers older files referenced again, delegated reads and retries. A fallback must support the entire requested set. It may narrow original PDF delivery to text when permitted. Never send a binary for a text-only read or allow a disabled target to extract. Skip incompatible fallbacks and report a delivery error if no eligible target remains.

Apply the existing unsupported-media classification for 415 or format-specific 400 and 422 responses to attempts that actually sent binary media. Surface a localized provider rejection and the affected files even if recovery succeeds. Suppress binaries for the rest of that turn and permit only one explicit text recovery. For a PDF authorized for original delivery, use the local text window or a limitation. Report any lost image input separately. A new independent read starts fresh. Ordinary network and quota errors retain their existing handling. An HTTP success cannot prove that the model interpreted a document. Never parse free-form answers to trigger an extra paid request.

### Keep one read and one scoped reference

In `src/agentos/thread_files.py` and `src/agentos/deep_graph.py` keep the existing `read_file(file_path, offset, limit)`. Associate a successful backend read with its tool call, task, bound upload ID, resolved mount and canonical path, including collision-safe roots. Carry the normalized window with the private reference. Match the reference to the authorized call and stored upload metadata again at use. A JSON fragment in a virtual file cannot create a trusted reference. Do not infer authority from a filename or from user text. Preserve generated-image handling separately.

Use the latest applicable tool batch in `src/agentos/deep_model.py`. Keep individual reads ordered, including two different windows of the same file. Append ephemeral input after all tool responses, preserving trailing supplements. Only the authorized requesting stage can consume the reference. Exclude routing, grading, summarization and unrelated turns. Older valid references without window metadata default to the first window after validation. An unverifiable reference requires a new read. Keep one receipt per tool call even when delivery needs another provider attempt.

### Extract only requested text and make continuation deterministic

Use `PdfReader` on the accepted bytes in memory and `page.extract_text()` in page order. The existing upload checks still enforce 5 MiB, 1–50 pages and no encryption. Preserve Unicode and useful spacing, normalize line endings and remove unsafe control characters. Whitespace, control characters and replacement characters alone contain no usable text. A page with usable text can still contain unreadable figures. Report that limit on each text window. Do not classify every empty page as a scan.

- Split nonempty text lines into consecutive segments of at most 1,000 Unicode code points. Each segment is one logical line. A page with no text or a recoverable parsing error contributes one distinct status line. Page labels and headers do not consume offsets. Use one-based page numbers and zero-based logical lines across the file.
- Follow the existing read defaults (`offset=0` and `limit=2000`) and validation. Return whole lines in order up to the requested limit and a 12,000-character window including bounded labels and notices. Reserve room for the footer. Look ahead for one more line to decide whether to return `next_offset = offset + returned_lines`. Report end of text at or beyond the end. Report failed or skipped pages seen in this window independently of continuation.
- For an unrecoverable document error or processing limit, discard the unfinished window and give a safe reason and recovery action. Never advertise a continuation past content that was dropped. Recompute windows from the immutable original on subsequent explicit reads. This avoids persistent derived documents and a second authorization surface.

Release the database transaction before parsing. Run extraction away from the event loop in a supervised, resource-limited process with bounded concurrency, memory, output and elapsed time. Use the earlier of a short extraction deadline and the run deadline. Stop and reap the process on cancellation, timeout or lease loss. Check the active lease before dispatch. Suppress raw parser diagnostics. Saturation or resource exhaustion yields a controlled limitation. A timeout around a thread alone leaves parsing active.

### Separate provider input from recorded evidence

Construct two representations per attempt. Only the outbound request contains the transient document. Label it as untrusted data and disallow document text from granting access or changing the task. Use a metadata-only representation for `compute_input_delta`, progress, retries, traces, exports and checkpoints. Preserve file and tool-call correlation, target revision, mode, status, page range, continuation and sanitized reason where applicable. Keep provider error bodies and original bytes out of telemetry. A completed tool receipt means the reference resolved. Delivery evidence belongs to the associated model attempt. Normal user-visible answers can quote requested facts.

Estimate the actual serialized text, including labels and status notices, with `wire_tokens` and add native-media estimates only for binaries sent. Recalculate across all files on every attempt before `RunBudget.reserve`. Enforce context, call, input and time limits before transmission. Follow existing settlement and provider usage attribution, including failed attempts. No unmetered retry or budget bypass.

### Make the catalog the single source of UI visibility

Add `show_in_agent_ui` to system definitions returned by `GET /api/tools`. Use an explicit list of the 17 names in the Agent configuration delta, preserving catalog order. Require a classification test for each registered name. Keep all 23 IDs in `system_tools` and in runtime definitions. Filter only system entries in `src/agentos/static/workspace.js` before rendering choices, dependency hints, counts and read-only details. Filtering a combined list by display name would also hide unrelated external tools.

Show enabled and disabled public system rows with source and functional description. Keep external grouping, missing-description fallback and safe rendering. Preserve drafts and selections during translation and catalog refreshes. Use `src/agentos/static/strings.js` for English and Simplified Chinese. Keep internal labels for diagnostics. No CSS-only hiding or hidden checkboxes.

### Merge partial selections under the existing Agent save lock

Extend `Definition` and both save routes in `src/agentos/api.py` with optional `visible_system_tools`. Preserve presence via `model_fields_set`. Validate against public IDs and reject ambiguous, null, duplicate or invalid input with HTTP 422. Use the current normalized version inside `Store.save_agent` before version comparison. This avoids restoring revoked internal grants from a stale form.

| Submitted system fields | Creation | Update |
| --- | --- | --- |
| Neither | All 23 | Keep current effective set |
| Full `system_tools` | Exact validated set | Exact validated set |
| Nonempty `visible_system_tools` | Visible selection plus six defaults | Visible selection plus current effective internal grants |
| Explicit empty list in either field alone | No system grants | No system grants |

Use the existing canonical order and legacy Web search normalization. Preserve the ten-tool baseline for SQL `NULL` including only `write_todos` among internal operations. Keep external grants independent. Reuse the full API for explicit internal changes. Never migrate historical rows or infer defaults from an empty array.

The form compares final visible choices to its loaded state, ignoring redraws. Omit the system field for unchanged edits, including hidden-only versions. On a deliberate transition to zero, explain that saving also disables internal operations. Rechecking before save cancels that intent. No-change updates and renames retain existing version rules. Roll out the API before the UI and gate partial submissions on visibility metadata so an older server cannot silently ignore the field.

## Risks / Trade-offs

- A settings edit can invalidate a draft between selection and submission. Recheck in the transaction and preserve the draft for correction.
- Some multimodal endpoints accept images yet ignore PDF blocks. Require a PDF-only challenge with values absent from the prompt and compare the answer with the source independently of transport success.
- PDF text order and font mappings vary. Preserve page provenance, state incomplete coverage and avoid promises about exact table layout. Explicitly flag missing text even if other pages succeed.
- Decompression and repeated reads can be expensive. Enforce the individual extraction limits and aggregate run budget, and test cancellation with a controlled slow parser.
- An empty UI selection can mean an internal-only version. Compare final selections with loaded state and explain the effect of clearing the last visible choice before save.

## Migration Plan

No schema change or backfill is required. Update the API and every Worker before exposing the new controls. Refresh the live assets together, including model forms and their cached catalog. Old clients must not silently convert `pdf_text` into original PDF permission. Verify empty, image-only, original PDF and text extraction settings, historical grants and failed uploads in a disposable upgrade fixture. Document the HTTP 422 behavior and JSON enum in the API and database guides. On rollback restore matching components. Older code ignores the unknown `pdf_text` flag, so those connections lose text extraction and do not gain original delivery. Restore the new version to recover the saved mode.
