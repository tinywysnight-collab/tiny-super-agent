# Apply evidence for peer waits and specialist retirement

Recorded on 2026-12-20 for [the implementation tasks](tasks.md) and [the manual casebook](testcases.md). This report separates the results of repeatable checks, selected casebook trials and live requests. Manual verification remains open.

## Project checks

| Check | Observed result |
| --- | --- |
| `uv sync --locked` | Passed |
| `uv run ruff check src/ tests/` | Passed |
| `uv run mypy --strict src/` | Passed across 46 source files |
| `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` | 430 passed in 318.79 seconds. Total coverage was 87%, with 93% for both peer waits and graph execution. |
| Storage, recovery and Channel follow-up | 10 passed including one SQLite pin import and repeated Channel binding test added after the full suite started. Nine overlap with the full suite. |
| `uv build` | Built wheel and source distribution. Checked that both contain the scheduler, schema and workspace assets. |
| `uv run pytest tests/acceptance_ui.py` | 90 browser checks passed, including English and Simplified Chinese at 390 × 844 with a running peer or a single remaining Agent. |
| Standalone scripts under `tests/` | `acceptance_general_tools.py`, `acceptance_delegation.py` and `acceptance_multi_agent.py` passed. |
| `openspec validate replace-specialist-delegation-with-mention-wait --strict` and `git diff --check` | Passed |

Previous failures included setup through the retired API, an upgrade fixture that left the migration marker intact, a deadline test that charged time after expiry, and stale browser selectors and asset revisions. Each was addressed before rerunning the affected suite. The panel initially allowed an unknown fault to run an ordinary scenario. It now rejects unsupported cases, faults and actions. The long-chain fixture now grants the internal sleep tool through the system tool list. The SQLite preset initially attempted import after the first checkpoint existed and correctly hit the import conflict check. It now prepares the historical pins before any Worker claims the task. An external test driver repeatedly restarted Workers while the answer was queued. Repeating with one restart at the question boundary completed both upgrade paths.

## Live receipts

The test database was `agentos_test` with disposable schemas. Port 5184 was occupied. Existing processes were left alone.

- `uv run python tests/acceptance.py http://127.0.0.1:54798` passed. General Agent replied READY with one real model receipt and zero tool calls.
- A separate live run on loopback port 60323 used synthetic prompts and three Workers. Architect was asked to consult the two reviewers together and return their reference codes. The original call recorded `mention_agent`, `mode=parallel` and `wait=true`. One caller became `continued`, two items completed, one barrier sealed and one synthesis completed. The final reply contained SEC-41 and PERF-82. Provider receipts totaled five calls including setup, 13,225 input tokens and 4,005 output tokens. The fixture separately checked the order and identity of the tool message supplied to the model.
- Both live launchers stopped their processes and checked that their schemas were gone. Each panel trial ran in its own disposable launcher. The final standalone multi-Agent schema was also checked for removal.

## Casebook coverage

The observations below come from the casebook launcher, API and browser tests, PostgreSQL tests and controlled model transports. A row with outstanding steps does not constitute manual sign-off.

| Case | Observed evidence | Outstanding manual evidence |
| --- | --- | --- |
| PW-01 | All four mode and wait combinations passed. Real Worker requests contained one ordered result for consult-1. Only sequential Perf saw the Security marker before its response. Live parallel synthesis passed. | Repeat the optional clock call and record the attached file reference during a live search. |
| PW-02 | Malformed values returned recoverable errors with no dispatch. Target validation and deduplication passed. | Capture each mutation and follow-up in the browser. |
| PW-03 | Drained to one Worker and heartbeat. A second thread completed while the original caller waited. The resumed caller kept fixture-mm and Critic ran after synthesis. The new member turn used fixture-text. | None for the scripted path. |
| PW-04 | A peer question, concurrent questions and a Watchdog pause completed with both result markers. Browser checks covered locale switching and draft retention. | Repeat both scheduling modes with the exact draft and reverse answer order in separate profiles. |
| PW-05 | Exhausted Security returned a safe failure. Sequential Perf stayed skipped. A separate successful retry before delivery ran before synthesis. Tests checked frozen results and detached reruns. | Collect localized failure and retry screenshots. |
| PW-06 | Two distinct waits and a question completed with a large answer. Tests checked ordered results, truncation, snapshots, attachment manifests and metadata isolation. | Exercise all late-message, private-file, invited-reader and history reconstruction steps together. |
| PW-07 | Tested rollback before publication, restart after commit, simultaneous finishers, lease expiry, synthesis failure and uncertain write. The stale completion was fenced. Synthesis rerun returned 200 without repeating reviewers. An unknown write returned 409 on rerun. | Correlate every trace, request and charge across all six interactive faults. |
| PW-08 | Direct cycles, concurrent opposite waits and the five-Agent chain terminated. The fourth edge returned hop_limit_reached without a Critic start. | Record a fresh follow-up on every trial. |
| PW-09 | Removal before claim or during question, Watchdog and consent suspension settled the caller. Redirecting a queued resume produced zero attempts. | Replay each stale callback and capture re-invitation behavior in both locales. |
| PW-10 | Tested revocation while parked, settling and queued. Bob received 409 on Alice's authorization. Alice received 404 after revocation. Her queued resume was cancelled before claim. The authorized deferred event ran once across repeated reconciliation. | Capture independent Bob consent and outsider live trace denial in the same multi-profile session. |
| PW-11 | Browser and API checks removed the picker, rejected retired writes without mutation and verified both languages, omitted fields, empty lists and authorization. | Record the complete manual editor sequence on a narrow viewport. |
| PW-12 | General-purpose and tool discovery checks passed. Child tool exposure and forced coordination denials were tested. | Replay the complete inventory sequence with the reduced copy and legacy child. |
| PW-13 | SQLite export and repeated import preserved the old Notes v1 pin and left an unpinned task and two Channel events without delegates. The upgrade and SQLite pin import presets both resumed Notes after a single Worker restart, with exactly one Checklist call. The standalone restart acceptance script also resumed the pinned child without repeating its completed sibling. MCP visibility was checked against fresh and historical bindings. | Compare the two OAuth server revisions across every route, invitation and re-invitation in the same browser session. |
| PW-14 | Both settlement orders, rename while running and parked, single remaining Agent, mixed consent, decline and revocation ran. Two identical declines returned 200. Ordered attachment replay survived reinitialization and changed inputs returned 409. | Replay the complete reverse cross-operation conflict matrix and stale callback in signed-in profiles. |
| PW-15 | Earlier handoff and continuation completed in order. Redirects before park, during suspension and after transfer preserved the private first-turn write. | Add the skipped-file control and inspect the invited reader after an explicit prune and restart. |
| PW-16 | Seventeen returns preceded the staged Critic. A fourth sleep exceeded the allowance. The ambiguous write failed with write_replay_ambiguous. Uncertain write rerun returned 409. A controlled clock with a stopped Worker recovered 23 seconds, two calls and 150 input tokens. | Compare marker service counts to every original write signature and collect the raw request-ID mapping locally. |

## Follow-up

Finish the outstanding manual observations during verification. Keep the casebook change-local until verification passes. The combined Kubernetes Worker replacement check depends on both changes landing.

## Return to Apply on 2026-12-21

The initial verification sent the change back to Apply. Seven new regression checks first reproduced late dispatch, duplicate attachment references, missing cancellation labels and stale upload errors. Ten fixture checks initially failed because the controls were missing. The fixes and casebook recheck below supersede the previous follow-up.

- A parent barrier check under the task lock now protects new waits, ordinary pauses and staged handoffs. Tests cover both wait settings with and without re-invitation.
- History search returns only eligible message metadata under the read grant. A synthetic snapshot boundary no longer contributes a duplicate file.
- The execution log resolves localized reason labels. Answer validation checks slot freshness after authorized replay and before upload state.
- The panel implements late_response, repeat_answer, reverse_conflict and history_control. It can prepare a pending response before cancellation. PW-06 now exercises a delayed peer, prior checkpoint, private write and ordered tool reconstruction.
- The first regression run failed one Watchdog assertion. The old stub did not intercept the built-in search and returned a free-form grader answer. A controlled search response and the documented structured grader call restored deterministic behavior with the original assertions. The targeted run and full rerun passed.
- Locked sync, Ruff, strict mypy, build, strict validation and diff checks passed. The final pytest run passed 446 cases at 87% coverage in 301.59 seconds with one dependency warning about a Pydantic field alias. All 91 Chrome checks passed. The standalone multi-Agent, general tool and historical delegation scripts passed. The multi-Agent schema was absent after shutdown.

## Casebook recheck on 2026-12-21

These results use the real API, Worker, Chrome and disposable PostgreSQL workspaces. The fault trials used the loopback model and synthetic input. PW-02 used the base panel script with the PW-01 roster. PW-03 used the standalone harness. Selected checks used pytest instead of manual input. There was no live access to a third-party repository. The live provider run is recorded separately below.

| Case | Observations | Limits of the run |
| --- | --- | --- |
| PW-01 | Handoff and waited calls passed in both orders. The public input preset returned the original file once and its history reference without contents. Live parallel synthesis returned both codes. | The extra clock step was exercised in the mixed trial only. |
| PW-02 | Eight invalid payloads produced no peer starts. Two duplicate target lists produced one start per peer in Perf then Security order. All ten subsequent prompts completed. | API and transport assertions replaced individual browser captures. |
| PW-03 | One Worker completed the unrelated thread, resumed on the old model and respected the outer dependency. A fresh prompt used the new model. | Scripted harness. |
| PW-04 | Two simultaneous peer questions settled in reverse order. Watchdog recovery also produced one continuation. Chrome checked language changes and draft retention. | No separate screenshot set for every order and profile. |
| PW-05 | Sequential failure skipped the dependent and a separate retry completed. Frozen results and retry ordering passed. | The prior early-retry preset was covered by automated recovery tests on this run. |
| PW-06 | With a prior Perf checkpoint, a fresh Security peer and a late reader, each initial context included one marker and file. All searches found the filename without the file body. The caller retained its plan. Private progress and a delayed Critic reply were absent from the returned results. Rebuilt tool IDs were sec-1, perf-1 in order. | Truncation checked with the large fixture answer. |
| PW-07 | All six faults passed. Both commit boundaries and the last-peer race recovered. Expiring the successor lease produced one synthesis. Synthesis rerun returned 200. The unknown write refused replay with 409. | Receipt assertions and counts were used. No full export of trace and charge records. |
| PW-08 | Opposite waits and hop exhaustion terminated with the expected errors. Subsequent ordinary prompts succeeded. Direct cycles are covered by pytest. | Scripted transports. |
| PW-09 | All seven panel faults passed. Late question, Watchdog and authorization submissions returned 409 stale_question. Re-invitation did not reopen them. Four additional Worker regressions verified zero Perf starts after removing the caller. | The bilingual log was checked in Chrome for member preemption. |
| PW-10 | Bob's attempt failed with 409 and Carol's read with 404. Revocation denied Alice's read. Repeated reconciliation and the existing deferred-event assertions passed. | Separate authenticated clients and automated trace checks replaced concurrent browser profiles. |
| PW-11 | The admin's retired create and update fields returned 422. A non-admin change returned 403. The list omitted the field and both language versions of the editor passed. | Browser suite and API checks, without a second narrow-screen screenshot series. |
| PW-12 | Discovery and the built-in helper ran through the preset. Tests checked restricted scopes, zero-tool access and unauthorized child coordination. | Custom reduced and pinned scopes were checked in tests. |
| PW-13 | Upgrade and SQLite import each resumed the original Notes question after a Worker restart with a single Checklist call. The legacy restart harness passed. | Alternate Channel and MCP revision visibility were checked by automated tests rather than one continuous browser session. |
| PW-14 | Both settlement orders, rename in both states, single remaining Agent, decline and consent passed. Identical replies replayed successfully before and after synthesis. Reusing create, rename and rerun IDs returned 409 request_conflict. Both late file variants returned stale_question. | Revocation checked with PW-10 and focused mixed consent tests. |
| PW-15 | Both parked and queued redirections survived restart and pruning. The later reader found the consumed file and omitted the deliberately cancelled input. Automated checks covered the pre-commit window and continuation priority. | The cancelled control was inserted and cancelled within one transaction. |
| PW-16 | The long chain resumed 17 times. Recovery preserved 23 seconds, two requests and 150 input tokens. Both uncertain and ambiguous write trials refused rerun with 409. | Marker and budget counts used in place of retaining raw request identifiers. |

### Live provider

A new test workspace on port 5184 passed `uv run python tests/acceptance.py http://127.0.0.1:5184` with a real READY receipt and zero tools. A separate thread used three Workers with glm-5.4 and recorded one parallel `mention_agent` call, a sealed barrier, two completed items, one completed continuation and both SEC-41 and PERF-82 in the final response. The five model requests including setup used 29,548 input and 696 output tokens. The test launcher stopped the API and Workers and confirmed removal of its temporary schema. Every independent panel run checked its own schema after shutdown.
