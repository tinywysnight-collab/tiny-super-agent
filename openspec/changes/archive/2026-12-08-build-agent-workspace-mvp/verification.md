# build-agent-workspace-mvp verification report

## Archive review after four fixes, 2026-12-08

**Ready to archive.** All 39/39 tasks were complete, with 0 blockers and 0 warnings. The four main specs and their deltas agreed on the text of all 12 requirements and 41 scenarios. At the time of review, the change was still active. [Task list](tasks.md#L71)

| Fix | Verification result |
| --- | --- |
| Waiting and resuming | A thread kept its running status while receiving successive follow-ups. The assistant then asked for a city, and another thread could finish first. Only the answer addressed to that question resumed execution. On resumption the Worker read the follow-ups, question and answer in order. [Interleaved message regression](../../../../tests/test_workspace.py#L173) |
| GitHub repository scope | A request for `docs/guide.md` kept the bound repository. An explicit request for a different repository switched the target. A batch containing an unauthorized target stopped before reading. [Repository scope regression](../../../../tests/test_repository_scope.py#L141) |
| Missing model receipt | The first request timed out. Its retry reported 11 input tokens and 2 output tokens. Both task and workspace showed 2 requests, 1 receipt and a known total of 13, marked as partially reported. [Metering regression](../../../../tests/test_meter_attempts.py#L64) |
| Historical error translation | After a simulated HTTP 503 in Chrome, the same thread was retried. Switching languages while queued, running or complete translated the historical error using its originating run. User messages and successful replies retained their original text. [Browser regression](../../../../tests/acceptance_ui.py#L69) |

**Live browser acceptance.** In an isolated database, the GitHub assistant read the `pallets/flask` README while the weather assistant waited for a city. Two follow-ups reused the first read receipt. In the original weather thread, replying with the Chinese name for Shanghai returned the weather. Both conversations and their usage were available after signing in again. The check confirmed 8 GLM-5.4 receipts, 1 successful GitHub call and 1 successful weather call. [End-to-end acceptance](../../../../tests/acceptance.py)

**Engineering checks.** All 50 pytest tests passed with 89% coverage. Six Chrome UI regressions and submission retry acceptance passed, as did Ruff, strict mypy, syntax checks on both JavaScript files, locked dependency installation, the release build and strict OpenSpec validation (5/5).

**GUIDELINE review.** Each of the four changes addressed a reproduction and a spec scenario. The previous report identified one optional cleanup, the unused `taskRows()` function. The current task table uses `catalogTable()`. The cleanup did not affect archive readiness. [Old function](../../../../src/agentos/static/workspace.js#L586)

## Archive review before the fixes, 2026-12-08

**Outcome.** OpenSpec verification found 0 blockers, 4 warnings and 1 optional cleanup. Archiving with the known warnings was possible. The recommendation was to fix the first two warnings first because they affected which question a reply answered and which repository GitHub read. The change was still active.

| Dimension | Findings |
| --- | --- |
| Completeness | All 35/35 tasks were complete. Four delta specs added 12 requirements. The requirement text in each main spec matched its delta. |
| Correctness | All 12/12 requirements had implementations. The review covered 37 scenarios. Additional tests found the 4 discrepancies below. |
| Coherence | Single-user login, SQLite, the independent Worker, Agent version binding and local tool execution matched the design. Concurrent input could lose its association with a pending question. The review checked the requirement behind each retry, validation and fallback against the new guidelines. |

| Warning | Reproduction and impact | Recommendation |
| --- | --- | --- |
| 1. Input during execution loses the pending question ID | During a weather run, a user added a request in Chinese to reply in English. The task immediately appeared queued. When the first run subsequently asked for a city, the question text was saved with an empty `question_id`. The Worker immediately claimed the earlier addition, leaving no way to address the new question explicitly. [Enqueue](../../../../src/agentos/store.py#L284) · [Save question](../../../../src/agentos/store.py#L464) | Track the running attempt, queued input and pending question separately. Only a reply addressed to that question should consume its ID. Test this interleaving. [Design agreement](design.md#L16) |
| 2. A file follow-up changes the repository | In a thread that had read `pallets/flask`, the user entered `Read docs/guide.md in that same repository.` The parser treated `docs/guide.md` as a new repository. A controlled Worker reading the original repository received `repository_not_requested`. [Text recognition](../../../../src/agentos/runtime.py#L104) · [Preflight check](../../../../src/agentos/runtime.py#L515) | Keep the confirmed repository until the user explicitly changes it. Cover the same path as a file in the current repository and as an explicit new repository. [Repository scope scenario](specs/agent-configuration/spec.md#L37) |
| 3. The token label omits a request without a receipt | The first model request timed out. A retry in the same thread returned 11 input and 2 output tokens. The API counted 2 requests and 1 receipt but returned `total=13, partial=false`. The page hid the unknown usage of the other request. [Metering](../../../../src/agentos/metering.py#L75) · [Display](../../../../src/agentos/static/workspace.js#L319) | When a recorded request lacks a receipt and some usage is known, mark the known total of 13 as partially reported. [Usage requirement](specs/task-conversations/spec.md#L74) |
| 4. Historical errors revert to internal codes after resumption | Chrome initially displayed a Chinese message meaning “The model service returned HTTP 503.” After a Chinese request to continue in the same thread, the old message reverted to `model_http_503` and stayed that way after the next run completed. Rendering used the current status of the whole task. [Message rendering](../../../../src/agentos/static/workspace.js#L905) | Translate the error using its originating run. Test failure, resumption and language switching in sequence. [Bilingual requirement](specs/interface-localization/spec.md#L32) |

**Guideline review.** Submission deduplication, Worker lease checks, tool authorization and historical receipt recovery each had a spec basis. One optional cleanup remained. The current UI and tests contained only the definition of `taskRows()`, and the task list used `catalogTable()`. Removal could accompany a future task table change. [Old renderer](../../../../src/agentos/static/workspace.js#L589)

**Checks in this round.** All 39 pytest tests passed with 88% total coverage. Five Chrome regressions, submission retry acceptance, Ruff, strict mypy, JavaScript syntax checks, build and all five strict OpenSpec checks passed. An isolated database also confirmed serial claiming, resuming an old version and error labels. On desktop and mobile, the composer remained visible while scrolling, and diagnostics started collapsed.

Live GLM-5.4 browser acceptance created 2 tasks and 2 threads. While the weather task waited for a city, the GitHub assistant read the Flask README. Two follow-ups reused that receipt. A reply giving the Chinese name for Shanghai in the original weather thread returned Shanghai weather. The acceptance database contained 8 GLM-5.4 model receipts and 1 successful tool receipt each for GitHub and weather. Both conversations were recoverable after signing in again. [End-to-end script](../../../../tests/acceptance.py)

## Four fixes from the collaboration guideline review

Tasks 11.1–11.4 brought the checklist to 35/35. The table records the behavior after the fixes.

| Scenario | Regression result |
| --- | --- |
| ID matches a display name | Dispatching by ID from the built-in Agent detail page returned the original thread on replay. Typing `@general` still selected by display name and prompted for disambiguation on a collision. [Dispatch regression](../../../../tests/test_workspace.py) |
| Repository short names and file paths | `docs/example` and `sample/project.md` could be dispatched by short name or URL. The original thread supported explicit repository changes and kept its target when asked about a file in the current repository. [Repository scope regression](../../../../tests/test_repository_scope.py) |
| Long READMEs and historical excerpts | A startup command beyond 32,000 characters remained in the receipt and resumed context. A GitHub response with fewer bytes than the file size was marked as an excerpt. Model instructions limited conclusions to the portion read, including historical excerpts. [Receipt and resumption regression](../../../../tests/test_tool_history.py) |
| Page usage requests | Chrome confirmed that Router made zero workspace summary requests while a task went from queued to running. The task list fetched and refreshed the summary, and the child conversation continued to update its own usage independently. [Page request regression](../../../../tests/acceptance_ui.py) |

In this round, 39 pytest tests (88% total coverage), 5 Chrome regressions, browser submission retry acceptance, strict mypy, Ruff and the build passed. The two affected main specs and their delta specs were synchronized.

Live browser acceptance ran again with GLM-5.4 in an isolated workspace. While the weather task waited for a city, the GitHub assistant read the Flask README. A follow-up requesting source text in the same thread reused the original read. A reply with the Chinese name for Shanghai in the weather thread then returned live weather. Both tool receipts recorded success, and both threads were accessible after signing in again.

## Collaboration guideline review before the fixes

This round reviewed the live UI, API, storage and Worker. The checklist stood at 31/31, all 5 strict OpenSpec checks passed, and all 31 pytest tests passed on rerun. The earlier end-to-end results appear below. A temporary database, controlled tool responses and Chrome reproduced the following behavior.

| Severity | Observed behavior | Recommendation |
| --- | --- | --- |
| Warning | After creating an assistant with the display name `general`, dispatch by the valid built-in ID `general` returned 409. The query matched both ID and display name, making dispatch from the detail page ambiguous. [Dispatch query](../../../../src/agentos/store.py#L322) | Resolve an explicit ID to one Agent. Use name disambiguation for typed `@name` mentions. |
| Warning | The tool allowed the repository name in `Read sample/project.md`, but the parser excluded it by extension. A directory exclusion list also rejected `Read docs/example`, although the equivalent GitHub URL was recognized. [Repository recognition](../../../../src/agentos/runtime.py#L78) | Keep the target check before calling the tool. Give an explicitly named short repository and its URL the same authorization. Determine intent independently of extension and directory exclusion lists. |
| Warning | The GitHub tool truncated READMEs at 32,000 characters. In a controlled response, the startup steps appeared past that point. The tool succeeded and flagged truncation, but the model did not receive the steps. [GitHub tool](../../../../src/agentos/runtime.py#L129) | Limit conclusions from an excerpt to what was read. A claim about whether the whole README contains the steps needs complete evidence. |
| Simplification | Router displayed no workspace cost summary. Chrome still observed an `/api/usage` request on opening Router and two more after 2.3 idle seconds. [Page load](../../../../src/agentos/static/workspace.js#L1077) · [Polling](../../../../src/agentos/static/workspace.js#L1313) | Request the endpoint only on the task list that shows workspace totals. Keep task state fresh in Router and show per-thread usage in the child conversation. |

The existing specs explicitly required submission deduplication, exclusion of stale Worker results, tool authorization, missing-usage labels and cost estimation. Each had acceptance criteria. This round recorded findings only and left implementation and specs as they were.

## Recheck of seven fixes

All 7 warnings in the initial report were fixed and covered by regressions in tasks 10.1–10.7. The full checklist reached 31/31. The four main specs were synchronized, with 12 requirements and 37 scenarios. The change remained open.

| Original finding | Observed behavior and evidence after the fix |
| --- | --- |
| 1, 2 | Automatic selection errors now displayed dispatch failure. Retrying kept the same task and original candidate versions. A late tool receipt remained metered and was marked stale. Subsequent model context excluded it. [503 retry and lease takeover regression](../../../../tests/test_route_recovery.py) |
| 3 | Before sending a batch, the Worker checked the user-specified repository. A target mismatch stopped the read. If the user had not named a repository, the assistant asked in the original thread. [Repository target regression](../../../../tests/test_repository_scope.py) |
| 4, 5, 6 | The task table and thread used the same partial-usage marker. Polling updated the sidebar, and switching languages translated visible errors again. [Browser regression](../../../../tests/acceptance_ui.py) |
| 7 | In an isolated workspace, live GLM-5.4 was asked for installation steps absent from the Flask README. Its reply identified the missing information, cited the source and retained the successful receipt. [End-to-end acceptance](../../../../tests/acceptance.py) |

The recheck passed 31 pytest tests, 4 Chrome UI regressions, browser submission retry acceptance, Ruff, strict mypy and the build. Strict OpenSpec validation passed for the four main specs and the active change.

## Initial verification

On 2026-12-08, verification used OpenSpec 2.3.0 and the spec-driven workflow. The review compared implementation and tests with the proposal, design, four delta specs and task checklist, then reran live acceptance in an isolated workspace.

| Dimension | Result |
| --- | --- |
| Completeness | All 24/24 tasks were checked off. The four specs added 12 requirements, each with an implementation. |
| Correctness | All 32 scenarios were reviewed individually. The findings below identify behavioral discrepancies and gaps in acceptance coverage. |
| Coherence | The API, SQLite, independent Worker, version binding and receipt metering matched the design. Tool writes from expired Workers lacked the required claim identifier check. Layout and shared state had some inconsistencies. |

## Warnings from initial verification

| Item | Observation and recommendation |
| --- | --- |
| 1. Resuming after routing failure | In an isolated database, a routing model 503 left a failed task displaying selection in progress. The next run in the original thread had no candidates and picked the provisional General Agent. Persist incomplete selection and repeat it or ask the user to choose an Agent until binding succeeds. Test continuing the same thread after a 503. [Claim logic](../../../../src/agentos/store.py#L381) |
| 2. Stale Worker writes | A Worker lost its lease after sending a tool call. A new Worker could finish first, yet the old Worker could still write a result that the next run restored as evidence. Check the lease in the same transaction or mark whether the receipt is eligible as evidence while accounting for the call. Add a test with two interleaved Worker writes. [Receipt writer](../../../../src/agentos/store.py#L488) |
| 3. GitHub request target | In a controlled model test the user specified pallets/flask, but the model supplied a different public repository and the Worker read it. Check the normalized repository ID against an explicit user target. Test a mismatched call to verify refusal or clarification. [Tool dispatcher](../../../../src/agentos/runtime.py#L422) |
| 4. Partial token display | In the browser, an input-only receipt appeared as 100 with a partially reported label in the child conversation (in Chinese). The corresponding task row showed only 100. Reuse the completeness marker and assert its presence on the task row. [Task table](../../../../src/agentos/static/workspace.js#L536) |
| 5. Task state in the right sidebar | While a child conversation was open, the thread header showed completion while the sidebar still showed the same task queued. Refresh sidebar task data on polling and test the state transition within the page. [Polling](../../../../src/agentos/static/workspace.js#L1290) |
| 6. Switching the language of visible errors | In the browser an English login error remained in English after switching to Simplified Chinese. Retain the error code, rerender it when the language changes and test switching after failure. [Error display](../../../../src/agentos/static/workspace.js#L250) |
| 7. Requested steps absent from README | Successful reads and HTTP 404 were covered. The repository lacked a reply assertion for a readable document missing the requested steps. With a README that lacks startup instructions, check that the assistant identifies what is missing and preserves the successful read receipt. [Relevant scenario](specs/agent-configuration/spec.md#L37) |

## Verification evidence

- Strict OpenSpec validation, Ruff and strict mypy passed. All 17 pytest tests passed with 88% total coverage.
- Browser retry acceptance passed for a lost response after server commit, refresh, intentional resubmission of identical text and a late response after navigating away.
- In an isolated database, live GLM-5.4 passed weather, GitHub README, same-thread follow-up for the original link, resuming Shanghai weather, metering, language switching and signing in again.
- A local browser script also confirmed the fixed composer, new task entry and draft retention at desktop and mobile sizes. At the time, that viewport check was not committed to the repository.

The Verify workflow found no missing requirement or unfinished checklist task, with 0 blockers and 7 warnings. It allowed archiving with warnings. The recommendation was to address routing failure, stale receipts and repository targets first. This round only verified the change and left it open.

## English manual casebook review (2026-12-09)

The [manual casebook](testcases.md) maps 41 archived scenarios to 10 manual cases. The task IDs and scenario titles were checked and the [published copy](../../../../testcases/build-agent-workspace-mvp.md) was verified byte for byte. The browser walkthroughs and live model steps in this edition were not rerun during the documentation review. The MVP-10 data setup ran in a disposable database. Its five samples included the historical USD 0.003452 estimate, the retry with two requests, one receipt and 13 known tokens, and the superseded tool result.
