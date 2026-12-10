# Tasks · First working workspace

## 1. Sign-in, workspace, and language

- [x] 1.1 Set up the Python API, database migrations, and idempotent initial account and workspace configuration. Document local startup. Start twice against an initially empty database and confirm one account and one workspace.
- [x] 1.2 Implement sign-in, sign-out, session lookup, and workspace access checks. Use API tests for valid and invalid passwords, expired or revoked sessions, and access outside the workspace.
- [x] 1.3 Add English and Simplified Chinese text catalogs, language controls on the sign-in page and user menu, and storage and retrieval of the account preference. Verify the English default, precedence of an explicit sign-in page choice, and restoration of the user's preference in another browser.

## 2. Shared runtime and tools

- [x] 2.1 Implement the tool catalog, versioned Agent definitions, and default model resolution. Idempotently provision a General Agent with weather enabled. Use two versions to verify configuration retrieval and execution of the older version.
- [x] 2.2 Implement weather lookup and read-only public GitHub README adapters. Record source, applicable time or link, and call status. Use controlled responses to cover ambiguous places, missing READMEs, external service failures, and successful reads.
- [x] 2.3 Connect the shared Python loop to a real model. Load instructions, model, and tools from the bound version and handle clarification, completion, and failure. Exercise both configurations through the same entry point and verify that disabled tools and write actions cannot execute.
- [x] 2.4 Record actual model IDs and input/output tokens per run. Verify task aggregates for duplicate reports, real retries, absent reports, and partial usage.

## 3. Dispatch and resumption

- [x] 3.1 Implement explicit routing, persistent conversations and tasks, first-submission deduplication, and status lookup. Replay the same request and query the parent session. Confirm one task, one thread, and one initial run.
- [x] 3.2 Implement Worker claims and result writes, per-thread queuing, waiting questions, and resumption on reply. With one execution slot, verify B can finish while A waits, A resumes on its original version, and duplicate answers or stale claimants cannot deliver the result twice.
- [x] 3.3 Provide workspace-scoped APIs for Agents, the task list, thread history, and call records. Close the browser and request the data again. Verify that the server returns its results and the original question.

## 4. Web configuration and conversations

- [x] 4.1 Connect the Agent list, creation form, and details to the API, with tool selection from the catalog. Start in an empty workspace, create a named GitHub assistant in the UI, refresh, and start a conversation from its details.
- [x] 4.2 Connect Router mentions and selection, child conversations, pending replies, the task list, and usage views. Verify that both entry points open the same history and that interleaved tasks show their own results.
- [x] 4.3 Localize the above views, including status, error, loading, and empty states. Switch languages in a thread with an unsent draft. Verify retention of the route, draft, Agent name, instructions, and history.

## 5. Initial end-to-end acceptance

- [x] 5.1 Sign in, switch to Simplified Chinese, and create a GitHub assistant in the UI. Use one Worker slot. Leave the weather task waiting for a city while the GitHub task answers from a real public README with its source, then reply with the Chinese name for Shanghai on the weather task. Check both independent threads, observed weather, and the tool and model call records.
- [x] 5.2 Enter a draft in one thread and switch back to English. Sign out and sign in from another browser. Check the account preference, same Agent version, both histories, and total usage. Verify that the workspace still contains two tasks.

## 6. Workspace interface and call metering

- [x] 6.1 Add typed model and tool call statistics, cache usage, estimated cost, and workspace totals. Test deduplication, historical receipts, and unknown pricing.
- [x] 6.2 Align the navigation, conversations, Agent views, and task layout with the prototype. Verify bilingual statistics, task details, and the live workspace entry point in a browser.

## 7. Main Router conversation and routing

- [x] 7.1 Implement @ suggestions, explicit mentions, and asynchronous model routing against candidate versions. Include the routing receipt in task usage and verify resumption on the original thread.
- [x] 7.2 Restore the prototype's three-column layout, main message stream, child conversation cards, and bottom composer. Verify real weather and README tasks, status updates, and navigation into child conversations in a browser.

## 8. Execution log for each task

- [x] 8.1 Record routing, model actions, tool requests, receipts, and terminal states by run. Submit an invalid batch to verify that the offending call can be located even before tool execution. Show existing evidence for older runs.
- [x] 8.2 Verify that the task title opens a bilingual log, multiple runs appear on the original thread, and log entries link to the tool receipts.

## 9. Submission retries, call accounting, and evidence across turns

- [x] 9.1 Reuse the request ID in the UI when retrying an unacknowledged submission. Drop the response after the server commits and verify that neither creating a task nor replying produces a duplicate.
- [x] 9.2 Distinguish model requests, deduplicated receipts, and priceable receipts by workspace, task, and model. Cover failed requests and incomplete historical counts.
- [x] 9.3 Restore earlier tool evidence in the original thread and verify data isolation in the Worker. Check with a live README follow-up that no second read is required.

## 10. Resolve seven verification warnings

- [x] 10.1 Show routing failure after an automatic selection fails. Retry routing on the original thread and prevent the placeholder Agent from executing before a successful binding.
- [x] 10.2 Validate the Worker lease on result write. Retain actual call accounting and exclude evidence from stale executions from later context.
- [x] 10.3 Check actual tool arguments against the GitHub repository the user explicitly specified and handle a mismatch before external access.
- [x] 10.4 Mark partially reported tokens consistently in the task list and child conversation and add UI assertions.
- [x] 10.5 Update right-hand task status while the child conversation polls. Cover transition to completion.
- [x] 10.6 Retranslate visible errors after switching languages. Verify a language switch following failure.
- [x] 10.7 Add acceptance coverage for the user reply and successful read receipt when the README lacks the requested steps.

## 11. Resolve collaboration guideline review findings

- [x] 11.1 Route from Agent details exclusively by ID. Verify dispatch, replay, and text mentions when an ID collides with a display name.
- [x] 11.2 Give an explicitly specified repository short name the same authority as a URL. Retain target checks and support follow-up questions about file paths in the original thread.
- [x] 11.3 Pass the complete README returned by GitHub to the model. Check startup instructions in the latter half of the document and the evidence scope of earlier truncated receipts.
- [x] 11.4 Load and refresh workspace usage only in the task list. Verify that Router task status and child conversation usage still update.

## 12. Four regressions before archive

- [x] 12.1 Keep the same thread marked running when it receives supplements mid-execution. Persist the ID of a subsequent question and the earlier supplements so the user can answer that specific question.
- [x] 12.2 Retain the repository binding when a follow-up asks about a file in the original repository and continue to support an explicit repository switch.
- [x] 12.3 When a model request has no receipt and a retry returns verifiable partial usage, mark the known token totals for both task and workspace as partially reported.
- [x] 12.4 Translate historical system errors by the run that produced the message. Verify failure, retry, completion, and switching between English and Chinese.

## Manual acceptance coverage

See the [English manual end-to-end cases](testcases.md). Task numbers refer to the completed checklist above.

| Task | Case IDs |
| --- | --- |
| 1.1 | MVP-01 |
| 1.2 | MVP-01, MVP-03, MVP-05 |
| 1.3 | MVP-01, MVP-03 |
| 2.1 | MVP-01, MVP-03 |
| 2.2 | MVP-02, MVP-04, MVP-06, MVP-09 |
| 2.3 | MVP-02, MVP-03, MVP-09 |
| 2.4 | MVP-04, MVP-07, MVP-10 |
| 3.1 | MVP-02, MVP-08 |
| 3.2 | MVP-02, MVP-06, MVP-08, MVP-10 |
| 3.3 | MVP-03, MVP-05, MVP-06 |
| 4.1 | MVP-01, MVP-02 |
| 4.2 | MVP-02, MVP-06, MVP-07 |
| 4.3 | MVP-01, MVP-03, MVP-04, MVP-05 |
| 5.1 | MVP-01, MVP-02 |
| 5.2 | MVP-02, MVP-03 |
| 6.1 | MVP-04, MVP-07, MVP-10 |
| 6.2 | MVP-02, MVP-04, MVP-07 |
| 7.1 | MVP-02, MVP-05 |
| 7.2 | MVP-02, MVP-07 |
| 8.1 | MVP-04, MVP-06, MVP-10 |
| 8.2 | MVP-04, MVP-07 |
| 9.1 | MVP-08 |
| 9.2 | MVP-04, MVP-07, MVP-10 |
| 9.3 | MVP-02, MVP-09 |
| 10.1 | MVP-05 |
| 10.2 | MVP-10 |
| 10.3 | MVP-09 |
| 10.4 | MVP-04, MVP-07, MVP-10 |
| 10.5 | MVP-07 |
| 10.6 | MVP-01, MVP-04, MVP-05 |
| 10.7 | MVP-02, MVP-09 |
| 11.1 | MVP-05, MVP-08 |
| 11.2 | MVP-09 |
| 11.3 | MVP-02, MVP-09, MVP-10 |
| 11.4 | MVP-07 |
| 12.1 | MVP-06 |
| 12.2 | MVP-09 |
| 12.3 | MVP-07, MVP-10 |
| 12.4 | MVP-05 |
