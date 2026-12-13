# Verification report for retry-stalled-model-streams

Verified on 2026-12-13. Archive remains on hold for owner testing.

| Dimension | Result |
| --- | --- |
| Completeness | Four tasks and all eight scenarios of one modified requirement covered by five manual cases and deterministic tests |
| Correctness | The initial one-send failure was reproduced with text, reasoning and tool fragments. Recovery now replaces only a private, unfinished decision. Accounting, permission and exhaustion checks passed. |
| Coherence | The installed Deep Agents graph still receives only completed messages. The existing transport in the LangChain chat model remains the single retry owner. No new provider client, graph, tool policy, dependency or schema was introduced. |

## Retry a recoverable model call

- **ST-01 Replace a stalled collection response before delivery** passed. The isolated provider held the stream open after a text or reasoning fragment. Each run recorded a stalled first attempt and a successful second send. No discarded marker appeared in history, the task, diagnostics or checkpoints. **A rate-limited call is retried** passed with HTTP 429 followed by success. **An authentication failure is not retried** passed with a single HTTP 401. See `src/agentos/model_stream.py:83-199`, `src/agentos/model_recovery.py:19-74`, `tests/test_stalled_collection.py:70` and `tests/test_harness_model_policy.py`.
- **ST-02 Preserve prior actions on a stream retry** passed. A completed MCP lookup and result remained paired on replay. Neither incomplete arguments nor a complete tool proposal lacking a finish signal caused a dispatch. The variant with another valid decision executed only the initial and fresh authorized calls. The local filesystem regression likewise observed a single write and a single read. See `src/agentos/deep_model.py:527-782` and `tests/test_stalled_collection.py:104`.
- **ST-03 Enforce admission on every replacement** passed. With short fixture stalls the primary exhausted three sends. With a configured fallback the fourth physical send succeeded as attempt one on that connection. With 4,999,998 input tokens already reported against 5,000,000, the Worker refused the replacement and recorded `review_input_budget`. No fallback or extra tool ran. Deterministic cases also denied a retry on lost lease, revoked access, cooldown, shared input, turn and deadline limits, unknown input reservations and insufficient balance at fallback. Regression tests verified the retry window again at admission and prevented compatibility retries beyond the attempt ceiling. See `src/agentos/batch_budget.py:114-188`, `src/agentos/deep_model.py:649-758`, `tests/test_stalled_admission.py` and `tests/test_stalled_collection.py:123-155`.
- **ST-04 Keep terminal and noncollection decisions closed** passed. Refusal, content filtering, truncation, a stop signal awaiting usage, malformed tool calls, a partial nonstreaming JSON body and premature EOF never gained partial timeout retries. The reserved summary stalled once with no further send. Controlled tests included cancellation, invalid fragment types and indexes, structured output including a prompt-only downgrade, compaction and verification. See `tests/test_stalled_collection.py:158-218`, `tests/test_compaction_stream.py` and `tests/test_streaming_verification.py`.
- **ST-05 Account for a stalled attempt without publishing its content** and **A retried call counts its usage once** passed. Two distinct attempts reported 123 input and 7 output, then 40 input and 3 output. The ledger charged 163 input and 10 output, with cache hits included in input. Output-only and unknown first usage retained the first estimate. Only reported usage generated model receipts. The replacement carried the failed ID in `retry_for`, and the partial receipt had no action. See `src/agentos/model_stream.py:19-39`, `src/agentos/batch_budget.py:48-70` and `tests/test_stalled_collection.py:70-101`.

## Checks and limits

- The [manual casebook](testcases.md) ran across 28 isolated service variants. The fixture used Chrome, New task, Execution log, fresh SQLite data, an API and Worker, local scripted model endpoints and a read-only MCP service. Only the test client's read timeout was shortened to 0.4 seconds. The deterministic cases covered conditions requiring precise fault injection. No manual case was skipped.
- `openspec validate retry-stalled-model-streams --strict`, `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/` and `uv build` passed. Static typing covered 50 source files.
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` passed with 1,004 tests and 93% coverage. The two targeted test modules passed 38 cases.
- An independent `uv run python tests/acceptance.py` check on an unused loopback port with a fresh database recorded a real `glm-5.4` READY response with 4,479 input tokens, 3 output tokens and no tool calls. This smoke check tested connectivity and receipts. Stream failures were exercised with controlled providers. The original live run did not preserve its partial content, so its exact provider frames cannot be replayed.
- No active project Worker was restarted for this change. Production timeout settings were unchanged. No live PR task ran during this verification.

## Archive verification on 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | 4/4 tasks, 1 requirements and 8 scenarios reviewed. OpenSpec strict validation passed. |
| Correctness | Pass | ST-01 through ST-05 reviewed against the current code, controlled regressions and applicable prior records. |
| Coherence | Pass | Replacement attempts preserve stream, reservation, lease and budget controls. |

Implementation inspected in `src/agentos/deep_model.py`, `src/agentos/model_recovery.py`. Regression coverage includes `tests/test_stalled_admission.py`, `tests/test_stalled_collection.py`.

At revision `153dcb3`, locked dependency sync, Ruff, strict mypy and package build passed. The complete suite passed 1,240 tests with 94% coverage. All 121 cases in `tests/acceptance_ui.py` passed. Isolated `tests/acceptance.py` ran on port 62527 with a fresh API, Worker and database. One real glm-5.4 receipt recorded 4,484 input tokens, 3 output tokens and zero tool calls.

The manual casebook was checked against the current implementation. The checks above were automated. The original manual journeys were not individually repeated during this pass. Earlier measurements remain historical. No blocking implementation findings for archive. This decision does not authorize production promotion.
