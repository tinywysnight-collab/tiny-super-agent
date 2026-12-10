# Deep Agents Worker verification report

## Archive verification after weather and README fixes, 2026-12-09

| Dimension | Result |
| --- | --- |
| Completeness | All 12/12 tasks were complete. The two delta specs contained 4 requirements and 18 scenarios. |
| Correctness | Each of the 4/4 requirements had implementation and test evidence. Failing cases reproduced the two previous discrepancies. Targeted regressions and live integration acceptance passed after the fixes. |
| Coherence | The Worker retained the thread-bound Agent version, tool permissions, leases and durable receipts. The user-requested README refresh counted as an actual tool read. Subsequent model extraction was metered from the provider receipt. Weather reuse linked to the original receipt. |

- **Weather.** After one reply to the city question, repeated requests for the same successful forecast within the run gave each model tool call a result. The execution log linked them to the same forecast receipt. Controlled regressions covered multiple model steps, a single batch and delegated requests, reclaiming a run, different places with the same name and a later refresh. Live Open-Meteo returned the same location ID, `1796236`, for the Chinese name for Shanghai and “Shanghai, China”. That run requested one forecast. [Weather regressions](../../../../tests/test_deep_weather.py) · [Live adapter](../../../../src/agentos/runtime.py#L191)
- **README.** English and Chinese requests against the same old snapshot asked to use only the existing README, or to use only the README after first refreshing it from GitHub. The former added 0 reads. The latter added 1 read and cited the new version. A fixture changed both the startup command and source URL, confirming that a later follow-up still used the new receipt. Regressions also covered refresh failure and a Worker restart after the read. [Snapshot and refresh regressions](../../../../tests/test_readme_grounding.py#L216)
- **Live GLM-5.4.** In an isolated workspace, the Worker was replaced while the weather task waited. The GitHub assistant completed the Flask README exchange first. A snapshot follow-up reused existing evidence. Explicit refresh run `43840bdad0464022a70038967f391116` performed 1 read. A reply with the Chinese name for Shanghai in the original weather thread `e749bd28a68b424a80f874c3362d2782` produced 1 Shanghai weather receipt. The weather task had 3 model receipts in total. The time zone wheel also passed acceptance for old and new versions and catch-up installation on a third Worker. [Live browser acceptance](../../../../tests/acceptance.py) · [Wheel acceptance](../../../../tests/acceptance_tool_wheels.py)
- **Project checks.** All 151 backend tests passed with 89% total coverage. All 22 Chrome tests and the submission retry check passed. Locked dependency sync, Ruff, strict mypy and the sdist and wheel builds passed. Key modules in the distribution matched their source. All 6 checks in `openspec validate --all --strict` passed.

**Verification passed. Ready to archive.**

## Review before the fixes

**This round still fell short of archive readiness.** All 10 tasks were checked off, but two discrepancies remained against the acceptance scenarios.

- Live GLM-5.4 acceptance passed. A replacement Worker took over while the weather task waited, and the GitHub assistant completed the README task first. One reply with the Chinese name for Shanghai in thread `7d105cb2fef24311b8ac25a99a81d622` produced one Open-Meteo receipt on resumption. In a separate controlled-model execution through the actual graph, the model requested the same city again after a successful result. Run `1abfcad3e5434b1e8fb1981169bfa8fc` called the weather tool twice and recorded two successful receipts. [Weather acceptance criteria](specs/task-conversations/spec.md#L9)
- README acceptance ran again in two independent temporary databases. A request to refresh from GitHub produced zero new reads and returned `make serve` from the old snapshot. A request to use only the existing README could still leave the thread waiting for a repository name it already had. All 14 existing README regressions passed, but neither input was covered. [README acceptance criteria](specs/agent-configuration/spec.md#L34) · [Snapshot selection](../../../../src/agentos/readme.py#L10)

All 126 backend tests, 22 browser tests and submission retry acceptance passed with 90% backend coverage. GLM-5.4 also passed selecting JSON in the original thread, virtual file reads and writes, and time zone wheel acceptance, including resuming an old version and executing after a third Worker caught up. Strict OpenSpec validation, Ruff, strict mypy, locked dependencies and the build passed.

## Independent pre-archive verification, 2026-12-09

**Decision: defer archiving.** OpenSpec showed 10/10 tasks complete. A fresh check of 4 requirements and 17 scenarios across the two delta specs found two user-visible discrepancies.

| Spec scenario | Reproduction | Acceptance criteria for the fix |
| --- | --- | --- |
| Restart the Worker while waiting | In a fresh database, the Worker was replaced while live GLM-5.4 weather task `3e09b82a5f424fae9994f18472a9a776` waited for a city. The task completed after a reply with the Chinese name for Shanghai, but thread details returned 2 `weather` receipts. The live script expected 1 and failed. The script cleaned up that first database, leaving the two calls’ arguments and upstream results unknown. In a separate controlled-model run through the real graph, submitting the Chinese name for Shanghai once led to 2 identical Shanghai queries and 2 actual tool executions. | Cover Chinese city names and repeated model requests for a successful city query after one answer. Check actual execution count, receipts and sources in the same thread, while preserving queries for other cities and later refreshes. [Acceptance assertion](../../../../tests/acceptance.py#L173) · [Business tool entry point](../../../../src/agentos/deep_execution.py#L91) |
| Check steps in the specified existing README snapshot | A controlled model on the real Worker graph with temporary SQLite reproduced both failures. Given `Use only the README, but refresh it from GitHub first`, the Worker disabled the read tool and answered with `make serve` from the stale snapshot. Given `Use the existing README only`, the model could call `ask_user` and leave a thread with a known repository waiting. | Send explicit refresh and reuse requests against the same old snapshot. The first should read and cite the new document. The second should answer from the existing receipt with a source and without another read or question. [Snapshot selection](../../../../src/agentos/readme.py#L10) · [Model branch](../../../../src/agentos/deep_model.py#L140) |

A separate geocoder check using the Worker’s `language=en` returned 0 candidates for the Chinese name for Shanghai. Searching that name with the Chinese language parameter, or searching “Shanghai” with the English parameter, found the city. This established a reproducible input difference. The arguments of the two receipts from the first failed task remained unknown. [Geocoding query](../../../../src/agentos/runtime.py#L183)

In the remaining checks, 126 backend tests passed with 90% total coverage. All 22 Chrome tests, web submission retry, locked dependencies, Ruff, strict mypy, package builds and 6 strict OpenSpec checks passed. Live time zone wheel acceptance passed in full. The new version made 1 conversion, old-version resumption `a9c8f01953e948dda5ec13feca8447b4` completed with zero business tool calls, and the third Worker caught up and executed its queued task. The previous `model_failed` did not recur. [Time zone wheel acceptance](../../../../tests/acceptance_tool_wheels.py)

Built-in tool acceptance using the same code passed in a separate fresh database. On the second task, `aa56a45217d846a0be8500e21d16c9db`, the model received the Chinese name for Shanghai, used `Shanghai, China` as its argument and obtained 1 Open-Meteo receipt. This round also passed the Flask README, selecting JSON after refresh and reading back a newly written file. The two weather runs differed, and the README routing issue was independently reproducible.

## Recheck after the preceding apply

The following results predate the independent recheck above.

| Dimension | Recheck result |
| --- | --- |
| Completeness | All 10/10 tasks were complete. The two delta specs contained 3 added requirements, 1 modified requirement and 17 scenarios. |
| Correctness | All 4/4 requirements had implementation and acceptance evidence. Live model tests covered external integration. Controlled model tests covered failures, replay and concurrency. |
| Coherence | Router continued to bind Agent versions. The Worker used one Deep Agents execution graph. The platform committed checkpoints, associated receipts and aggregated usage. |

### Three issues fixed in that round

| Issue | Acceptance evidence |
| --- | --- |
| Queued additions changed the answer to a follow-up | Before the question was published, the user requested Celsius in Chinese, then selected the Chinese name for Shanghai or entered a multiline city name. The actual `ask_user` return value matched the submitted answer verbatim. The addition appeared once as a separate user message. A new Worker restored both the old graph’s parent and delegation checkpoints. Request replay, retry after 503 and two questions in one batch passed. Each tool request remained adjacent to its result in model history. [Resumption implementation](../../../../src/agentos/deep_execution.py#L65) · [Real graph regression](../../../../tests/test_deep_worker.py#L88) |
| Missing receipts for file and delegation tools | The controlled graph recorded 6 execution receipts covering parent reads and writes, failure to read a missing file, a child directory listing and file read, and delegation settled against the original run after a reply. Each receipt linked its initiating model request and tool call ID. Duplicate reports counted once. Receipts omitted file contents and delegated payloads. Live GLM-5.4 wrote and read back the same value, with 2 successful receipts for 2 tool calls. [Receipt implementation](../../../../src/agentos/store.py#L744) · [Execution and metering regressions](../../../../tests/test_deep_meter.py#L322) |
| README follow-ups asked for a repository despite an existing answer | After a live Flask README read, GLM-5.4 returned the requested source link in the original thread. It then identified the absence of installation and startup steps for a specified tool and cited the exact source from that same README. Neither follow-up read from GitHub again. Controlled cases covered valid and invalid quotes, an attempted second read, excerpt and complete documents, explicit refresh and switching repositories. [Snapshot handling](../../../../src/agentos/readme.py) · [Deterministic regressions](../../../../tests/test_readme_grounding.py) · [Live source](https://github.com/pallets/flask/blob/main/README.md) |

### Acceptance results for that round

- **Live concurrency and resumption.** An isolated API and Worker used GLM-5.4. The Worker was replaced while the weather task waited for a city, and the GitHub task completed first. Replying with the Chinese name for Shanghai in the original weather thread produced one Open-Meteo receipt. Task `2f9c8e745894463994c2706c8e6bdaac` had 3 model receipts across two runs. A separate format question completed in its original thread after refresh and selecting JSON. [Browser end-to-end acceptance](../../../../tests/acceptance.py)
- **Tools and permissions.** The new tool remained unavailable with 1/2 Workers ready. At 2/2, the new version received one time zone wheel receipt converting Shanghai 2026-01-12 09:00 to New York 2026-01-11 20:00. The resumed old version retained only its weather permission. A third Worker caught up and executed the original wheel. During the first attempt the old version reported `model_failed` on resumption. Two subsequent independent full wheel acceptance runs passed. The cause of the first failure remained unknown. [Live wheel acceptance](../../../../tests/acceptance_tool_wheels.py) · [Execution versions and tool scope](../../../../tests/test_deep_graph.py) · [Repository authorization](../../../../tests/test_repository_scope.py)
- **Platform and browser.** All 126 backend tests passed with 90% total coverage. All 22 Chrome tests and submission retry acceptance passed, covering member visibility, answering one question across windows, buttons and free text, language switching and refresh. File acceptance waited for messages in the new thread before reading that thread’s completion state to avoid taking state from the previous conversation. Controlled transports validated failed receipts, expired leases and legacy data migration. [Checkpoints](../../../../tests/test_engine_checkpoint.py) · [Historical evidence](../../../../tests/test_tool_history.py) · [Chrome regressions](../../../../tests/acceptance_ui.py) · [Submission retry](../../../../tests/acceptance_retry.py)
- **Build and specs.** Locked dependency sync, Ruff, strict mypy and both sdist and wheel builds passed. The runtime entry point, engine modules, README module, SQLite schema and browser scripts in the wheel matched the source. All 6 checks in `openspec validate --all --strict` passed.

All live acceptance runs used temporary databases and separate ports.

## English manual casebook review (2026-12-09)

The [manual casebook](testcases.md) maps 18 archived scenarios to 7 manual cases. The task IDs and scenario titles were checked and the [published copy](../../../../testcases/integrate-deep-agents-worker.md) was verified byte for byte. The browser walkthroughs and live model steps in this edition were not rerun during the documentation review.
