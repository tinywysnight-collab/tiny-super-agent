# Verification of recover-worker-runs

## Final verification before archive (2026-12-09)

**Passed for archive.** All three tasks have case IDs in the [task list](tasks.md). The [English manual](testcases.md) covers all three scenarios of the recovery requirement. The earlier casebook blocker is resolved.

| Case | Fresh evidence |
| --- | --- |
| R1 | Separate Worker processes lost three successive leases on a single run. Its three stale completions could not overwrite the single terminal failure. The second task and a new turn in the original thread both finished. |
| R2 | The documented helper exercised real SQLite locks on claim, renewal and terminal publication. During the normal-timing renewal case, the same process renewed after its initial timeout and produced one final answer. Queue progress and reclaim after the contended finish were also checked. |
| R3 | Through the authenticated QA API and production graph, a mismatched answer failed without a new model or tool call. A new turn read the original file containing `PILOT-42` from the retained checkpoint. Replaying the accepted submission produced one new turn. |

The fault cases ran through the authenticated API and disposable SQLite databases with the casebook helper. The new English commands, scenario titles, file references and case-to-task mapping were checked. The browser instructions were reviewed; the three fault cases were not individually clicked through. The implementation follows the documented lease ownership and checkpoint recovery decisions.

In the shared re-verification, 89 targeted regressions passed. The full backend suite passed 222 tests with 92% coverage, and 25 Chrome regressions passed. Locked dependency sync, Ruff, strict mypy, wheel and source distribution builds, and strict OpenSpec validation passed.

The separate GLM-5.4 Chrome acceptance used GitHub and Open-Meteo. The replacement Worker completed the independent Flask README task while the weather task waited. Saved evidence was reused, and an explicit refresh made one new repository read. Answering the original question resumed weather thread `16e4db984bae4e41a7eaa2d48c17ff92` on its bound version. One accepted Shanghai weather receipt (sequence 3) and three model receipts were checked for that task.

The three scenarios in the [change specification](specs/task-conversations/spec.md) have implementation and regression evidence.

| Scenario | Implementation and observed behavior |
| --- | --- |
| Three claims expire for one run | `Store.claim` counts committed start events within the write transaction. On the third lease expiry it records one terminal failure and proceeds to the next queued run. The regression checks three distinct claims, one failure message, rejection of all three late completions, and an independent attempt budget for a subsequent request. A legacy run without recorded starts can still be reclaimed. |
| SQLite is busy or locked | `Worker.once` returns control to the polling loop on SQLite busy/locked results, including a terminal write made while handling an earlier exception. The heartbeat retries a contended renewal. Tests use real SQLite contention for claim, terminal writes and renewal. After the lock clears, unrelated work completes and an expired, uncommitted run is reclaimed under a new lease. |
| A checkpoint answer is missing | The accepted failure event retires the unusable interrupt when the next run reads its checkpoint. The retained branch still supplies conversation and file state. The regression reopens the database, sends the same ordinary reply twice, and verifies a single continuation on the same thread, the earlier failure event, and the original virtual file. A stale lease cannot retire a newer accepted question or publish a late result. |

The evidence is in `src/agentos/store.py` (`claim`, `_start` and `finish`), `src/agentos/runtime.py` (`database_busy` and `Worker`), and `src/agentos/deep_execution.py` (`graph_input`).

## Checks

- All 18 tests in `tests/test_worker_queue.py`, `tests/test_engine_checkpoint.py` and `tests/test_deep_worker.py` passed together against temporary databases.
- The project browser regression run passed all 23 Chrome scenarios.
- Strict OpenSpec validation passed for this change.
- Locked dependency sync, Ruff, strict mypy and the wheel and source distribution build passed. The complete test suite passed all 188 tests with 91% coverage.
- In the live GLM-5.4 run, a replacement Worker completed the independent GitHub task while the weather thread waited for input. Answering with the Simplified Chinese spelling of Shanghai resumed the original weather thread. All three tasks and all three specified scenarios are verified and the change is ready to archive.

## Re-verification on 2026-12-09 under the current casebook rules

**Assessment.** The current implementation meets the Worker recovery requirement. One documentation blocker remains before the casebook can be published and the change archived.

| Dimension | Current evidence |
| --- | --- |
| Completeness | OpenSpec reports 3/3 tracked tasks complete. The delta contains one added requirement and three scenarios. The change-local English casebook is missing. |
| Correctness | All three scenarios were checked against the current code and fresh isolated regressions. R1 and R3 were also replayed through the authenticated API using the published guide's fault-injection helper. |
| Coherence | The queue counts committed starts and publishes exhaustion in its claim transaction. Lease-conditional terminal writes protect the result. The Worker handles SQLite busy/locked codes at claim, renewal and finish. Checkpoint recovery retains the accepted branch, retires the mismatched interrupt and starts a new turn on that branch. |

| Scenario | Fresh result |
| --- | --- |
| Process loss repeatedly expires a run's lease | **R1 passed through the API and separate Worker processes.** Three processes exited with code 70 on the same run with distinct leases. The next claim selected the second task. Replaying all three stale completions left three start events and one failure. The second task and a new request in the original thread both completed. The additional delegated-child exhaustion regression also passed. |
| SQLite contention during queue or lease operations | **R2 passed at the regression level.** Temporary SQLite databases exercised claim contention, a locked heartbeat operation and contended terminal writes on successful and failing execution. The Worker resumed polling or renewal and reclaimed unfinished work under a new lease. The guide's timed three-branch browser walkthrough was not run in this review. |
| Continue the original conversation after a checkpoint-answer mismatch | **R3 passed through the API and the real graph with controlled model responses.** A queued answer was associated with a different question. The run failed with `checkpoint_answer_missing` before another model call. A new Worker reopened the database, accepted one continuation from two identical submissions and read `PILOT-42` from the existing virtual file. The retained thread contained its earlier failure and exactly one write receipt and one read receipt. |

The three targeted test files named above passed **18/18**. The additional case `tests/test_delegation_queue.py::test_expired_child_exhaustion_wakes_parent` passed. `openspec validate recover-worker-runs --strict --no-interactive` passed. R1 and R3 used disposable databases and in-process authenticated HTTP clients. Screenshots and a live GLM run were outside these two replays.

**Critical — casebook publication.** The existing [published R1–R3 guide](../../../../testcases/recover-worker-runs.md) is in Chinese and uses links relative to its published location. There is no change-local `testcases.md`. The [task list](tasks.md) does not link a casebook or associate its tasks with case IDs. During apply, make the existing guide the English change-local original, use repository-root paths for shared references and map the three tasks to the relevant cases. On a successful re-verification, publish and byte-compare the full copy as required by the [project guide](../../../../AGENTS.md#manual-end-to-end-cases).

## Shared verification run on 2026-12-09

Locked dependency sync, Ruff, strict mypy (18 source files), the wheel and source distribution build, and strict OpenSpec validation all passed. The full backend suite passed 222 tests with 92% coverage. The existing Chrome regression suite passed 25 tests. A separate live Chrome run used GLM-5.4 and a fresh temporary workspace. The Worker was replaced while the weather question was pending. The GitHub task completed first, reused its Flask README receipt, performed one new read on explicit refresh, and handled an unrelated greeting with one model request and no extra GitHub read. Answering the original city question resumed thread `2834f5b0635a42b5a36720ef16f00dd7` on its original Agent version. The run verified one accepted Shanghai weather receipt (sequence 3) and three model receipts across the weather task.
