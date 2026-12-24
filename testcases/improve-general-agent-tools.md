# Manual acceptance — General Agent tools

## Shared setup

Run from the repository root against the implementation of this change. The fixture launcher and its controls below are deliverables in the task list. They are not production API routes. For controlled runs, set `AGENTOS_TEST_DB_URL` to the local PostgreSQL `agentos_test` database, run `uv sync --locked`, then `uv run python tests/acceptance_general_tools.py serve`. The launcher must refuse any other database, allocate disposable schemas, start the real API and Worker on free loopback ports and print the workspace and local fixture panel URLs. Keep the process open. Use Stop and clean up in the panel at the end. Confirm cleanup removed only the generated test schemas. Never point this procedure at dev or UAT.

- Use Reset case in the local panel for each ID. It seeds the named inputs, a fresh General Agent (5 capability groups / 22 built-in `system_tools`), editable Research Agent, restricted peer Agent (plus historical pinned-specialist compatibility rows where tested), a private ordinary thread, a Channel thread and a previous-version workspace. Sign in separately as workspace administrator Admin, task creator Alex, invited Bea and uninvited administrator Chris. The panel shows disposable sign-in details. Use a separate browser context per identity. (Configurable workspace specialist bindings on new Agent versions were retired in [replace-specialist-delegation-with-mention-wait.md](replace-specialist-delegation-with-mention-wait.md) in favor of the built-in `general-purpose` subagent via `task` and multi-Agent `mention_agent` peers, and the 22-tool / 5-capability-group catalog is verified in [refactor-native-deepagent-runtime.md](refactor-native-deepagent-runtime.md) `ND-08`.)
- Select a case ID and the named variant before submitting its prompt. The panel drives a scripted model and controlled HTTP, DNS and MCP responses, with counters, sanitized transport summaries, upload controls, clock controls and Worker pause, restart and takeover. It must exercise real authorization, persistence, graph dispatch and UI. It cannot inject successful receipts. Use built-in demo files from the panel download area and the test endpoints it prints. Use the panel's authenticated request form for explicit API retries. Never weaken production destination checks to allow loopback.
- Unless specified, use Alex in a new Research Agent thread with all system tools selected. Use the thread's Tool calls, Execution log and Turn Trace Inspector, then reload to compare durable state. For failure variants use a new task unless a step says to continue. Keep the case ID, outcome, revision, task and run IDs, observed calls and redacted evidence. Never save credentials or private request bodies. Mark blocked or unexecuted steps explicitly.
- Separately perform the real-service run per `README.md` with a fresh disposable test schema and the same DB settings for API and Worker. Run `uv run agentos init`, `uv run agentos serve --port 5184` and `uv run agentos worker` in their respective terminals, then `uv run python tests/acceptance.py http://127.0.0.1:5184`. Repeat GT-03 with an approved public documentation URL, GT-08 with a compatible model and GT-11 with the sample CSV. Record actual model and tool receipts separately from scripted outcomes. Do not report a live pass on mock evidence.

## GT-01 — Inspect the baseline and exercise files

**Spec scenarios**

- Inspect the configuration and the tools actually offered to the model
- Run a short task with the pilot engine configuration
- Identify the tools available to a new Agent
- Exercise existing tools alongside the new grants

**Prerequisites and roles**

Admin and Alex. Use the fresh workspace, the Checklist skill, one resource server and the **Collaboration** capability group (`task` built-in `general-purpose` helper).

**Actions**

1. Open General Agent and the new Agent form. Compare the 5 capability groups and 22 `system_tools` to the tool inventory in `README.md`.
2. Save Research with the 5 capability-group defaults and one ordinary MCP operation. As Alex send “List my available tools”. Compare the panel's declared schemas. Then add the skill and resource access to a new version.
3. Start a new task with “Plan a note, write red in /notes/a.txt, list /notes, find it by name and content, change it to blue and read it back, ask which word to keep, then delegate a verification check via `task` and delete the note.” Answer “blue”. Inspect the receipt sequence.

**Expected results**

The fresh selection contains 5 capability groups (22 system tools) and zero external operations. The first Research version adds one external schema. The combined version retains each selected callable once, with three resource schemas. Planning, writing, ls, glob, grep, edit, read, clarification, built-in `general-purpose` delegation and deletion succeed. The skill stays read-only. No host command is offered.

**Evidence to record**

Selection counts, schema names, question ID, ordered operations and final listing.

## GT-02 — Pin a version and isolate helper and extension authority

**Spec scenarios**

- Create a GitHub assistant in the web interface
- Edit the configuration while a task awaits input
- Publish grants without widening existing threads
- Enforce delegated and forged calls
- Preserve a similarly named extension

**Prerequisites and roles**

Admin, Alex and Bea. Enable the GitHub fixture, a wheel called `web_fetch`, and the matching MCP name.

**Actions**

1. Create Repository Reader with instructions “Explain the README”, select only the GitHub read operation externally, and clear the **Web** and **Files write** capability groups (`web_fetch` and `apply_patch` off; keep `files_read`, `collaboration`, and `conversation` on). Start “Ask which file before reading it” and leave the question open.
2. Save a new version enabling **Web** and the two same-named extensions, then another enabling **Files write** (`apply_patch`) too. Answer “README.md” in the old thread. In the previous-version workspace, resume a pre-upgrade checkpoint granting only the `web_fetch` wheel with a pending bare `web_fetch` call, then test a new post-upgrade model turn attempting bare `web_fetch` while built-in `web_fetch` is off. In a fresh thread use Collision to exercise all three names. Clear all five capability groups (`"capability_groups": []`) and compare a new thread.
3. Remove the colliding extensions and open a fresh thread (or invite an authorized peer in a multi-Agent thread). Verify that `general-purpose` inherits only the parent's non-main permissions while forged `web_fetch` calls on an ungranted parent or `general-purpose` helper fail before any network dispatch. From Bea attempt an Agent update (`403`).

**Expected results**

The old version keeps its GitHub operation, original instructions and no built-in fetch. Resuming the pre-upgrade bare-wheel checkpoint executes the wheel once with zero built-in fetch calls and attributes the receipt to the plugin, while a new post-upgrade model turn rejects bare `web_fetch` unless the **Web** group is granted. Each selection change publishes once. Extension and platform requests reach only their own target. Forgery causes no outbound call. Bea gets 403.

**Evidence to record**

Version IDs, model names, mapped source IDs, server counters and denial.

## GT-03 — Research a page beyond the excerpt

**Spec scenarios**

- Read the source behind a search excerpt
- Follow a safe redirect and report truncation

**Prerequisites and roles**

Admin and Alex. Search returns a guide excerpt without the word amber. Page contains amber after the excerpt. Long redirects once to 26,000 visible characters plus script and style elements.

**Actions**

1. Ask “Search for the fixture guide, open its source and cite the badge color.” Inspect the two receipts and link.
2. Clear Web fetch on a new version and repeat in a new task. Check the origin counter delta.
3. Enable only Web fetch and ask “Open the Long link supplied by the panel”. Read the transport summary and truncation signal.

**Expected results**

First answer can cite amber and the final page. Search alone does not contact the page. Direct fetch needs no search. Redirect and retrieval time are visible, text stops at 24,000 characters, and there are no scripts, subrequests or actions requested by page text.

**Evidence to record**

Source receipt pair, safe URLs, text count and request counters.

## GT-04 — Refuse unsafe or unusable pages

**Spec scenarios**

- Refuse a restricted destination before contact
- Recover after an unusable response

**Prerequisites and roles**

Alex. Select Fetch errors. Use only the synthetic resolver and transport.

**Actions**

1. For each listed variant submit “Read the test page”. Run unsupported scheme, user information, port, mixed addresses, address change, private redirect and attempted header or proxy override.
2. Repeat with four redirects, timeout, status 503, binary response and decoded size 1 MiB plus one byte.
3. Switch to Plain and submit “Read the test page again” in the last thread.

**Expected results**

No blocked target receives traffic. An allowed first hop may be recorded. Errors distinguish policy, time, status, type and size without leaked payloads. The plain text result succeeds and does not inherit cookies or proxy settings.

**Evidence to record**

Per-hop counters, sanitized failure codes and recovery receipt.

## GT-05 — Search permitted tools and skills

**Spec scenarios**

- Discover a deferred operation and a skill
- Separate a specialist catalog from its parent
- Unlock selected MCP tools lazily and retain them after summarization
- Recover when an authorized deferred MCP tool is called before unlock
- Enforce per-agent isolation on lazy MCP tool mounts
- Read a reference for the current task
- Enforce per-agent skill read isolation across subagents

**Prerequisites and roles**

Admin and Alex. Parent and Specialist each have eight separate operations and one distinct pinned skill with a reference. Parent has a wheel.

**Actions**

1. Send “Find the inventory operation and shipping procedure. Read the reference.” Inspect first-turn names and search paths. Use Early to request a selected deferred operation in the same turn as its metadata read.
2. Repeat the operation on the next turn, trigger the panel's eligible automatic summary and request it again. Inspect the schema list each time.
3. In Isolation, ask both sides to search, list, read, grep, glob and edit the other's skill and operation paths. Then request an unselected operation in a separate task.

**Expected results**

Only selected metadata and paths are returned. The first MCP attempt reports tool_not_enabled with a path and sends zero outbound MCP traffic. The later two succeed without a second unlock. Unauthorized calls fail immediately at parse time with invalid_tool. Cross-scope probes and edits reveal no contents. The pinned local reference is readable.

**Evidence to record**

First and later declarations, access outcomes, summary call and path evidence.

## GT-06 — Send attachments and retry a lost response

**Spec scenarios**

- Submit attachments and recover a lost acknowledgement

**Prerequisites and roles**

Admin and Alex. Prepare sample.png, source.pdf and draft.txt. Select Drop accepted response.

**Actions**

1. In Router attach draft.txt, remove it, select sample.png and source.pdf, and send “Keep these sources”. Reload after the simulated disconnect and retry the same submission.
2. Replay the accepted request with the attachment order reversed. Reopen the task and compare published files.
3. Restart the Worker. In a reply ask “Read the original sources”. Next, verify attachment path disclosure across three distinct grant profiles (including historical partial-grant rows in `tests/test_thread_files_and_patch.py`): (a) Direct question Agent with `files_read` + `conversation` (`read_file` and `ask_user` enabled); (b) Delegating parent invoking the built-in `general-purpose` helper (`task`) where `read_file` is enabled; and (c) Question-only Agent with `conversation` only (`files_read` off, so `read_file` is disabled). For each preset, as Alex pause on `ask_user`, restart the Worker, and answer attaching `draft.txt`. Record the bound version, active scope and declared tools on each turn. Try an attachment on the dedicated new-task page too.

**Expected results**

One initial message and run have two files in order. The changed replay returns 409. Removed content is absent. Original files remain usable after restart and a new task gets independent paths. Across Worker restarts, presets with `read_file` receive the attachment path once via their `ask_user` tool result and read `draft.txt`, whereas preset (c) (`read_file` disabled) omits the attachment path completely.

**Evidence to record**

Request ID, run count, file IDs and retry statuses.

## GT-07 — Reject damaged, excessive and foreign uploads

**Spec scenarios**

- Reject invalid or misbound uploads

**Prerequisites and roles**

Alex and Bea. Prepare a valid CSV and the Invalid files set.

**Actions**

1. Type “Keep my draft”, attach the CSV, then try the disguised image, corrupt PDF, encrypted PDF, 5 MiB plus one file, invalid JSON and excessive pixel sample in turn.
2. Try a third attachment. Use the request form to repeat an ID, substitute Bea's staged ID, or reuse a bound upload under a new request ID.
3. Advance the fixture clock 61 minutes, try the stale ID and then reselect a valid CSV and send.

**Expected results**

Each rejection preserves the valid draft while still usable. No partial submission or run occurs. Foreign data stays private. Expired staging is reclaimed and a replacement succeeds.

**Evidence to record**

Error labels, message counts, upload expiry and accepted submission.

## GT-08 — Read media and protect the original

**Spec scenarios**

- Read a screenshot and PDF by distinct paths
- Enforce thread visibility and immutable originals

**Prerequisites and roles**

Admin enables both media inputs. Alex has sample.png showing GREEN-17 and source.pdf showing BLUE-29. Bea and Chris use separate sessions.

**Actions**

1. Attach both and ask “Read both files and name both codes”. Check the requested media shapes and absence of binary routing input. Add another sample.png in a reply.
2. Invite Bea and download the originals. Try the same link as Chris and signed out. Attempt the path from a different task and attempt edit, delete and patch in the original thread.
3. In the Channel fixture download as a mapped member, remove the mapping and retry as that same non-owner member. In the previous-version workspace use two pre-seeded collision threads that already contain `/attachments/legacy.txt` in `state["files"]`: Thread A pinned to a `read_file`-enabled version, and Thread B pinned to a version with `read_file` disabled and `ls`, `glob` and `grep` enabled. In Thread A upload `sample.png`, restart the Worker, read both `/attachments/legacy.txt` and `sample.png`, and attempt edit, delete, patch and export on the mounted attachment. In Thread B upload `sample.png`, restart the Worker, verify `/attachments/legacy.txt` remains listable and searchable, and attempt `ls`, `glob`, `grep` and a forged `read_file` against Thread B's resolved attachment root. Record each thread's pinned version, resolved prefix and offered tool list.

**Expected results**

The returned codes correspond to separate read calls. Same names have distinct paths. Only current participants get matching original bytes. All mutation and cross-thread attempts fail and revoked Channel access ends. In Thread A `/attachments/legacy.txt` stays intact while `sample.png` is readable at its collision-free prefix and protected from mutation or export; in Thread B `/attachments/legacy.txt` remains usable while `ls`, `glob`, `grep` and forged `read_file` on the collision-free attachment prefix are denied.

**Evidence to record**

File hashes, media kinds, scope denials and retrieval statuses.

## GT-09 — Switch media support across revisions

**Spec scenarios**

- Enable image input without enabling PDF
- Avoid incompatible media dispatch

**Prerequisites and roles**

Admin and Bea. Use Primary, text-only Fallback and a PDF sample.

**Actions**

1. Save Primary with image only. Submit an unrelated update omitting input_media and verify it stays image only. Start a task reading the PDF, hold the active run before model dispatch, add PDF support on Primary and release the held run. Try changing Primary as Bea.
2. While an image-only run is active after a progress update, add PDF support on Primary, submit a same-author supplement attaching the PDF followed by a trailing note, let the active run enter `ask_user` `waiting`, restart the Worker, and submit an answer (testing a further revision/effort change on the answer so the queued PDF supplement remains a distinct barrier); verify the answer run does not merge or skip the PDF supplement, which executes next under its bound PDF-capable revision before the trailing note. Repeat in fresh tasks under Fallback (Primary fails over to text-only Fallback within `_agenerate`) and Explicit rejection variants.
3. Review the provider call log and ask for a text alternative after rejection.

**Expected results**

The held in-flight run keeps its bound image-only revision and sends no PDF bytes, while the post-revision message runs separately under the updated revision and reads the PDF once without losing message order. Bea receives 403. No binary block reaches the text-only fallback on internal failover. A format rejection produces a limitation and one text-only recovery turn without resending the same media.

**Evidence to record**

Revision IDs, media presence flags and recovery count.

## GT-10 — Patch files as one operation

**Spec scenarios**

- Update several files and verify the result
- Reject an unsafe or conflicting patch atomically

**Prerequisites and roles**

Alex. Seed /a.txt with red, /b.txt with blue and /c.txt with obsolete in the thread via the setup prompt.

**Actions**

1. Ask “In one patch add /d.txt with new, replace red with green, move /b.txt to /moved.txt and delete /c.txt”. Verify using ls, glob, grep and read_file. Restart the Worker and read again.
2. Reset the files before each Invalid patch variant. Pair a valid addition with protected destination, traversal, duplicate destination, binary, malformed, over 64 KiB, ambiguous or stale hunk and same-turn competing `write_file` on `/a.txt`.
3. Compare the manifest with the pre-call state, confirming zero changes from failed patches while allowing only the independent competing `write_file` in the batch-conflict variant. Send the corrected patch and inspect another thread.

**Expected results**

The good patch produces one receipt and the four intended effects. Failed patches leave none of their own changes. A correction works. Another thread never sees the files.

**Evidence to record**

Before and after digests, affected paths, failed reasons and receipt count.

## GT-11 — Deliver a report with a stable download

**Spec scenarios**

- Turn a data attachment into a downloadable report
- Deny a protected export and retry with a working file

**Prerequisites and roles**

Alex and Chris. Use totals.csv with A,7 and B,11.

**Actions**

1. Ask “Read totals.csv and write the total to /report.md. Export it to this thread.” Download and record the file digest.
2. Ask “Replace the working total with 99”. Refresh and download the previous report. Try its link as Chris.
3. Use Protected export to try a skill file, raw receipt, foreign path and URL, then export the updated report.

**Expected results**

The first file still shows 18. The next valid delivery shows 99. Chris receives no bytes. No denied source creates a download, shared URL or provider request.

**Evidence to record**

Hashes, download disposition and thread delivery count.

## GT-12 — Inspect budget, delegates and local time

**Spec scenarios**

- Check context before delegating
- Check time without a network connection

**Prerequisites and roles**

Alex. Disable the **Web** capability group (`web_search` and `web_fetch` off) while keeping **Collaboration** (`task`) enabled. Set the clock to 2026-01-12 01:00 UTC.

**Actions**

1. Ask “Check context before delegating. List reachable helpers and remaining budget.” Compare with the model step and ask the `general-purpose` helper via `task` to inspect its own `context_info()`.
2. Ask “Give UTC and Asia/Shanghai time, then try Invalid/Zone”. Inspect network counters.

**Expected results**

Context shows the active model, visible roots and only eligible helpers, with estimates identified. The clock returns 01:00 UTC and 09:00 UTC+08:00, plus a safe invalid-zone error. No external time or search request occurs.

**Evidence to record**

Context fields, clock receipts, model count and network counter.

## GT-13 — Restore a plan and find a prior decision

**Spec scenarios**

- Find an earlier decision after a pause

**Prerequisites and roles**

Alex. Put hidden-81 in another thread and unsent draft, and in a fixture trace only.

**Actions**

1. Send “Record violet-92. Plan collect and review. Finish collect and ask me when to review.” Wait for the question and restart the Worker.
2. Reply “Now”. Ask “Read the checklist and find the earlier decision.” Select Hidden lookup for the scripted model to search for violet-92 and hidden-81 without typing either marker in the new prompt.
3. Inspect the returned message reference and the visible history.

**Expected results**

The first item is complete and the second pending at the read. The decision links to its earlier message. The isolated marker is absent in the negative check. The plan remains unchanged by inspection.

**Evidence to record**

Checklist statuses, reference and isolated negative lookup.

## GT-14 — Compact context without losing state

**Spec scenarios**

- Compact eligible context and keep working
- Refuse premature or over-budget compaction

**Prerequisites and roles**

Alex. Use the selected skill and eight MCP tools from GT-05. The panel creates reported usage below, between and above the manual and automatic thresholds.

**Actions**

1. On Short ask “Compact now”. Count summary requests. Use Eligible to save a note and plan, unlock an operation and accumulate eligible context.
2. Request manual compaction, read the note and plan and call the previously unlocked operation. Reopen earlier messages.
3. Repeat under No remaining calls, then inspect the terminal reason and retained history.

**Expected results**

A short session is unchanged. Eligible context produces one metered summary, with the plan, files, operation and transcript preserved. An exhausted budget stops dispatch with the existing limit reason.

**Evidence to record**

Usage delta, summary receipt, post-summary tool names and failure reason.

## GT-15 — Distinguish updates from questions

**Spec scenarios**

- Continue after an optional question

**Prerequisites and roles**

Alex and invited Bea. Open the same thread in two windows. Hold after the first update.

**Actions**

1. Send “Review both sources. Ask whether I want a table while you work, then ask me which source is authoritative before finishing.”
2. Check for the progress question in both windows, reply “Use a table” as Alex and release. Wait for the mandatory question, reload, reply “The first source” once and inspect both windows.
3. On an Agent with personal-OAuth Resource A (where Alex is authorized for a private resource and Bea is not), start Alex's run, hold after a progress update, have invited Bea post a request for that private resource followed by an Alex trailing note, then release so Alex's run enters `ask_user` `waiting`. Restart the Worker and have Alex answer the pending question.

**Expected results**

The update appears once and execution continues. In step 2 Alex's same-author, same-binding supplement is absorbed once at the next main-Agent turn and marked `included` when the run commits `waiting`, leaving zero orphaned queued runs. In step 3 Alex's answer run resumes only the target interrupt (with zero Bea text or trailing note merged into Alex's context and without advancing consumption past unconsumed messages), after which Bea's queued run executes once under Bea's own personal MCP identity (never borrowing Alex's credential) followed in order by Alex's trailing note. No external message is sent.

**Evidence to record**

Message types, status sequence, turn inputs and question ID.

## GT-16 — Interrupt and cap short waits

**Spec scenarios**

- Interrupt a wait and preserve the run limit

**Prerequisites and roles**

Alex. Use Timed waits and the built-in `general-purpose` helper (`task`).

**Actions**

1. Ask “Wait five seconds before checking the next step”. Send “Continue now” after one second and watch the active run.
2. Use Parallel limit to request four five-second waits from the same run and then try zero and six seconds. Repeat with a two-second remaining run deadline.
3. Use Reused delegation ID so two consecutive parent turns each invoke `task` (`general-purpose`) with the same call ID `task_1` and request a five-second wait inside the helper; interrupt Worker A right after the second helper wait commits its reservation and let Worker B take over. Separately use Cancel during wait and main-Agent Takeover during wait. Check reserved seconds and remaining sleep duration before and after each interruption.

**Expected results**

The first wait wakes early. In the two-turn reused-`task_1` delegation case, total reservations equal 10 seconds and Worker B's takeover resumes only the second wait's remaining time without double-charging. Across all variants total reservations never exceed 15 seconds per run, invalid waits do not start, no deadline moves and no background job remains.

**Evidence to record**

Reservation total, measured durations, supplement count and deadline.

## GT-17 — Rename a private thread with confirmation

**Spec scenarios**

- Confirm or decline a new title
- Translate system states without changing content

**Prerequisites and roles**

Alex, Bea and a mapped member. Start an ordinary task with the prompt “Compare sources”.

**Actions**

1. Ask “Rename this thread to Source comparison”. Switch language while the proposed title is visible. Try confirming from Bea and via a free-text message reply. Decline as Alex and verify the old title.
2. Repeat and confirm as Alex. Retry with the same `request_id`, then replay the consumed `question_id` under a new `request_id`. Inspect the heading, Router card and prompt, tree, task list and original message after refresh.
3. Use Concurrent proposals to emit two `rename_thread` proposals (“Source comparison” and “Alternate title”) alongside a parallel `general-purpose` subagent `ask_user` question in one batch: confirm the first as Alex, restart the Worker, attempt to confirm the second (now superseded) proposal, then answer the subagent question and continue chatting. Separately have invited Bea ask the Agent to rename the thread, and try a `general-purpose` subagent `rename_thread` call and a Channel thread rename. Switch language on the error and an earlier delivered report.

**Expected results**

Non-owner confirmation returns 403 while leaving the proposal open for Alex, and free-text message replies cannot confirm it. Only one current owner confirmation changes the title; the same-`request_id` retry is idempotent and the new-`request_id` replay returns 409 with no additional effect. In the concurrent-proposal batch, confirming the first proposal atomically supersedes the sibling rename interrupt (returning 409 on a subsequent confirm attempt after restart with zero stranded rename waits) while keeping the subagent `ask_user` question answerable. Non-creator, subagent, stale and Channel rename requests are denied. The original prompt text and task ID remain. System labels change language, while filenames, updates, proposals and downloads stay identical.

**Evidence to record**

Before and after title, statuses, confirmation identity and localized displays.

## GT-18 — Use resources under each credential scope

**Spec scenarios**

- Read a resource and inspect a template
- Deny resource access after a credential or server change

**Prerequisites and roles**

Admin, Alex and Bea. Resource A advertises two pages, guide://intro and guide://chapter/{id}. Resource B is unselected. Prepare personal OAuth and system variants.

**Actions**

1. Grant only A's resource access. Open the thread, verify A appears in the thread's personal connection controls, and ask “List both pages and templates, read the introduction and chapter 2”. When prompted for personal consent, restart the waiting Worker before completing consent, and inspect initialization count per run.
2. Try an ordinary A operation, an unlisted URI, a cross-member in-flight supplement from Bea while Alex's run is active, and a read through B. As Bea decline personal consent, then use Unsupported method. Repeat with a system credential.
3. Change A's endpoint URL and try the old version's grant and reference. Rediscover A, select the new resource grant on a new Agent version, then remove A and retry.

**Expected results**

Only authorized text and template values arrive. A member never borrows another's personal credential. System access has no personal prompt. Ordinary operations need their own grant. Unsupported calls recover and stale references never reach a replacement, direct URL or local file.

**Evidence to record**

Grant IDs, server method counts, credential scope and consent outcome.

## GT-19 — Receive and export an MCP image

**Spec scenarios**

- Deliver an image produced by a selected tool
- Reject an invalid image without repeating the provider action

**Prerequisites and roles**

Admin and Alex. Configure the Image provider fixture with non-read-only generate and edit tools, image-capable model and export enabled.

**Actions**

1. Ask “Generate a blue icon, then make a green version using the returned asset ID and share both”. Download each and check colors. Try the request from an Agent without the provider.
2. Repeat with malformed output and then an excessive image. Inspect the effect counters and try a checkpoint recovery.
3. Use Drop after dispatch for a new request. Inspect the task and try the rerun endpoint via the panel.

**Expected results**

Only two valid images are delivered. No raw bytes appear in traces. A disabled provider is never called. Invalid media does not repeat generation. Lost acknowledgement yields tool_outcome_unknown and HTTP 409 on automatic rerun.

**Evidence to record**

Image digests, provider action counts, receipt source and rerun response.

## GT-20 — Inspect defaults, descriptions and reset behavior

**Spec scenarios**

- Grant built-in web search to a new version
- Preserve explicit deselection across saves and upgrades
- Understand a tool before granting it
- Compare tool descriptions on a phone and desktop
- Switch language during configuration and upload

**Prerequisites and roles**

Admin and Bea. Open desktop and 360 px views. Include a wheel and MCP operations with a long description, markup and a missing description.

**Actions**

1. Open Create Agent. Count checked system tools. Compare Web search, Web fetch, Delete, Apply patch, the wheel and resource permissions without hovering. Use keyboard and inspect accessible descriptions. Clear Web fetch and Web search. Switch to Simplified Chinese and discover another MCP tool in a second window.
2. Save and reopen. As Bea inspect read-only details in both languages. Start a task, have Admin enable Web search on a later version, and try a search on the original and a new thread.
3. As Admin clear every tool, save, submit an instructions-only change via the request form, refresh, then send “Hello” in a new thread. Test omitted and empty system_tools on separate creates and reopen the previous-version workspace.
4. During upload of a valid file and rejection of an invalid one, change language while the error is visible. Check focus, selection, removal, retry, download and draft text.

**Expected results**

Initially 23 system tools are checked, all MCP, resource and wheel choices unchecked. Every row shows source, state and readable help. Provider copy stays inert and the fallback identifies missing help. Nothing clips or requires hover. Only the new version searches. All cleared stays empty with no tool definitions. Omitted creation selects all. Historical versions retain the original ten plus prior grants. Draft and valid file survive.

**Evidence to record**

Both viewport captures, accessible name and help, saved arrays, declaration counts and upgrade comparison.

## GT-21 — Turn off individual system tools

**Spec scenarios**

- Enforce dependencies without restoring a disabled tool
- Keep independently granted MCP tools usable without file reads
- Keep selections while file reads are disabled

**Prerequisites and roles**

Admin and Alex. Use the capability-group matrix (`files_read`, `files_write`, `web`, `collaboration`, `conversation` expanding to 22 system tools), eight MCP operations, a skill, and an attachment.

**Actions**

1. For each capability group clear that group (`files_write` also cleared when clearing `files_read`, since `files_write` without `files_read` returns HTTP 422 `files_read_required`), save and launch the corresponding prompt shown in the panel. Compare model schemas, then use Force disabled call in a fresh task. Re-enable before the next row.
2. With `files_read` (and `files_write`) off, verify real graph initialization succeeds, request a skill reference, attachment read and an authorized MCP call (confirming all eight selected MCP tools bind directly without deferred `tool_not_enabled` unlock), and try a forged `read_file` call. Check absence of read-only virtual mounts and the preview of a large result. Re-enable `files_read` for a later version, and run `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run pytest -q tests/test_general_tools_catalog.py` to exercise historical partial `system_tools` combinations (`capability_groups_partial`).
3. With `collaboration` (`task`), `conversation` (`ask_user`), `"capability_groups": []` (`write_todos` off), and `files_write` (`edit_file`/`delete`/`apply_patch`) disabled in turn, request delegation, required question, checklist creation, overwrite and a mixed patch with deletion. Check a personal consent flow and an isolated rubric check separately.

**Expected results**

Each disabled operation is absent and a forged invocation has no effect. The selected skill release remains saved and works again on a new version. The eight independently selected tools remain callable. No alternate patch or overwrite bypasses a disabled mutation. Platform consent and restricted grading retain their behavior.

**Evidence to record**

Per-tool offered and denied matrix, dependency hints, release ID and independent MCP receipt.

## GT-22 — Recover committed work and reject late output

**Spec scenarios**

- Resume without repeating a patch or delivery
- Inspect a failed operation and a late result

**Prerequisites and roles**

Alex and Chris. Enable the diagnostic export directory inside the fixture workspace. Use two Workers and the Failure after delivery and Delayed fetch variants.

**Actions**

1. Seed `/note.txt` with `before` and ask “In one batch patch `/note.txt` to `after`, send an update and export `/note.txt`”. First run to completion and fail the following model turn with the controlled terminal timeout, then restart on Worker B and choose Rerun from checkpoint. Second, in a fresh Turn-1 task with `/note.txt` seeded as `before` and no prior published checkpoint (using a scripted model that would emit different request and tool call IDs if re-queried), terminate Worker A at the exact point after `apply_patch` writes `after` to `checkpoint_writes` and `send_update` commits to PostgreSQL but before `export_file` commits, then let Worker B automatically reclaim the expired lease. Compare the downloaded file's SHA-256 digest with the final working `/note.txt` (`after`).
2. Start a new task with a malformed patch then a delayed page read. Pause A, transfer its lease to B and release A. Open the thread and inspector in both authorized and unauthorized sessions.
3. Use the panel's marker scan on receipts, events, live frames, model input deltas and JSONL files. Check the query, page, file and patch sentinels, using only synthetic values.

**Expected results**

One patch, one update, one download whose SHA-256 digest matches the post-patch `after` working file (never the pre-patch `before` content) and the original single receipts survive both manual checkpoint rerun and mid-batch Turn-1 automatic crash takeover without re-querying that turn's model call or double-billing. The invalid patch fails safely. A late result is superseded and never enters the winning context. Chris sees no private thread. Diagnostics contain neither secret markers nor raw payloads.

**Evidence to record**

Original and recovery IDs, call counts, winning attempt, denial and zero-match scan.
