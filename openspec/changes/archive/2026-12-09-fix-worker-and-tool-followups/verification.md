# Verification of fix-worker-and-tool-followups

## Final verification before archive (2026-12-09)

**Passed for archive.** All five tasks have case IDs in the [task list](tasks.md). The [English manual](testcases.md) covers all nine scenarios across the three requirements. The earlier casebook blocker is resolved.

| Cases | Fresh evidence |
| --- | --- |
| W1, W2, W3 | The same Worker completed the next task after an unexpected failure. A mismatched answer failed before model or tool dispatch. When a run was cancelled after persisting a fresh README, its replacement reused the receipt and produced one grounded completion. |
| T1, T2 | The English and Simplified Chinese refresh requests used the new source. A 503 response failed visibly. After a failed initial read, a later request could refresh the repository already identified in the thread. |
| T3, T4, T5 | Saved README plus weather used one new business receipt. Fresh README plus weather used two. Each direct mixed turn recorded four model requests and four receipts. A separate city clarification survived Worker replacement and delivered the previously verified passage with the weather result in the original thread. |
| T6 | Two spellings resolving to Shanghai shared one forecast; Singapore produced a separate forecast. A later explicit Shanghai update made a new forecast call. |

The Worker, graph and authorized adapters ran against disposable SQLite data through authenticated HTTP. The model and upstream tool responses were controlled for the W/T fault and source-selection cases. The new casebook's sample inputs, fixture code, commands, scenario titles and task mapping were checked. These nine fault and source cases were not individually clicked through in Chrome. Run isolation, document source selection and same-run weather reuse remain at the boundaries specified by the design.

In the shared re-verification, 89 targeted regressions passed. The full backend suite passed 222 tests with 92% coverage, and 25 Chrome regressions passed. Locked dependency sync, Ruff, strict mypy, wheel and source distribution builds, and strict OpenSpec validation passed.

The separate GLM-5.4 Chrome acceptance used GitHub and Open-Meteo. The replacement Worker completed the independent Flask README task while the weather task waited. Saved evidence was reused, and an explicit refresh made one new repository read. Answering the original question resumed weather thread `16e4db984bae4e41a7eaa2d48c17ff92` on its bound version. One accepted Shanghai weather receipt (sequence 3) and three model receipts were checked for that task.

## Scenario evidence

| Requirement | Evidence |
| --- | --- |
| Isolate a failed run on a shared Worker | In `tests/test_deep_worker.py`, an unexpected exception fails only the first run and the same Worker completes the next one. Missing or unrelated question IDs fail before provider dispatch. In `tests/test_readme_grounding.py`, cancellation leaves a run recoverable and its accepted refresh is reused. |
| Select README evidence for its part of a follow-up | `tests/test_readme_grounding.py` exercises English and Chinese source requests, a failed refresh, refreshing after a previous failed read, saved and fresh versions combined with weather, and a mixed request resumed by another Worker after a city clarification. It checks the source, quoted text, accepted tool results and recorded model requests. |
| Count a forecast once per resolved location in a run | `tests/test_deep_weather.py` exercises a wrapped tool dispatcher and wrapped weather lookup. Equivalent names share a forecast and receipt. A different city and a later refresh each produce a separate forecast. |

## Live GLM-5.4 results

On 2026-12-09 a temporary workspace ran the production Worker against GLM-5.4, the public `pallets/flask` README and Open-Meteo. The pre-fix Worker returned a completed mixed request with zero weather calls. The following runs checked the repaired behavior against the accepted receipts.

| User request on the same thread | Actual business calls in the follow-up | Observed reply and usage |
| --- | --- | --- |
| Use the saved README for an exact reference URL, and check Shanghai's current temperature | One weather call | The answer contained the expected reference URL, README source and the reported Shanghai temperature of 9.8 °C. Four model receipts. |
| First get a fresh copy from GitHub, answer the README question, and check Shanghai again | One GitHub README call and one weather call | The answer contained the requested reference, the README source and the reported temperature of 9.8 °C. Four model receipts. |

The independent browser acceptance used a fresh API database. The weather task waited for a city, its Worker was replaced, and the GitHub task finished while the weather task was waiting. Answering with the Simplified Chinese spelling of Shanghai resumed the original thread, with one weather receipt. The GitHub task also reused a saved source and performed one new read on explicit refresh.

## Project checks

| Check | Result |
| --- | --- |
| Locked environment, Ruff and strict mypy | Passed. Mypy checked 16 source files. |
| Full pytest suite | 165 passed. Overall coverage was 90%. |
| Standalone browser regressions | 22 passed in Chrome. |
| Package build | Both the source distribution and wheel built successfully. |
| OpenSpec strict validation | The change and five main specs passed. |
| Live browser acceptance | Passed on the repaired Worker, including recovery in another process, GitHub source reuse and refresh, reply options, and framework tool receipts. |

## Assessment before the third review

All five originally tracked tasks were complete. The checks above covered the three added requirements and nine scenarios in this change.

## Third-review disposition

The results above cover this change's original scope. The latest verification confirmed the Worker recovery change and found two outstanding issues in the README follow-up. The 18 review proposals whose implementation had not started were subsequently removed from the active queue. The original review retains these open findings. [Review results](../../../../REVIEW-2026-12-09.md)

| Review item | Disposition | Evidence or follow-up |
| --- | --- | --- |
| G1 | Previously verified | Checkpoint answers, framework tool receipts and grounded README follow-ups. [Deep Agents verification](../2026-12-09-integrate-deep-agents-worker/verification.md) |
| G3 | Previously closed | Both changes were archived and their main specs synchronized. [Worker archive](../2026-12-09-integrate-deep-agents-worker/proposal.md) · [Wheel distribution archive](../2026-12-09-distribute-tool-wheels/proposal.md) |
| N1–N4 | Previously verified | Missing checkpoint answers, README source selection and mixed requests, and weather reuse. The scenario evidence above records the original acceptance. |
| B1 remainder, N5 | Implemented and verified | [Recover Worker runs and mismatched interrupts](../2026-12-09-recover-worker-runs/proposal.md) · [Verification](../2026-12-09-recover-worker-runs/verification.md) |
| N6–N8 and the ordinary-source test gap | Return to apply | Ordinary-source handling and separation from provider transport passed. Custom answers to source questions can repeat the prompt, and partially resolved multi-city weather can be marked complete. [Proposal](../2026-12-09-complete-readme-followups/proposal.md) · [Verification and reproductions](../2026-12-09-complete-readme-followups/verification.md) |
| S1 | Proposal removed | Isolate plugin processes |
| S2 | Proposal removed | Verify plugin dependencies. Uploaded wheels already have a digest check. |
| S3 | Proposal removed | Bound plugin subprocess execution |
| S4 | Proposal removed | Enforce Agent edit permissions. Depends on the G5 policy. |
| S5 | Proposal removed | Harden login and session handling |
| S6 | Proposal removed | Protect deployment credentials |
| S7 | Proposal removed | Govern workspace model selection |
| S8 | Proposal removed | Harden browser, demo and wheel upload boundaries |
| S9, audit improvement | Proposal removed | Audit administrative changes |
| B2 | Proposal removed | Reclaim obsolete checkpoint branches |
| B3 | Proposal removed | Distinguish clarifications from completed replies |
| B4 | Proposal removed | Recover rejected installation reports. Registered stale instances already retire on HTTP 409. |
| G2 | Proposal removed | Exercise the production Worker runtime. Some repository and lease paths already have graph coverage. |
| G4 | Proposal removed | Scope Routers and tool catalogs to their owners. The pilot currently provisions one workspace. |
| G5 | Proposal removed | Define who can edit an Agent. S4 covers enforcement of the edit matrix. |
| Worker database isolation improvement | Proposal removed | Access Worker state through a service API |
| Task query efficiency improvement | Proposal removed | Reduce task-list and live update query cost |
| Git and CI improvement | Proposal removed | Establish source control and repeatable CI |

## Active change verification, 2026-12-09

| Change | Checked tasks | Verified scenarios | Decision |
| --- | --- | --- | --- |
| fix-worker-and-tool-followups | 5/5 | 9/9 across three requirements | Ready to archive. Failure isolation, README selection and weather reuse match the design. |
| [recover-worker-runs](../2026-12-09-recover-worker-runs/verification.md) | 3/3 | 3/3 | Ready to archive. Lease recovery, contention and conversation continuity match the design. |
| [complete-readme-followups](../2026-12-09-complete-readme-followups/verification.md) | 3/3 | 2/4 fully verified, 2 partially met | Return to apply for one blocker and one warning. |

At verification time, 18 additional proposals had no task lists. Source and test inspection found partial implementations for wheel integrity checks, Worker report recovery and production graph coverage. These proposals were later removed before implementation. The queue at that point contained the three changes above and the [workspace Agent delegation proposal](../2026-12-09-delegate-to-workspace-agents/proposal.md).

The fresh run passed all 188 pytest tests (91% coverage), 23 Chrome scenarios, lint, strict types, the locked dependency check and package build. Strict OpenSpec validation passed for all 21 changes and five main specs. In the live GLM-5.4 check the weather task waited for input across a Worker replacement, the GitHub assistant finished its README task, and replying with the Simplified Chinese spelling of Shanghai resumed the original thread with one accepted weather receipt. An unrelated greeting on the GitHub thread used one model request and made no new GitHub read.

## Active queue re-verification under the current project rules (2026-12-09)

**Disposition.** All nine runtime scenarios passed with controlled transports. Return to apply for the English casebook before archive.

| Dimension | Current result |
| --- | --- |
| Completeness | OpenSpec tracks five completed tasks. Both delta specs were read and all three requirements were mapped. The change-local manual casebook and task-to-case references are missing. |
| Correctness | Nine of nine specified scenarios have passing Worker regressions. A separate authenticated API replay confirmed the difference between a saved read, a successful refresh, and a failed refresh in the same thread. |
| Coherence | Failure isolation uses lease-checked Worker writes. The README source decision and quotation checks run in the Worker, and weather reuse uses the explicit location capability. These boundaries match the design. |

| Manual case IDs | Runtime evidence repeated during this review |
| --- | --- |
| W1, W2 | The same Worker completed the task after an unexpected failure. The failed thread retained a safe public reason. A missing or unrelated checkpoint question ID failed before model or business-tool dispatch. See `tests/test_deep_worker.py`. |
| W3, T1, T2 | The replacement Worker reused an accepted refresh on the reclaimed run. English and Simplified Chinese source requests selected the expected snapshot, a failed refresh did not deliver old text as fresh, and a known repository remained refreshable after an earlier failed read. See `tests/test_readme_grounding.py`. |
| T3, T4, T5 | A saved or freshly read document and a weather observation appeared together with their source. A city clarification resumed on the original thread and preserved the verified document without another read. See `tests/test_readme_grounding.py`. |
| T6 | A wrapped dispatcher resolved the localized and English Shanghai names to the same place and reused the accepted observation. The distinct city and a subsequent run each received a separate forecast and receipt. See `tests/test_deep_weather.py`. |

The targeted command `.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_deep_worker.py tests/test_engine_checkpoint.py tests/test_readme_grounding.py tests/test_deep_weather.py tests/test_route_recovery.py` passed all 78 cases. `openspec validate fix-worker-and-tool-followups --strict --no-interactive` passed.

The independent probe seeded an old README in disposable SQLite, logged in through FastAPI, posted three follow-ups to the same thread, ran the production Worker graph with controlled model and tool responses, and inspected each result through the thread API. The saved follow-up had one weather receipt. The fresh follow-up had one GitHub receipt and one weather receipt. Both returned the correct document text and source plus the controlled 18.7-degree observation, with four model requests each. A simulated 503 on the next refresh produced one failed GitHub receipt, one model request and the public terminal reason `tool_http_503`.

**Archive blocker — manual casebook.** Use the [indexed legacy guide](../../../../testcases/fix-worker-and-tool-followups.md) as the starting point for an English `testcases.md` beside [tasks.md](tasks.md). Preserve W1–W3 and T1–T6, link the relevant IDs from all five tasks, then verify and publish the byte-identical copy. This review exercised the case equivalents in isolated automated checks. The nine manual browser walkthroughs were not performed in this pass. The live mixed-request measurements above belong to their original verification.

## Shared verification run on 2026-12-09

Locked dependency sync, Ruff, strict mypy (18 source files), the wheel and source distribution build, and strict OpenSpec validation all passed. The full backend suite passed 222 tests with 92% coverage. The existing Chrome regression suite passed 25 tests. The shared live GLM-5.4 run passed Worker replacement, an independent Flask README task, evidence reuse, explicit refresh and resumption of the original Shanghai weather thread. [Run and receipt details](../2026-12-09-recover-worker-runs/verification.md#shared-verification-run-on-2026-12-09). The mixed README and weather probes specific to this change are recorded separately above.
