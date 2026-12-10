# Verification of HTTP MCP connections

## Result

The approval identity discrepancy in task 5.4 is resolved. The earlier hosted OAuth and separate bearer Execution reads of the private PR remain verified.

## Approval identity after a clarification

Before the fix, the two-member Worker regression recorded a diff read as Alice after she answered Bob's review question. Disconnecting Bob also allowed the task to complete. Both assertions failed before implementation.

The Worker now resolves credentials and pending consent from the stored approval. Alice's message remains attributed to Alice. With Bob connected, the local provider records exactly one diff read as Bob. With Bob disconnected and Alice still connected, the review waits for Bob with zero diff reads. Bob reconnects, a replacement Worker completes the read as Bob, and the review retains its thread-only destination. Initialization also repairs the owner of an outstanding approval-related consent wait created by an earlier release. Both regression variants pass. This two-member case used the controlled provider and was not repeated on hosted GitHub.

| Dimension | Result |
| --- | --- |
| Completeness | Nine HTTP MCP and conversation requirements and two Agent configuration requirements mapped to the API, version store, Worker and bilingual UI. The two delta specs cover eleven requirements and 28 scenarios. Both hosted MCP-08 reads passed. The MCP-10 live ordinary-comment timing check passed. |
| Correctness | Controlled provider, model, browser, permission, concurrency and Worker replacement checks passed. A hosted OAuth read and a scheduled Sync read succeeded. Fresh-member OAuth consent, return and a private read subsequently passed. The independent bearer Execution read also returned the expected private PR title and head. |
| Coherence | Both processes share the persisted version, encrypted connections, task queue and checkpoint. The background poller and approved Agent invocation use independent member credentials. The two comment feeds now persist independent update timestamps. Existing workspace and README regressions passed. |

## Case evidence

| Manual cases | Verification performed |
| --- | --- |
| MCP-01–02 | Discovered paginated tools on loopback while a Worker was running. Verified independent tool IDs on two servers, ordinary-member denial, unsupported ID rejection, create/edit grants, old-thread binding and focus retention in an open editor. |
| MCP-03–04 | Two identities received different repository results. An invited browser viewed history, saw a live external entry, chose viewing mode, switched languages and retained posting access. Outsider access was denied. |
| MCP-05–06 | Session-bound OAuth with S256, provider identity, original thread return, silent renewal, concurrent disconnect and callback replay checked. A real Worker process exited during consent and another process completed one protected read. A declined request stayed declined after reconnection. |
| MCP-07 | A member submitted a request in another member's parent thread. Its configured child used the requester's identity for the controlled provider read. The parent could not invoke that tool directly. |
| MCP-08 | The registered GitHub OAuth server exposed 46 tools. An Agent bound to its pull_request_read tool obtained the public PR title and state using the existing Execution connection. Fresh-member OAuth (receipts 54 and 55) and a separate bearer Execution connection (receipt 56) returned the private PR title and head. |
| MCP-09–10 | Separate Sync and Execution tokens, private read denial, one-minute default, explicit interval change, retained interval on omission, incremental commits and comments, idle deduplication and recovery under another Worker were exercised locally. A separate GLM-5.4 run created and changed the schedule without contacting a private repository. The live timing and duplicate check on PR 2 passed as recorded below. |
| MCP-11–12 | Two tasks, denied and competing takeover candidates, silent Sync renewal, paused catch-up, explicit referral and ignore, single winning approval, denied external write and single permitted publication were exercised with the disposable provider. The browser showed the source, PR and destination in English and Simplified Chinese. |
| MCP-13 | Chrome regression checks at 390px and 1280px verify the latest long reply opens automatically, an earlier untouched reply collapses, explicit toggles survive live and locale updates, and a short reply needs no disclosure. The two-window delegated scenario checks the latest question and result, member attribution, and child navigation. PR checks distinguish compact sync events from attributed GitHub comments, verify source links and abbreviated revisions, and exercise the labeled review request, approve-in-thread, and ignore actions. A Chrome regression follows a run through queuing, model wait, tool use, reload, locale switch and user input. A 390px live browser displayed the model wait and elapsed time on the active review. |

## Hosted preflight on December 10, 2026 (Shanghai)

The supplied target is [daily-tools PR 2](https://github.com/tinywysnight-collab/daily-tools/pull/2). GitHub REST returned HTTP 200 without credentials for the open PR, its commits and both comment feeds. The observed head was `6b530b9c1307`. The first pages contained one commit, zero issue comments and zero inline review comments. An anonymous initialize request to GitHub’s hosted MCP endpoint returned HTTP 401. This was the earlier anonymous baseline.

## Hosted verification on December 10, 2026 (Shanghai)

- A task in the running workspace started tracking `tinywysnight-collab/daily-tools#2` at one-minute intervals and requested a fresh read using Code Assistant v3. The OAuth tool completed in run `5a252a24683f4011a6aa820a2e01df68`, receipt 7. Its title (“Merge pull request #1 from tinywysnight-collab/codex/s3-migration-v2”) and open state matched GitHub REST.
- After the initial Sync succeeded, one authorized [ordinary acceptance comment](https://github.com/tinywysnight-collab/daily-tools/pull/2#issuecomment-7570528569) was posted at 08:28:06. The Worker stored it at 08:28:39, about 33.5 seconds later. Chrome displayed it in the [original local thread](http://127.0.0.1:5184/#thread/bb90391e3a694a829aa803069c23f7ff). The next successful poll started at 08:29:39. The thread still contained one copy of the comment, one original run and an available referral action. Tracking remains active.
- **Earlier blocker — task 6.1 / MCP-08 (subsequently resolved).** The authorized target is public. Finish the manual private-PR case with a fresh member's OAuth consent and return to the original thread, and repeat the read under a separately configured bearer Execution connection. The Sync token was used for polling only.
- **Historical warning — design decision 8 (resolved below).** The design specifies per-feed cursors. In `src/agentos/pr_tracking.py`, both comment feeds instead use the same last successful poll start with a one-second overlap; event IDs deduplicate the results, and the cursor advances only after a successful batch. Reconcile the documented design with this implementation or implement and test independent feed cursors.

## Checks

- Locked dependency sync, Ruff, strict mypy and package build passed.
- The backend suite passed 261 tests with 90% aggregate coverage. The browser suite passed 57 tests, including stale-module reload and live run progress.
- The standalone local browser journey in `tests/acceptance_mcp_skills.py` started an API and successive Worker processes, returned to the same thread after OAuth and recorded two skill reads and one authenticated MCP read. Its model and GitHub service were local fixtures.
- OpenSpec strict validation passed. The verified manual casebook is published in the repository’s testcases directory.

## Re-verification after the local model switch

The current working tree passed locked dependency synchronization, Ruff, strict mypy, all 260 backend tests (90% coverage), all 57 Chrome tests, the package build and strict validation of all eight OpenSpec items. The separate OAuth journey completed on a replacement Worker in the original thread with two skill reads and one authenticated MCP read against the local fixture.

The main workspace's original PR thread contains three local Qwen model receipts on its completed follow-up and two successful skill reads. The supplied patch was reviewed in-thread. This establishes that the model switch worked for that thread. It does not cover a fresh hosted GitHub private read. The GLM rollback preflight succeeded without changing the active Qwen profile.

**Earlier archive assessment.** One critical item was open (task 6.1, hosted private-PR OAuth and independent bearer Execution verification in MCP-08). At the time of that verification, design decision 8 still had a cursor discrepancy; the subsequent fix is recorded below. No new hosted consent, credential change or PR publication was performed in this verification.


## Follow-up: independent comment-feed cursors and private target

The new regression reproduced identical cursors before the fix and passed with durable per-feed timestamps. It covers a legacy track, different provider timestamps, a failure after the first feed was read, recovery in a replacement poller and duplicate suppression. Ordinary comments, inline review comments and both cursor updates commit in the same lease-checked transaction. The design decision 8 warning is resolved.

After the repository owner changed its visibility, GitHub returned 404 for anonymous repository and PR reads. The existing workspace owner's OAuth credential also received 404 from the GitHub REST repository endpoint and the hosted MCP PR reader. This is evidence of denied access, not a successful private read. A separate workspace member has started the hosted consent journey on the current repository. MCP-08 remains open until private OAuth and separately configured bearer Execution reads succeed.

Post-fix checks passed: 261 backend tests (90% coverage), 57 Chrome tests, the local OAuth Worker-handoff journey, Ruff, strict mypy, locked dependency synchronization, package build and strict OpenSpec validation. The first fresh-member browser reached GitHub but Google sign-in stopped before consent. The acceptance thread was reopened in native Chrome for the member to continue.

The fresh member completed OAuth and the original waiting task resumed. GitHub identified the repository owner (HTTP 200 on the user endpoint), but both repository and PR reads returned 404. The user installations endpoint returned 200 with no installation for the repository owner in this grant. The hosted private read needs repository access for the GitHub App, followed by a fresh PR receipt.

After the owner installed the GitHub App, the same freshly authorized member retried in the original test thread. The Worker completed two hosted pull_request_read GET calls (receipts 54 and 55). They both returned the title “Record live GitHub PR sync verification” and head `0ed35805c928962782f1ee66c13c8d4cc6265694`, matching an independent read of the remote PR ref. The final reply was published in the workspace thread. The private OAuth leg of MCP-08 passed. At that point, only the separate bearer Execution read was outstanding.

## Private bearer Execution verification

The standalone PAT received HTTP 200 for the private PR through GitHub REST. A separately registered bearer server used the official GitHub MCP endpoint. The bound Agent had only that server's pull_request_read tool. In the [bearer acceptance thread](http://127.0.0.1:5184/#thread/73fb8af7dad945e98308e81a7cd6466d), Worker receipt 56 recorded a successful GET. Its title and full head SHA matched GitHub REST and the final workspace reply: “Record live GitHub PR sync verification”, `0ed35805c928962782f1ee66c13c8d4cc6265694`. The run completed without a GitHub write. The OAuth and Sync connections were left in place during this independent read.

## Final verification after syncing the main specifications

All 14 tasks are complete. Both main specifications contain the 11 delta requirements and all 28 scenarios, including the cross-member clarification. The 14 targeted MCP and PR regressions, all 262 backend tests (90% coverage), and all 57 Chrome tests passed. Locked dependency sync, Ruff, strict mypy, package build and strict validation of all nine OpenSpec items passed.

The fresh local OAuth browser journey completed on a replacement Worker with two skill reads and one authenticated MCP call. The independent live GLM browser acceptance passed the public README read, explicit refresh, original-thread Shanghai weather response after Worker replacement, model receipts, selectable answer and file-tool receipts. The private GitHub OAuth and PAT results above are retained from the earlier live runs. The new multi-member approval check used a controlled provider.
