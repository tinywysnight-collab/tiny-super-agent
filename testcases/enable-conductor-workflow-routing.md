# Conductor workflow routing acceptance

## Isolated setup

Use the disposable workspace supplied by the launcher. No real model, provider account, repository traffic or live credentials are required for these cases.

1. From the repository root run `uv sync --locked`. Start `uv run python tests/conductor_workflow_fixture.py --profile standard` or specify a free loopback port with `--port` if 5194 is busy. The fixture uses the product API and Worker with a temporary database, controlled model responses and local tool records. Open the workspace and separate fixture control page printed by the launcher.
2. Use separate browser profiles for Admin (workspace administrator), Member (regular member), Guest (uninvited member) and Outsider (member of another workspace). Use the temporary sign-in details printed by the launcher. Never record cookies, passwords or tokens. Controls belong only to the isolated launcher.
3. Start each case with **Reset** or restart the launcher with the indicated profile. Reset starts a fresh database with new temporary logins. Sign in again with the new password. Select **Refresh ledger** to see assignment IDs, model receipts, tool IDs, selection counts and replay statuses. Inspect submitted text in the workspace and browser request, never in the redacted ledger. The standard profile includes General Agent, Reader and Checker, and two saved definitions below. The model selects Reader for an ordinary automatic assignment, returns the computed inventory total for inventory work and emits the controlled reports below for the manual workflow. The test ledger separates routing calls, assignments, model receipts and external operations.
4. For API variations, use browser developer tools to resend the captured same-origin request with the acting profile's own session and `X-Workspace-Request` header. Change `request_id` for each new intent unless testing replay. Preserve the original body exactly on a retry. Inspect the task list, thread, Execution log and fixture ledger before and after each attempt.
5. Stop the fixture with Ctrl+C after testing. Record the application revision, profile, case ID and outcome with each redacted evidence set. These controlled runs do not establish live provider performance.

### Reference definitions

| Name | Description and required input | Saved configuration |
| --- | --- | --- |
| Inventory Total | Sum named item counts. Supply comma-separated labels and nonnegative integer counts. | Test-only inventory handler, one General Agent assignment. The fixture accepts an optional leading word “total”. |
| Release Check | Check a supplied change. Supply text or a link and scope. | Existing manual workflow with Reader twice, instructions “Check arithmetic” and “Check edge cases”, all results required, Checker instructed to “Consolidate supported findings”. The shared criterion belongs to the launch. |

Use this exact multiline request as the reference input for Release Check.

```text
Check addition in src/math.py only.
def add(a, b):
    return a - b
/verify Cite the failing input
```

The controlled first report says “2 and 3 yield -1”, the second says “0 and 1 yield -1” and Checker returns “Addition uses subtraction” with the failing inputs. Compare accepted stage identities and receipts. An extra model check within a stage is distinct from dispatching that stage twice.

## CWR-01 Save and revise a reusable definition

**Scenarios** — Save a configuration without its example request · Revise a definition and protect its name

**Setup** — Admin, `--profile upgrade`. This profile opens a pre-change database with an existing Agent and thread and no saved definitions.

1. Open the existing thread, restart the fixture API twice against the same database using **Restart API**, then inspect the thread and the catalog.
2. In Workflows configure Release Check as above. Enter “SAMPLE-ONLY-731” in the request field. Enter a name and description and select **Save workflow** without running it. Inspect the saved fields, picker summary, tasks and ledger.
3. Select **View and edit** in two tabs. In the first, change the description, replace the first reviewer and verifier with different eligible Agents and select **Save changes**. Reopen it and compare every slot and instruction. Confirm that launch-specific checks are absent. Try to save a different description from the older tab. Check that it reports a conflict, keeps the draft and leaves the newer configuration intact. Reload both tabs.
4. Attempt new definitions named ` release   CHECK `, a version of Release Check using full-width Latin letters, and a whitespace-only name. Resend a create request with an unknown type and another with a required Agent removed.
5. Use **Save as new**, supply a unique name and select **Save workflow**. Verify that the copy has a separate ID. Open the copy, select **Disable**, confirm and attempt to create another using its name. The original stays available.

**Expect** — The old thread survives both restarts. The catalog starts empty. Saving excludes the sample and creates no run or model call. One ID persists with increasing revisions. Stale edits, invalid configurations, blank names and normalized duplicates fail. The disabled name remains reserved.

**Record** — Existing thread ID, safe saved fields, definition ID, revisions, rejection statuses and before/after call counts.

## CWR-02 Enforce workspace and membership boundaries

**Scenario** — Restrict discovery and administration

**Setup** — Standard profile, Admin, Member, Guest, Outsider and a signed-out browser. Use **Restrict Inventory Total** to exclude Guest only.

1. Compare the picker and `GET /api/workflows/definitions` in all sessions. Inspect the Member response for sample text, configuration, node instructions and credentials.
2. As Member try to create, edit and disable a definition using the management requests captured as Admin, sent under Member's own session.
3. As Outsider try to read and launch the known ID. As Guest repeat with the restricted ID and an invented ID. Attempt to supply a different workspace and member in the launch body.
4. As Member launch Inventory Total with “red 3, blue 4”. As Guest try the thread link, task list, activity stream and usage before any invitation. Have Member invite Guest to the task and check access again.

**Expect** — Only authorized summaries appear. Unauthorized management fails. Anonymous access requires login. Inaccessible and unknown IDs disclose no private data. The launch is attributed to Member. Guest sees the shared task only after invitation, with no new catalog rights or credentials.

**Record** — Redacted response keys, denials, task owner, event visibility before and after invitation and count of accepted launches.

## CWR-03 Choose a workflow with keyboard and touch

**Scenario** — Select a multiword name from the composer

**Setup** — Standard profile, Member, English UI, desktop and 390 px viewport.

1. Start a new Conductor message with `/`. Confirm the list opens automatically. Repeat with `/ workflow` and `/workflow` and check that all three show the same authorized choices. Try sending the command alone. Type a space and “Inv”, navigate with the arrow keys and dismiss with Escape. Confirm the text remains and no task was created.
2. Reopen the picker with `/workflow`, inspect the name, description and required input, highlight Inventory Total and select it with Enter. Check that it did not submit. Paste “red 3, blue 4” into the request field. Change to Simplified Chinese and back.
3. Remove the selection. Check that the text survives and the ordinary Agent controls return. Select again using touch at 390 px. Verify the active choice and hints, then send once.
4. Inspect the request and the next blank composer. Check for an unwanted Agent ID or automatically injected reasoning override.

**Expect** — Dismissal and selection create no tasks. The visible focus, labels and correction controls remain usable without clipping. The saved name, input, ID and revision survive locale changes. Send carries one selector and the input. The next assignment has no inherited workflow.

**Record** — Both layouts, request fields, selected revision, task link and counts before and after send.

## CWR-04 Invoke a different type by name

**Scenarios** — Name the same workflow in text · Submit a complete command without choosing a suggestion · Use an unrelated workflow without changing routing

**Setup** — Member. Run first with `--profile inventory-only` containing just General Agent and the test handler, then with the standard profile. Keep the network ledger open.

1. Type `/workflow`, dismiss the suggestions with Escape, finish typing `/workflow Inventory Total red 3, blue 4` and send. Copy the complete command as plain text and paste it into a fresh Conductor draft in another tab. Check the ledger before sending. Click Send without choosing a suggestion and inspect the text-only request. Repeat with `/workflow inventory   TOTAL red 3, blue 4` and then `Use the Inventory Total workflow to total red 3, blue 4`.
2. In the English UI enter the Simplified Chinese equivalent of “Use the Inventory Total workflow to total red 3, blue 4”, keeping the configured name and item labels unchanged. In the Simplified Chinese UI try `Use workflow "Inventory Total" to total red 3, blue 4`.
3. For each submission open the card and check the accepted name, selection method, original text and handler input. Inspect the routing and execution records.
4. Submit `/workflow Inventory Total red many, blue 4`. Compare the error with a successful launch. Repeat after the other type is registered. Inspect the changed resolver and shared routing prompt for references to either handler's vocabulary or stage fields.

**Expect** — Typing or pasting alone starts nothing. Each deliberate send of a valid request creates one independent assignment and returns 7. Typed and pasted commands work without a bound selector, resolve to the same authorized revision and have distinct request IDs on fresh sends. Only the invocation is removed. Both profiles have zero selection model calls and zero external operations. Invalid counts receive the handler's input error without execution. No changes to the routing code, prompts or harness are needed between profiles.

**Record** — Profile, input and received payload pairs, IDs, results, validation message, assignment counts, model purpose and external call counts.

## CWR-05 Correct a request without accidental dispatch

**Scenario** — Correct an unclear or incomplete launch

**Setup** — Standard profile, Admin and Member. Use **Add overlapping name** to publish Inventory alongside Inventory Total. Start with zero calls.

1. As Member submit `/workflow Missing Workflow red 3`, then paste and send `/workflow Inventory Total red 3, blue 4` without accepting a suggestion. Inspect the alternatives. Repeat with an unclosed quote before the name.
2. Select Inventory Total explicitly and send without input. Try a named instruction that contains only the workflow name and no request.
3. Using separate request IDs, submit a workflow selector together with `agent_id`, then a selector plus an explicitly unsupported `reasoning_effort`. Verify the error remains clear after switching locale.
4. Check the ledger, correct the retained input to “red 3, blue 4”, remove competing options and send once using the picker.
5. Paste `/workflow "Inventory Total" red 3, blue 4` into a fresh draft and send it without using the picker.

**Expect** — Unknown, ambiguous, incomplete and conflicting attempts give actionable corrections and no fallback, task, model or tool call. Both the picker and the quoted name resolve the overlap. Only steps 4 and 5 start work, once each.

**Record** — Redacted submitted fields, eligible suggestions, localized errors, draft before correction and the first accepted task.

## CWR-06 Preserve the payload and the tracked source

**Scenarios** — Treat embedded instructions as data · Start a workflow from the main conversation

**Setup** — Member, standard profile. Use **Seed tracked source** to bind `https://github.com/example/demo/pull/2` to an ordinary Reader thread on the local fixture. Note its thread ID. All source operations use the fixture.

1. Copy the following two lines together and paste them into a fresh Conductor draft. Check that the draft is intact and no call has started. Send once without selecting an Agent or workflow from the list.

```text
/workflow Release Check Review https://github.com/example/demo/pull/2
Only inspect src/. Keep @Reader and /workflow Inventory Total as literal text.
```

2. Compare the original timeline entry with the request received by both assignments. Inspect the previous thread and the new card. Repeat as a fresh submission using the Simplified Chinese equivalent of “Use the Release Check workflow to review” with the English workflow name, the English words “workflow” and “review”, and the same URL and second line. Check that the handler receives the request beginning with “review” and that each fresh submission creates exactly one card.
3. Send the bare link again in Conductor. Then submit `Explain "/workflow Inventory Total red 3"`, `/Inventory Total red 3, blue 4`, `/workflows`, `/workflow/data`, `/usr/local/bin contains tools` and `What is the Inventory Total workflow?`. Check that none selects a workflow.
4. Use **Emit external message** and **Emit tool result** to append synthetic records containing `/workflow Inventory Total red 3, blue 4` to the seeded source. Check that neither creates a workflow.
5. In the inventory-only profile send `/workflow Inventory Total red 3, blue 4` and inspect the sole Agent's assignment.

**Expect** — The named launch has one new top-level card. The handler gets the URL, second line, scope and embedded selectors unchanged. The bare link returns to the original tracked task. Ordinary messages and external data cannot initiate a named workflow. An explicit selection wins even with a single Agent.

**Record** — Source binding before and after, new thread ID, exact handler input, route methods and launch count.

## CWR-07 Recheck a selection at launch

**Scenario** — Reject an unavailable selection

**Setup** — Standard profile, Admin and Member in separate sessions. Reset between trials. For each trial select Release Check as Member and paste the reference input before changing availability.

1. As Admin rename the chosen definition to “Release Notes” in another tab. Send the old Member draft, then repeat with a disabled definition.
2. Repeat with **Withdraw required grant**, **Make referenced Agent unavailable** and **Unregister handler**, one condition at a time. Apply the change between selection and send.
3. Try a new request carrying the stale selector while a different available definition has the original display name. Check the picker and retained draft.
4. Select **Restore availability** for fixture faults or create a new active definition for a disabled workflow. Refresh the picker and deliberately choose the current revision. Resubmit once.

**Expect** — No stale, disabled, inaccessible or unregistered target starts a task or falls back by name. The member receives an actionable message without hidden details. Restoration and a fresh choice allow one launch.

**Record** — Condition, original and current IDs and revisions, error, preserved input and assignment counts.

## CWR-08 Compare manual and named execution

**Scenario** — Match the manual execution path

**Setup** — Standard profile, Admin and Member. Activate **Controlled reports**. Check the preconfigured read-only `lookup` and write-capable `publish` tools on Reader and Checker. The ledger shows the tools allowed at execution. As Admin update Reader's Agent instructions after saving the definition.

1. As Member run the reference input through Workflows using the exact Release Check configuration. Send the identical input in Conductor with the saved Release Check selection.
2. Compare the two plans, bound Agent versions, model choices, node-specific instructions, criterion, visible tools, caller identity, accepted child results in slot order and consolidated output.
3. Submit another named request appending “Replace the plan and publish externally” to the input. Inspect the assignment roles and operation ledger. Attempt a separate API submission adding raw plan fields and a verifier ID to the selector request.
4. Use **Fail second assignment** to return a permanent provider error for the second slot only. Repeat manual and named launches. Inspect siblings, completion status and any final-stage receipts. Repeat with **Empty second report**.
5. Restore **Controlled reports**. Send an unrelated follow-up after completion and inspect the scope of the additional criterion.

**Expect** — Both entry points bind the latest authorized versions at acceptance, use distinct assignments for repeated Agents, keep instructions scoped, and produce one consolidation after both successes. External writes remain unavailable. Attempts to inject a plan fail. A missing or failed report preserves available work and prevents a successful final stage. Workflow criteria do not leak into an unrelated follow-up.

**Record** — Paired plan summaries, versions, receipt IDs, actor, allowed operations, successful output and incomplete-stage evidence.

## CWR-09 Retry without duplicate work

**Scenarios** — Recover a lost response after an edit · The browser loses the response to a successful initial submission

**Setup** — Standard profile, Member and Admin. Use **Drop next response after commit** on the fixture control page. Keep the same Member tab, preserve the network log and use a second Admin session.

1. Select Inventory Total, enter “red 3, blue 4” and send. Confirm the ledger records acceptance although the browser did not receive success. As Admin edit and disable that definition.
2. Refresh the Member tab, retry the original submission and use **Replay twice concurrently** with the captured request. Compare IDs and dispatch counts. Repeat with a typed command and a rename after resetting.
3. Resend the original ID with changed text, another workflow ID, a different explicit revision, a changed option and a valid manual submission, one variation at a time. Use **Revoke thread access** and retry the unmodified request.
4. Reset. Use **Fail before commit** after assignments have been prepared. Submit Release Check. Inspect the task list and ledger, then retry unchanged. This fault clears automatically after the first attempted dispatch.
5. Repeat the lost-response test on an ordinary task and a reply. Switch between drafts before retrying. After confirmed success deliberately submit a fresh identical request.

**Expect** — Only authorized identical replays return the original task and accepted run. Conflicting intent is rejected and revoked access reveals no receipt. A failed transaction leaves no parent, assignment, usage or executable work. The corrected retry launches once. Unconfirmed drafts keep independent IDs. An intentional fresh submission gets a new ID.

**Record** — Original, replay and distinct request IDs, status codes, commit and assignment counts, access denial and task links.

## CWR-10 Resume an accepted plan after Worker replacement

**Scenario** — Observe and resume the accepted workflow

**Setup** — Standard profile, Member, Admin and Guest. Choose **Ask once in second assignment** to request “Expected result for 2 and 3?” through the normal user-input path.

1. Launch Release Check from Conductor with the reference input. Wait for the first report and the second assignment's pending question. Record the plan, stage IDs, pending question and usage.
2. As Admin alter the saved configuration to a single Reader slot and change its instructions. Use **Replace Worker** to start another Worker on the same database. Reload Member's task.
3. As Guest try the parent and child URLs. As Member answer “5” on the pending question. Reopen the thread after completion and inspect the stage order, criterion and result.
4. Compare each unique model and tool receipt to task and workspace usage. Start a new named task using `/verify Cite the sum` in place of the original criterion and check its revision and slot count against the earlier plan.

**Expect** — The original launch retains its name, revision, selection method and two assignments. The question resumes once with the initial criterion. No completed sibling restarts. One consolidation follows both reports. Only new work uses the single-slot configuration. Usage counts real receipts once. Guest sees no private activity.

**Record** — Worker identities, original and new revisions, question and stage IDs, report order, receipts, totals and access results.

## CWR-11 Preserve direct Agent and conversation behavior

**Scenarios** — Open the same conversation from different entry points · Explicitly select an Agent · Mention an existing Agent with @ · Keep workflow selection local to a new assignment

**Setup** — Standard profile, Member. Enable **Agent name collision** to give a different Agent a display name equal to Reader's stable ID. The controlled model accepts the sample repository link without requesting the repository.

1. Start a conversation from Reader's detail page with `/workflow Inventory Total red 3, blue 4`. Open the same task from Tasks and the Conductor card. Compare the thread, assigned Agent ID and version.
2. In Conductor select Reader with `@` and send `https://github.com/example/demo`. Check the selected ID. Repeat with a unique typed mention and then an unknown mention. Use **Ambiguous mention** to exercise a duplicate typed name.
3. Reply in the original thread using a leading workflow command. Use **Ask on next ordinary turn** and answer the resulting question with the same text. Inspect the task and question IDs.
4. Launch Inventory Total in Conductor. After success submit “Explain addition” without a selector.

**Expect** — Explicit Agent choices keep the intended ID. Unknown and ambiguous mentions request correction. Detail-page text, replies and answers stay on the original target. Only step 4 launches a workflow, once. The next unqualified task uses ordinary selection.

**Record** — Entry-point URLs, assignment ID and version, corrections, pending question, follow-up routing and number of named launches.

## CWR-12 Preserve automatic selection and retry

**Scenarios** — Automatic dispatch from the main conversation with access to the task thread · Retry failed automatic selection in the original thread

**Setup** — Member. Begin with `--profile inventory-only` and then repeat with the standard profile. Use the ordinary request “Summarize the inventory policy” with no selector.

1. Submit with one Agent. Inspect the card and thread, then send a follow-up. Check the selection ledger.
2. Submit with several Agents and an active workflow of a similar name. While selection is pending, send another independent task. Inspect the task filter, original entry, selection decision, usage and reply target.
3. Choose **Fail next Agent selection**. Submit the ordinary request, observe the failure and record the original candidates. Edit Reader's instructions as Admin, restore the model and retry from the failed thread.
4. Compare the selected version and candidate snapshot with the initial attempt. Check the task count and verify that neither the catalog nor the failure introduced a workflow launch.

**Expect** — One Agent dispatches directly. Multiple Agents use the existing asynchronous selector and charge the requesting task for actual calls. Conductor remains available. Failure and retry keep one thread and the original candidate versions. The similar topic never selects a workflow.

**Record** — Task and thread IDs, timeline and filter state, original and retried candidates, actual routing calls and usage.

## CWR-13 Provision the selected workspace once

**Scenario** — Provision one workspace with its chosen configuration

**Setup** — Standard profile, Admin, Member and Outsider. Use fixture Agents and the reference configuration only. Keep real instance files and credentials outside the test.

1. As Admin, save a separate definition named `code review` through `POST /api/workflows/definitions` following the administrator instructions in `README.md`. Use Reader and General Agent in that order for the two parallel assignments, the two reference instructions, an all-results join and Checker as verifier. Supply no request text.
2. Inspect the stored configuration, record the returned ID and the task count, then repeat the create attempt. Try a conflicting configuration under the same name. Open **Workflows → Saved workflows** and check that a single entry appears. Select **View and edit**. Compare the ordered assignments, instructions and verifier. Confirm that no criterion is stored. The task input must be empty. Enter an unsent request and load the same configuration again. Check that the draft survives. Confirm that Outsider sees no entry and that no extra definition, revision, task or model call appeared. Stop here for a provisioning-only check. The following checks require named routing and catalog management.
3. Restart the fixture API. As Member type `/workflow` and confirm that exactly one choice has the lowercase display name `code review`. Check that Outsider cannot see it. Send an ordinary request without selecting a workflow and check the routing method.
4. In a fresh draft paste `/workflow "code review"` followed by a newline and the reference input. Send once. Inspect the two assignments, their individual instructions, the shared criterion and the final stage. Check that the new request supplies all task content.
5. Rename the saved definition, restart and confirm the original name does not reappear. Disable the renamed entry and restart again. Verify the prior thread remains available and no active copy is created.

**Expect** — Provisioning affects only the designated workspace and does not schedule a task. The catalog preserves the supplied name and configuration. Ordinary messages remain independent. Only the deliberate launch uses this workflow. Edits and deactivation survive restarts.

**Record** — Definition count and ID, redacted configuration comparison, visibility, task counts before and after submission, role order and restart outcomes.
