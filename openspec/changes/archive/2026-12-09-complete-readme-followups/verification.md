# Verification of complete-readme-followups

## Final verification on 2026-12-09

**Decision.** PASS, ready to archive. The prior mixed-city blocker and typed-source warning are resolved. All six tasks map to the four manual cases. The dated findings below this section describe earlier checkouts.

| Scenario and case | Final evidence |
| --- | --- |
| An unrelated task in a repository thread (DOC-01) | In the authenticated browser, a standalone turn consumed one ordinary model request and did not reread GitHub. A document-related request routed back to ordinary tools produced the requested Shanghai observation, with all three model requests accounted for. |
| Malformed source decision (DOC-02) | Saved and fresh buttons retained the original document request and allowed tools. After reload, sending `Please use the saved README.` resolved the pending question once on thread `46243bcde95a42db971856f6d17ae340`. Resumed run `9011034fb111470faf9ae369f6e3e171` returned the original v1 citation and the Shanghai reading with one weather receipt, zero new GitHub reads and three continuation model requests. The malformed planning turn accounts for the fourth request. Other Worker regressions cover natural English and Simplified Chinese continuations, duplicate submissions and conflicting answers. |
| Ordinary model chat is available but JSON response mode is rejected (DOC-03) | Controlled 400 and 422 branches completed with a fresh v2 read, three model requests and two successful receipts per run. A malformed plain response left an actionable question. Controlled 401 and 503 responses failed after one request, with zero successful model receipts and no fresh read. |
| The independent part cannot be verified (DOC-04) | With a missing tool or an HTTP 503, the browser retained the checked document and displayed the terminal diagnostic. With two city receipts, run `20411b905d9b425a9b3dddb528c590f4` displayed Shanghai's measured 19 °C and the unresolved name Springfield. No delivered message included the model's proposed 28 °C. The cited v1 document, run ID, receipts and localized diagnostic survived reload and a language switch. |

**Test method.** The original free-text continuation and incomplete mixed-city examples failed against the earlier implementation and passed after the fixes. Controlled runs used the production API, graph, Worker, SQLite, browser and the documented fixture responses. The real-provider checks below used fresh QA databases.

**Location confirmation.** Omitting a requested city, supplying a region before the first lookup, and choosing Illinois after receiving candidates all left Springfield unresolved. A mismatched Illinois lookup after the member chose Missouri withheld the physical Illinois forecast (run `fe2308c7d621485ab54776ee737b5b9c`). Choosing Illinois after reloading the waiting question allowed the verified 14 °C Springfield result alongside Shanghai's 19 °C (run `2f96196b99b64377844f04f5172f1cf6`). A README-source answer cannot approve a region. A Worker regression also checks a country-qualified request against a matching forecast receipt and preserves a separate translation in the same final reply.

**Manual coverage.** Eighteen controlled browser checks replayed every documented behavioral branch. The fixture served repeatable model replies, document versions, temperatures and errors. To isolate the behavior, the replay pre-created the manual's Agent definition. The shared live browser acceptance separately exercised the web Agent editor. The casebook's command snippets, fixture payloads and referenced paths were checked against the running product.

**Real-provider acceptance.** In fresh isolated workspaces, a live browser session exercised Worker replacement while the weather thread was waiting, an independent Flask README task, explicit refresh and resumption of the original Shanghai question. The unrelated repository-thread greeting made one model request and zero GitHub reads. The browser also confirmed a suggested answer and correlated virtual-file receipts.

A separate authenticated API and production Worker run used GLM-5.4, the public Flask README and Open-Meteo. On thread `f7635dc7034447789910e927eec85b1c`, the baseline read supplied the document. Each of the following replies included the verbatim `[contrib]` reference, the stored README source and the 8.0 °C Shanghai observation from that run's weather receipt.

| Source path | Run | New business receipts | GLM-5.4 receipts for the final run |
| --- | --- | --- | --- |
| User typed the saved choice | `356eebf202074a508bc79f45c6dd7694` | One weather lookup | 3 |
| Planner selected the saved copy | `65801701420b4e5c9518b02153140d25` | One weather lookup | 4 |
| Explicit fresh read | `3c7472b2177c448983121ad082e3aa78` | One GitHub read and one weather lookup | 4 |

The typed branch injected only the malformed initial planning response to reliably open the source question. Its resumed extraction, model responses and tool calls used the live services. In an earlier fresh-read trial, both tools succeeded but extraction produced no verifiable reference. The Worker surfaced that limitation with the document source. That individual trial failed its content assertion. The subsequent run above requested the literal reference line and passed independent checks against both receipts.

**Checks.** Locked dependency sync, Ruff, strict mypy on 18 source files, the wheel and source distribution build, and strict validation of this change all passed. The final backend suite passed 241 tests at 92% coverage. The project Chrome regression suite passed 25 tests, in addition to the 18 casebook checks.

**Coherence.** The question ID links source choice to the original task, repository and permitted tools. The README middleware uses accepted, location-specific tool receipts to assemble the final reply. The Worker retains a verified partial result and its diagnostic when another city is unresolved. Model and tool usage remain attributable to the runs that performed the calls. [Source selection and result assembly](../../../../src/agentos/readme.py) · [Receipt lookup](../../../../src/agentos/store.py) · [Worker regressions](../../../../tests/test_readme_grounding.py) · [Manual casebook](testcases.md)

## Scenario evidence

| Scenario | Observed behavior |
| --- | --- |
| Ordinary conversation | English and Chinese standalone requests use the normal graph directly. A document-related request classified as ordinary retains its authorized tools and full input. Its planner decision and both requests remain attributable to the run. |
| Invalid source plan | Partial. Invalid JSON, unsupported values and unavailable tools produce a question on the same thread. Both option buttons work across a language switch and repeated submissions. An unambiguous free-text answer to that question can leave the task waiting. |
| The provider rejects JSON response mode | In controlled tests, a format rejection (400 or 422) triggers an ordinary chat request with the same JSON instructions. A successful fresh-source turn records three requests and two provider receipts. A malformed ordinary reply records two requests and one receipt and asks for a source. A 401 or 503 propagates after one request with no provider receipt. |
| Incomplete second task | Partial. When a single weather result is missing, the verified document passage and safe failure survive refresh in both locales. A second city with only disambiguation choices can be incorrectly reported as a completed forecast when the first city has a temperature. |

The provider model handles transport and metering. The README workflow owns source decisions, quote validation, tool scoping and delivery. The graph uses the same tool authorization for the root and its delegates. The coverage lives in `tests/test_readme_grounding.py`, `tests/test_engine_checkpoint.py`, `tests/test_repository_scope.py` and `tests/acceptance_ui.py`.

## Live and controlled acceptance

- A fresh API, two successive Workers and Chrome ran the live weather/GitHub workflow with GLM-5.4. After the weather Agent asked for a city, the GitHub task finished and answering with the Simplified Chinese spelling of Shanghai resumed the original weather thread. A separate greeting on the repository thread produced one model request, one receipt and no GitHub read.
- A second fresh workspace checked the actual public Flask README and Open-Meteo. The saved-source mixed request produced one weather receipt. The fresh-source mixed request produced one GitHub receipt and one weather receipt. Each final answer included the expected document reference, its source and the actual Shanghai temperature of 9.1 °C. Each mixed run had four model receipts.
- With a controlled weather timeout and real GLM-5.4 document extraction, reopening the stored thread showed its checked README reference, source, failed weather receipt and safe terminal reason.
- With only the source-planner response deliberately malformed, a user selected the fresh-copy option in the original thread. The retried selection was consumed once. Real GLM-5.4, GitHub and Open-Meteo then produced both requested results and one receipt from each tool.

## Verification result

All three tasks are checked. Two of the four scenarios passed in full and two passed only in part. Locked dependency sync, Ruff, strict mypy, 188 pytest tests (91% coverage), all 23 Chrome scenarios, the package build and strict OpenSpec validation passed. The following findings were reproduced separately using controlled provider responses and the production Worker graph against temporary SQLite databases. Return this change to apply before archive. [Change specification](specs/agent-configuration/spec.md)

1. **Blocker — mixed weather receipts can publish an unsupported temperature.** The request asked for a saved README passage and the weather in Shanghai and Springfield. The weather tool returned 19 °C for Shanghai and a choice of locations for Springfield. The model supplied 28 °C for Springfield. The Worker published it and marked the task completed. The store groups completed tools by name, and the middleware filters out results without a temperature. Check the outcome for each requested location before publishing. Add a regression that keeps the verified README and either asks which Springfield the member meant or identifies the missing result. [Receipt lookup](../../../../src/agentos/store.py#L809) · [Reply assembly](../../../../src/agentos/readme.py#L316)
2. **Warning — a clear custom source choice repeats the question.** After an invalid planner response, a member typed “Please use the saved README.” The Worker issued a new question ID and left the task waiting. It recognizes the option labels and a few exact literals. Resolve a clear typed choice against the original question, preserve its document and tool scope, and cover the free-text path in a regression. [Source selection](../../../../src/agentos/readme.py#L147) · [Custom-reply requirement](../../../specs/task-conversations/spec.md#L232)

## Independent re-verification on 2026-12-09

**Decision: return to apply.** One product blocker and one product warning were reproduced. The English acceptance casebook also needs to be prepared before publication.

| Dimension | Current checkout |
| --- | --- |
| Completeness | OpenSpec reports 3/3 tasks checked. The delta contains one added requirement and four scenarios. The change has no local `testcases.md`, and its task list has no case references. The existing published guide provides DOC-01 through DOC-04 in Chinese. |
| Correctness | Two scenarios passed and two passed in part. Fresh probes exercised the authenticated API, production Worker and SQLite, with controlled model and weather HTTP responses. |
| Coherence | The README workflow owns source decisions, extraction and delivery. The shared model transport handles provider negotiation and per-request metering. Delivery still accepts incomplete evidence when several locations use the same tool. |

| Delta scenario | Current evidence |
| --- | --- |
| An unrelated task in a repository thread | Passed. Standalone requests avoid the planner. When the planner selects the ordinary path, the original input and tools are present and both model requests are counted. |
| Malformed source decision | Partial. Invalid plans offer actionable source buttons. Replaying the clear free-text branch of DOC-02 left the user waiting again. |
| Ordinary model chat is available but JSON response mode is rejected | Passed. Controlled HTTP 400/422 cases cover the ordinary-chat retry and metering. HTTP 401/503 propagate after one request. |
| The independent part cannot be verified | Partial. Missing calls and failed tools preserve the document and a failure reason. DOC-04 reproduced a fabricated observation for the second location. |

1. **Critical — a city with no forecast is reported as measured.** Run `4ecc0489bff643e0965a2746be9400c7` had four model requests, two weather receipts and one actual forecast. Shanghai returned 19 °C. Springfield returned two locations and no temperature. The authenticated thread still returned `completed` with the verified README passage, its source and the unsupported text `Springfield: 28 °C.` Validate each requested observation before final delivery. Preserve the verified passage and identify or clarify the unresolved city. Add a regression with both receipt shapes in one run. [Receipt aggregation](../../../../src/agentos/store.py#L981) · [Weather evidence](../../../../src/agentos/readme.py#L347)
2. **Warning — an unambiguous typed source choice repeats the question.** On thread `7337e3dc26044a5881aa9cf8abc67f06`, a malformed planner reply produced a pending question. Submitting `Please use the saved README.` to its exact question ID returned HTTP 200. The Worker persisted a different pending question ID, with the same two options, and made no further model request. Resolve the typed choice against the saved question and add a regression checking that the original document request completes without a fresh GitHub read. [Source choice](../../../../src/agentos/readme.py#L151)
3. **Publication follow-up.** During apply, use the published guide to produce an English change-local casebook and link its case IDs from the task list. Publish an identical copy after the behavioral findings pass re-verification. [Current guide](../../../../testcases/complete-readme-followups.md)

Strict validation of this change passed. The targeted run of `tests/test_readme_grounding.py`, `tests/test_repository_scope.py` and `tests/test_engine_checkpoint.py` passed all 86 tests. The DOC-02 and DOC-04 failure branches above were independently replayed through the API and Worker. The browser procedures for DOC-01 through DOC-04 and fresh live GLM runs were not executed as part of these change-specific probes. The earlier live observations are recorded above.

## Shared verification run on 2026-12-09

Locked dependency sync, Ruff, strict mypy (18 source files), the wheel and source distribution build, and strict OpenSpec validation all passed. The full backend suite passed 222 tests with 92% coverage. The existing Chrome regression suite passed 25 tests. The shared live GLM-5.4 run passed Worker replacement, an independent Flask README task, evidence reuse, explicit refresh and resumption of the original Shanghai weather thread. [Run and receipt details](../2026-12-09-recover-worker-runs/verification.md#shared-verification-run-on-2026-12-09). The mixed-result and source-choice probes specific to this change are recorded separately above.
