# Verification of HTTP MCP connections

## Result

Keep this change active. Thirteen of fourteen tasks are complete. Hosted GitHub OAuth execution and scheduled Sync passed on the public test PR. Task 6.1 still needs the private-repository OAuth and separately configured bearer Execution checks specified by MCP-08.

| Dimension | Result |
| --- | --- |
| Completeness | Eight connection and tracking requirements and two Agent configuration requirements mapped to the API, version store, Worker and bilingual UI. The two delta specs cover eleven requirements and 26 scenarios. MCP-08 has outstanding hosted steps. The MCP-10 live ordinary-comment timing check passed. |
| Correctness | Controlled provider, model, browser, permission, concurrency and Worker replacement checks passed. A hosted OAuth read and a scheduled Sync read succeeded. A fresh member consent and return on the hosted private-repository journey and the independent bearer Execution read remain unverified. |
| Coherence | Both processes share the persisted version, encrypted connections, task queue and checkpoint. The background poller and approved Agent invocation use independent member credentials. One design discrepancy remains in cursor persistence, described below. Existing workspace and README regressions passed. |

## Case evidence

| Manual cases | Verification performed |
| --- | --- |
| MCP-01–02 | Discovered paginated tools on loopback while a Worker was running. Verified independent tool IDs on two servers, ordinary-member denial, unsupported ID rejection, create/edit grants, old-thread binding and focus retention in an open editor. |
| MCP-03–04 | Two identities received different repository results. An invited browser viewed history, saw a live external entry, chose viewing mode, switched languages and retained posting access. Outsider access was denied. |
| MCP-05–06 | Session-bound OAuth with S256, provider identity, original thread return, silent renewal, concurrent disconnect and callback replay checked. A real Worker process exited during consent and another process completed one protected read. A declined request stayed declined after reconnection. |
| MCP-07 | A member submitted a request in another member's parent thread. Its configured child used the requester's identity for the controlled provider read. The parent could not invoke that tool directly. |
| MCP-08 | The registered GitHub OAuth server exposed 46 tools. An Agent bound to its pull_request_read tool obtained the public PR title and state using the existing Execution connection. Private-repository OAuth consent and a separate bearer Execution read remain to be exercised. |
| MCP-09–10 | Separate Sync and Execution tokens, private read denial, one-minute default, explicit interval change, retained interval on omission, incremental commits and comments, idle deduplication and recovery under another Worker were exercised locally. A separate GLM-5.4 run created and changed the schedule without contacting a private repository. The live timing and duplicate check on PR 2 passed as recorded below. |
| MCP-11–12 | Two tasks, denied and competing takeover candidates, silent Sync renewal, paused catch-up, explicit referral and ignore, single winning approval, denied external write and single permitted publication were exercised with the disposable provider. The browser showed the source, PR and destination in English and Simplified Chinese. |
| MCP-13 | Chrome regression checks at 390px and 1280px verify the latest long reply opens automatically, an earlier untouched reply collapses, explicit toggles survive live and locale updates, and a short reply needs no disclosure. The two-window delegated scenario checks the latest question and result, member attribution, and child navigation. PR checks distinguish compact sync events from attributed GitHub comments, verify source links and abbreviated revisions, and exercise the labeled review request, approve-in-thread, and ignore actions. |

## Hosted preflight on December 10, 2026 (Shanghai)

The supplied target is [daily-tools PR 2](https://github.com/tinywysnight-collab/daily-tools/pull/2). GitHub REST returned HTTP 200 without credentials for the open PR, its commits and both comment feeds. The observed head was `6b530b9c1307`. The first pages contained one commit, zero issue comments and zero inline review comments. An anonymous initialize request to GitHub’s hosted MCP endpoint returned HTTP 401. This was the earlier anonymous baseline.

## Hosted verification on December 10, 2026 (Shanghai)

- A task in the running workspace started tracking `tinywysnight-collab/daily-tools#2` at one-minute intervals and requested a fresh read using Code Assistant v3. The OAuth tool completed in run `5a252a24683f4011a6aa820a2e01df68`, receipt 7. Its title (“Merge pull request #1 from tinywysnight-collab/codex/s3-migration-v2”) and open state matched GitHub REST.
- After the initial Sync succeeded, one authorized [ordinary acceptance comment](https://github.com/tinywysnight-collab/daily-tools/pull/2#issuecomment-7570528569) was posted at 08:28:06. The Worker stored it at 08:28:39, about 33.5 seconds later. Chrome displayed it in the [original local thread](http://127.0.0.1:5184/#thread/bb90391e3a694a829aa803069c23f7ff). The next successful poll started at 08:29:39. The thread still contained one copy of the comment, one original run and an available referral action. Tracking remains active.
- **Critical — task 6.1 / MCP-08.** The authorized target is public. Finish the manual private-PR case with a fresh member's OAuth consent and return to the original thread, and repeat the read under a separately configured bearer Execution connection. The Sync token was used for polling only.
- **Warning — design decision 8.** The design specifies per-feed cursors. In `src/agentos/pr_tracking.py`, both comment feeds instead use the same last successful poll start with a one-second overlap; event IDs deduplicate the results, and the cursor advances only after a successful batch. Reconcile the documented design with this implementation or implement and test independent feed cursors.

## Checks

- Locked dependency sync, Ruff, strict mypy and package build passed.
- The backend suite passed 260 tests with 90% aggregate coverage. The browser suite passed 55 tests.
- The standalone local browser journey in `tests/acceptance_mcp_skills.py` started an API and successive Worker processes, returned to the same thread after OAuth and recorded two skill reads and one authenticated MCP read. Its model and GitHub service were local fixtures.
- OpenSpec strict validation passed. The manual casebook remains in the change until the hosted acceptance is complete.
