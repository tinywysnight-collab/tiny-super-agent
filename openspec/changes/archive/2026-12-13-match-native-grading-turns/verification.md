# Verification report for match-native-grading-turns

Verified on 2026-12-13. Archive remains on hold for owner testing.

| Dimension | Result |
| --- | --- |
| Completeness | Four tasks, one requirement and three scenarios covered. |
| Correctness | Physical send limits, correction, early closure, prior reservations and compatibility were checked through native model calls and the execution log. |
| Coherence | Only the return expression of the existing Worker calculation changed behavior. Deep Agents still owns grading, tool use and rubric iteration. No new counter, task-specific branch, dependency or database migration was introduced. |

## Match each native grading allowance to effective main turns

### MT-01 Match the completed main work with a four-request minimum

The original formula produced 12 failing tests out of 21 in `tests/test_grader_budget.py` after changing the expected limits. For example, before the fix a 27-turn task stopped at 13 requests. After changing `grader_request_limit` in `src/agentos/answer_verification.py`, the tests exercised 0, 1, 2, 3, 4, 5, 8, 17, 27, 32 and 64 effective main responses. Results were four through the four-turn boundary and equal to effective work thereafter. Invalid and incomplete attempts, a child, compaction and other stages did not increase the count.

### MT-02 Reserve the last request for the verdict

The installed native rubric completed 63 distinct read requests followed by one verdict-only request for a 64-turn task. The last notice showed one usable step. A forbidden 27th read on a 27-turn task was rejected with 27 of 27 spent and 26 reads. A shorter path accepted an early verdict. `tests/test_context_guidance.py` and `tests/test_revision_admission.py` covered pressure, shared balances, time and failed authorization.

### MT-03 Keep each frozen allowance across recovery and recheck

The replacement Worker could spend two, one or zero requests after 15, 16 or 17 reservations of a frozen 17. Legacy drafts retained their explicit 13 or the fallback four. After an early grade and one correction, rechecking started with 27 fresh slots, charged the prior input and ended after 26 reads and the verdict. The 32-turn regression retained 32 slots for each grade at both configured collection limits. `tests/test_verification_retry.py` exercised manual stage recovery.

## Checks

- Strict validation, whitespace checks, locked dependency sync, Ruff, strict mypy for 51 files and the source and wheel builds passed.
- The casebook's targeted selection passed all 70 tests. The full repository run passed 1,182 tests with 94% coverage in 171.03 seconds.
- `uv run python tests/acceptance.py http://127.0.0.1:64558` passed with a fresh SQLite database and separate local API and Worker. The browser confirmed one READY reply, with an actual glm-5.4 receipt for 4,484 input and 3 output tokens. The smoke task used zero tools.
- The controlled cases used automated Worker fixtures and scripted HTTP transports. They were not repeated click by click against production data. No access revocation or Worker failure was induced during the live runs.

## Live comparison

Five idle Workers were restarted in sequence. All produced fresh heartbeats and the API remained available. Each benchmark used a new thread pinned at enqueue time to the existing MiniMax-M4 revision 7, with a 128,000-token context, Code Assistant version 31, banking-code-review version 3, the same PR input and extra verification criteria, and 5,000,000 input tokens per task. Existing agent defaults and earlier tasks were unchanged. The selected effort pertains to the main Agent. Grader and revision requests have no separate recorded effort.


| Effort | Main requests / effective turns | First grade | Time | Reported input / output | Read-only MCP results | Delivery |
| --- | --- | --- | --- | --- | --- | --- |
| High | 23 / 23 | 12 of 23 | 477.3 s | 1,201,356 / 31,845 | 13 of 13 succeeded | Original draft retained, unverified |
| Max | 27 / 26 | Never reached | 888.5 s | 1,203,922 / 62,816 | 13 of 13 succeeded | Collection failed, no report |

High thread `f2778a9efaa84d94a9adfdb8f98c9466` reached a separate completion limit of 2,048 tokens on its twelfth grading request. This was before deployment of `remove-native-grading-output-cap`. The observed 23-request ceiling matched main work. No revision or recheck ran.

Max thread `7e9e4531b74e4e6ea027f20344aca79a` incurred one additional compaction request. It reached 6,144 output tokens in 48.485 seconds and fell back to deterministic reduction of 23 turns. The read enabling the lazily loaded `get_file_contents` tool dropped out of the context. The last two requests listed no active business tools. The final proposal included two calls to that tool without reloading it. The platform rejected the batch with `invalid_tool` before execution. No grading allowance was frozen. A larger compaction allowance alone would not guarantee preservation of a tool selection.

## Assessment

Pass for the grading allowance change. No open issues with its acceptance scenarios. The comparison establishes the observed ceilings and failure boundaries only. Neither benchmark delivered a verified report. The missing lazy tool selection after reduction is a separate follow-up. No external comment was posted.

## Archive verification on 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | 4/4 tasks, 1 requirements and 3 scenarios reviewed. OpenSpec strict validation passed. |
| Correctness | Pass | MT-01 through MT-03 reviewed against the current code, controlled regressions and applicable prior records. |
| Coherence | Pass | Initial grading and recheck use the frozen effective turn count with a minimum of four requests. |

Implementation inspected in `src/agentos/answer_verification.py`. Regression coverage includes `tests/test_grader_budget.py`.

At revision `153dcb3`, locked dependency sync, Ruff, strict mypy and package build passed. The complete suite passed 1,240 tests with 94% coverage. All 121 cases in `tests/acceptance_ui.py` passed. Isolated `tests/acceptance.py` ran on port 62527 with a fresh API, Worker and database. One real glm-5.4 receipt recorded 4,484 input tokens, 3 output tokens and zero tool calls.

The manual casebook was checked against the current implementation. The checks above were automated. The original manual journeys were not individually repeated during this pass. Earlier measurements remain historical. No blocking implementation findings for archive. This decision does not authorize production promotion.
