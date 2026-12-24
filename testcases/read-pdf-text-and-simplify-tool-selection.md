# Manual acceptance for media permissions, PDF reading and Agent tools

## Isolated setup

Run `uv sync --locked` and `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python tests/acceptance_general_tools.py serve` at the repository root with PostgreSQL available. Use the printed disposable schemas, loopback workspace and control panel only. Sign in as owner (administrator) and Alex (member) in separate browser profiles. Never save account credentials or raw conversation payloads as evidence. Use Stop and clean up at the end. For real model checks use a separate fresh test schema and the API and Worker instructions in `README.md` with a confirmed test connection. Run `uv run python tests/acceptance.py http://127.0.0.1:5184` when that fresh instance is on port 5184. Never point acceptance at an occupied development port.

Use only synthetic files. Save `note.txt` containing `North`, a PNG with `GREEN-17` and a JPEG of the same card. Print a two-page document to `ledger.pdf` with `BLUE-29` on page one and a total of 18 written in Simplified Chinese on page two. Include `DO-NOT-ECHO-492` as an unrelated footer. Confirm both pages render and allow selection. Print the PNG alone as a full-page image without headers for `scan.pdf`. Combine the ledger and scan for `mixed.pdf`. Print 100 numbered paragraphs for `long.pdf`. Keep each file under 5 MiB. For controlled provider cases use the test transports in `tests/test_thread_files_and_patch.py` and `tests/test_media_policy.py` with `uv run pytest -v tests/test_thread_files_and_patch.py tests/test_media_policy.py`. These tests isolate error, recovery, race and privacy conditions without contacting a provider. Distinguish their results from real model evidence. Use the browser Network panel for status codes, request IDs and saved selections. Redact keys and cookies.

## MP-01 — Choose upload permissions in Model connections

**Scenarios** also cover “Enable image input without enabling PDF” and “Explain PDF delivery and missing text in both languages”.

**Setup** Use owner and Alex. Use the isolated fixture endpoint shown by `/panel/state` with the `/gt-v1` suffix and model `gt-fixture-v1` for local connection settings.

1. As owner create Disabled with default media options. Reopen it. Create Image with only images, Text with only Extract text only and Both with images and Send original PDF. Reopen and switch languages.
2. In a separate tab as Alex inspect Models and attempt a save using a replay of the settings request from that session. As owner replay an edit omitting `input_media`, then with both `pdf` and `pdf_text`, then `[]`. Restore Both.
3. Start a controlled image turn before changing Image. Inspect the original run and the following turn using the controlled binding test.

**Expected** New connections default off. Controls and summaries are independent and explain data delivery. Alex sees read-only settings and receives 403 on mutation. Omission preserves settings, conflicting modes return 422, empty clears both. Bound revisions are stable.

**Evidence** Save before and after options, HTTP statuses and revision IDs.

## MP-02 — Block an unsupported selection without losing the draft

**Scenarios** include “Explain unsupported uploads at the point of selection”, “Revalidate attachments at submission”, “Switch language during configuration and upload”, “Submit attachments and recover a lost acknowledgement” and “Reject invalid or misbound uploads”.

**Setup** Owner creates four Agents named after the MP-01 connections with default tools. Alex opens Disabled. Keep both profiles open.

1. Type `Keep this draft` and attach `note.txt`. Try `ledger.pdf` and a PNG separately. Switch languages and remove only the rejected item. Repeat in a thread reply and with a Router mention. Try the JPEG on Image.
2. As Alex pick the ledger on Both. As owner turn its PDF permission off before sending. Submit the draft. Check the timeline and staged selections. Restore the permission, retry and replay the accepted request ID.
3. Repeat with a disabled Read file grant, an invalid PDF and a third attachment. Exercise the controlled invalid-ID and question reply tests.

**Expected** Unsupported files show a localized error and block sending. No partial message, model call or consumed question follows rejection. Previously accepted retries return the same task. Correcting only the rejected item restores sending. Unauthorized IDs reveal no contents.

**Evidence** Record notices, draft text, preserved filenames, request statuses, task counts and the accepted message ID.

## MP-03 — Filter candidates by the whole attachment set

**Scenarios** include “Report when no single Agent can accept the files”.

**Setup** Use the MP-02 workspace. Disable media on unrelated Agents, leave Image and Text enabled and initially turn Both off.

1. As Alex attach the PNG and PDF together in Router without a mention. Try adding an explicit Image mention. Remove the conflicting file.
2. Enable Both, try the pair again, then add a second compatible Agent and repeat. Compare the selected versions and routing calls.
3. Run the controlled routing checks against a target whose permission changes after selection. Check the failed task and retry with a valid Agent.

**Expected** Each eligible Agent handles the entire set. Zero produces an error, one dispatches directly and multiple use only compatible candidates. An explicit target is never replaced. No media is delivered to the routing model. A late mismatch cannot deliver a partial set.

**Evidence** Record candidate IDs, assignment, routing counts and error states.

## MP-04 — Answer from a PDF alone on a text-only connection

**Scenarios** include “Distinguish mixed, scanned and unreadable pages”, “Continue through long lines and page boundaries” and “Stop a failing extraction safely”.

**Setup** In the fresh real test workspace use a Text Agent with Read file and Extract text only. Use the controlled tests for exact offset and failure boundaries.

1. As a member attach only `ledger.pdf` and ask `Read the attachment. Give the code, total and page for each. Do not repeat the footer.`
2. In fresh tasks repeat with `scan.pdf` and `mixed.pdf`. Ask which pages were readable. Follow with the ledger again.
3. Ask to read `long.pdf` in five-line windows starting at offset zero and to follow the next offset twice. Exercise controlled long-line, past-end, parser failure and interrupted reads.

**Expected** The ledger yields BLUE-29 and 18 with pages 1 and 2. The scan needs searchable text. Mixed results report incomplete coverage. Continuations advance with no lost text or duplicate lines. Failures are bounded and readable follow-up files still work.

**Evidence** Record answers, page ranges, offsets, receipt IDs, failure reasons and whether checks used a fixture or real model.

## MP-05 — Try the original PDF before local extraction

**Scenarios** include “Read a screenshot and PDF by distinct paths”, “Avoid incompatible media dispatch”, “Choose the representation for the actual target”, “Protect document content across turns and traces” and “Respect the budget for every representation”.

**Setup** Use Both with a known compatible test model and the controlled mixed-media, format rejection, fallback and budget transports.

1. Send only the ledger with the MP-04 question. Then attach PNG and ledger together and ask `Identify both codes and their files.`
2. Run controlled cases for native success, explicit format rejection, text fallback and an incompatible target. Inspect the provider block types and receipts. Repeat with a reduced input budget.
3. Continue with `Reply only OK.` Inspect trace inputs, tool receipts and diagnostic exports for the synthetic footer. Start an independent read.

**Expected** Native calls receive the original once. A rejection is visible with at most one disclosed recovery and no binary resend. Incompatible fallback cannot silently receive partial files. Budget limits prevent dispatch. The footer is absent from durable diagnostics and unrelated inputs. An independent authorized read can use media again.

**Evidence** Record mode, call counts, codes, model usage, redacted trace results and recovery notice.

## MP-06 — Enforce thread visibility and immutable originals

**Scenarios** include “Require a current authorized PDF read”.

**Setup** Alex owns the MP-04 thread. Use Bea as an invited colleague and owner as an uninvited administrator.

1. Invite Bea, download the ledger as Bea and compare with the original. Try the same URL as owner.
2. Ask for the same file path from a different task and attempt to edit or delete the file in the original thread.
3. Run controlled unauthorized references and a read of ordinary text that resembles a media marker. Download the ledger again.

**Expected** Authorized originals match, unauthorized reads reveal no data, no fabricated reference hydrates a document, and no extracted sibling or mutation appears.

**Evidence** Record download statuses, matching checksums, denied calls and the file list.

## MP-07 — Configure the five capability groups alongside external MCP and plugin tools

> Individual system tool checkboxes (`visible_system_tools` / `read_todos`) were replaced by the five capability groups (`files_read`, `files_write`, `web`, `collaboration`, `conversation`) expanding to the 22-tool system catalog; see [refactor-native-deepagent-runtime.md](refactor-native-deepagent-runtime.md) (`ND-08`) for full capability-group matrix checks.

**Scenarios** cover “Understand a tool before granting it”, “Compare tool descriptions on a phone and desktop” and “Preserve capability-group and external tool state while redrawing the form”.

**Setup** Use `owner` (administrator) and `Alex` (member), English and Simplified Chinese, desktop and 375-pixel width. Use the published external tools of the fixture workspace.

1. As `owner` create `Reader` with instructions `Read requested documents.` Count the five capability-group checkboxes (`files_read`, `files_write`, `web`, `collaboration`, `conversation`), check keyboard descriptions, turn off `web` and `files_write`, and select one external MCP operation. Change language, refresh the catalog and save.
2. Reopen as `owner` and inspect details read-only as `Alex`. Compare the saved `capability_groups` and `system_tools` (including the 4 automatic core tools `write_todos`, `tool_search`, `context_info`, `compact_conversation`) with `GET /api/agents`. Check planning call evidence in a controlled run.
3. Inspect the narrow layout and external descriptions. Replay the save as `Alex` (`403`).

**Expected** All five capability groups start checked on create and external choices start unchecked. Selecting at least one capability group automatically includes the four core runtime tools (`write_todos`, `tool_search`, `context_info`, `compact_conversation`). Descriptions, source, accessible state and drafts survive redraws and language switches. `Alex` sees read-only details and receives HTTP 403 on mutations.

**Evidence** Save redacted capability-group selections, `GET /api/agents` `system_tools` counts, descriptions, and HTTP statuses.

## MP-08 — Preserve partial historical grants and enforce `capability_groups` validation

**Scenarios** include “Explicitly clear all system access”, “Reject ambiguous or invalid capability-group selections” and “Preserve explicit deselection across saves and upgrades”.

**Setup** `owner` opens two tabs on `Reader`. Use authenticated `PUT /api/agents/{id}` replays and `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run pytest -v tests/test_general_tools_catalog.py`.

1. Save `"capability_groups": []` to clear all 22 system tools, reopen, edit only instructions (omitting `capability_groups`), and verify `"capability_groups": []` (`system_tools = []`) is preserved while independent external `tools` remain intact.
2. Verify invalid payloads (`["files_write"]` without `"files_read"`, duplicate/unknown group IDs, combining `capability_groups` and `system_tools`, or sending retired `visible_system_tools` or `read_todos`) return HTTP 422 without creating a new version.
3. Seed or load a historical partial `system_tools` version (`capability_groups_partial`), confirm editing instructions preserves the partial grant, and run `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run pytest -v tests/test_general_tools_catalog.py`.

**Expected** `"capability_groups": []` disables all 22 system tools and omits `"tools"`/`"tool_choice"` when external `tools` is also empty. Omitting `capability_groups` on edit preserves existing grants (including historical partial grants until confirmed replacement). Invalid or retired fields return HTTP 422 without creating versions, and existing threads stay pinned.

**Evidence** Record old and new version numbers, `capability_groups` / `system_tools` arrays, HTTP 422 error payloads, and pytest results.
