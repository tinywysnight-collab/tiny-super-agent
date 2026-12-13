# Verification report for retry-native-verification-stages

Verified on 2026-12-13. Archive remains on hold for owner testing.

| Dimension | Result |
| --- | --- |
| Completeness | Five tasks, three added requirements and all six scenarios in the [manual casebook](testcases.md) exercised. |
| Correctness | Each continuation started at the interrupted stage. Technical failures retained the latest safe input. A negative recheck, changed source, stale run or missing permission could not release a correction. |
| Coherence | The existing frozen candidate, native RubricMiddleware, LangGraph message replacement, Worker leases, metering, session checks and execution log are reused. No new orchestration engine, tool, dependency or database migration. |

## Resume only the failed native verification stage

### VR-01 Restart initial grading without collection

Passed. In an isolated workspace with a scripted HTTP provider, the first grading request returned HTTP 503. After restarting the Worker, the new run made exactly one initial grading request, one correction and one second grade. The main graph ran once across the two attempts. The original eight and its warning remained in history. A protected draft could be checked again without acquiring correction rights.

### VR-02 Restart the failed correction

Passed. The first new request used the private first-round feedback, original draft, original evidence and a refreshed budget notice with no tools. Only the recheck followed. In a separate controlled read-only MCP variant the main Agent read line 31 of an 80,000-line source, and the first grader inspected line 70,000. Both passages reached the replacement correction after a restart. The external MCP operation ran once across all attempts. Grader file inspection was limited to retained sources.

### VR-03 Restart only the second grade

Passed. A completed private seven stayed out of the conversation, API and log until the second grade passed. After restart one grading request used the frozen names and iteration. The next user turn saw seven in the accepted graph history. A negative grade ended without another correction. Changed criterion names could not pass. The negotiated JSON-only and incomplete-plan variants retained the original context.

Implementation evidence includes `src/agentos/answer_verification.py` for the private stage payload and native iteration, `src/agentos/deep_execution.py` for frozen delivery and checkpoint replacement, and `tests/test_verification_retry_stages.py` for stage, privacy and recovery cases.

## Authorize and account for durable verification retries

### VR-04 Reject unsafe or obsolete recovery

Passed. The authenticated task endpoint accepted only the source run identifier. An invited viewer received HTTP 403, an outsider received 404, and concurrent owner submissions returned 200 and 409 with one new run. Historical results without a recoverable candidate, later turns, closed assignments, negative assessments and pending writes offered no action. A changed receipt or revoked access between queueing and dispatch caused zero new provider calls. Targeted regressions first exposed a changed model binding after claim and lost membership between verdict and publication. Both are guarded before sending or committing the correction and checkpoint.

### VR-05 Keep retries bounded across failures and replacement

Passed. A five-run sequence interrupted the first grade, revision, second grade and second grade again before passing. It used 7,697 input tokens including reservations in the fixture. Only the first run collected the answer. The subsequent stages were grading and revision, revision and recheck, recheck alone and recheck alone. A single recovery payload moved to the latest failure and was cleared after success. Repeated revision failure retained 1,286 spent and 1,498,714 available before the last continuation. Separate tests checked run and delegated shared ceilings, estimates without receipts, provider cooldown and changed access. Lease replacement neither replayed a reserved correction nor reissued an already committed grade.

See `src/agentos/verification_retry.py`, `src/agentos/api.py`, `src/agentos/store.py`, `src/agentos/batch_budget.py`, `src/agentos/runtime.py`, `src/agentos/review_workflow.py` and `tests/test_verification_retry.py`. The original source identity preserves the scope and budget of a delegated parent. Completed child assignments remain closed.

## Offer localized stage recovery beside the affected answer

### VR-06 Request recovery from the thread

Passed. The three stage labels, cost notice, pending controls, source links and old warnings were checked in English and Simplified Chinese. Both tabs retained unsent drafts when their submissions raced. A stale action refreshed the same thread without a second continuation. A 390-pixel layout test exposed a global menu rule that displaced the warning. Restricting it to the menu restored the log and action inside the reply. Static asset hashes matched. Evidence includes `src/agentos/static/workspace.js`, `src/agentos/static/strings.js`, `src/agentos/static/workspace.css`, `src/agentos/static/index.html` and `tests/acceptance_ui.py`.

## Validation

- Red tests reproduced absent private recovery, API and UI support before implementation. All 45 dedicated backend tests passed. Twenty-four targeted Chrome checks passed, including four new cases with controlled API responses. Fifteen isolated variants with the actual API, Worker and controlled provider passed on the final code, including the real browser race and local MCP test.
- A separate clean API and Worker on an unused loopback port passed `tests/acceptance.py`. GLM-5.4 returned READY with 4,479 input tokens, 3 output tokens and zero tool calls.
- A separate live continuation used an injected draft of eight and a simulated HTTP 503 on its first grade. The explicit retry then used the real GLM-5.4 service for initial grading, tool-free correction and recheck. The receipts were 1,577/1,286, 561/35 and 1,746/561 input/output tokens. The verified seven was delivered after 29.492 seconds with no business tools or main graph replay. This probe measures one example.
- `openspec validate retry-native-verification-stages --strict`, `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/`, `uv build` and `git diff --check` passed. The wheel contains the current runtime and browser assets.
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` passed with 1,137 tests and 94% coverage.

## Assessment

No critical issue, open warning or unexecuted casebook scenario remains. Faults, quotas and permission changes were controlled locally. The live provider did not supply the intentional outage. No production PR, running workspace or existing Worker was restarted or modified during acceptance. Recovery applies prospectively to eligible outcomes produced with the new code. Historical diagnostics cannot reconstruct private state.

## Archive verification on 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | 5/5 tasks, 3 requirements and 6 scenarios reviewed. OpenSpec strict validation passed. |
| Correctness | Pass | VR-01 through VR-06 reviewed against the current code, controlled regressions and applicable prior records. |
| Coherence | Pass | The private state and authorization checks protect all three stages. Only the separately specified digest-matched recovery permits a missing initial record. |

Implementation inspected in `src/agentos/verification_retry.py`, `src/agentos/answer_verification.py`. Regression coverage includes `tests/test_verification_retry.py`, `tests/test_verification_retry_stages.py`.

At revision `153dcb3`, locked dependency sync, Ruff, strict mypy and package build passed. The complete suite passed 1,240 tests with 94% coverage. All 121 cases in `tests/acceptance_ui.py` passed. Isolated `tests/acceptance.py` ran on port 62527 with a fresh API, Worker and database. One real glm-5.4 receipt recorded 4,484 input tokens, 3 output tokens and zero tool calls.

The manual casebook was checked against the current implementation. The checks above were automated. The original manual journeys were not individually repeated during this pass. Earlier measurements remain historical. No blocking implementation findings for archive. This decision does not authorize production promotion.
