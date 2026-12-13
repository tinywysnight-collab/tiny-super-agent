# Streaming revision acceptance

## Shared setup

As owner start a disposable workspace using `README.md`, a fresh temporary SQLite database and separate API and Worker processes with the same `AGENTOS_DB` and `AGENTOS_NATIVE_HARNESS=1`. Use a local scripted Chat Completions endpoint, dummy credentials and an ordinary General Agent. Do not enable any live integration. For access tests only, use the local read-only lookup in `tests/mcp_fixture.py`.

Send `POST /api/tasks` with authenticated header `X-Workspace-Request: 1` and body `{"agent_id":"general","request_id":"rv-01","text":"The limit is seven. Return JSON.","verification_criteria":"Use a numeric limit field."}`. Use a new request ID for every variant. Return `{"limit":8}` as the initial answer. Use the failing native grade from `tests/test_native_revision.py` with the Task criterion, then return a correction of `{"limit":7}` and a passing grade with unchanged criterion names. Keep scripted request captures in memory. Inspect the conversation, Execution log, `run_events`, `model_calls` and tool counters. Save only synthetic, sanitized results.

For SSE use `text/event-stream` and `data:` events separated by blank lines, as in `tests/test_streaming_verification.py`. For short tests change only the isolated Worker's verification first-output, stall and total seconds to 0.5, 0.5 and 3. Restore normal settings after testing. Send the other stages promptly and keep the lease active unless explicitly instructed.

## RV-01 Stream a revision and recheck only its completed answer

**Prerequisites** Owner and shared setup.

1. Stream a reasoning marker, the two text fragments `{"limit":` and `7}`, a stop marker, usage and `[DONE]`. Inspect the provider request and conversation before the last fragment.
2. Return a passing recheck. Repeat with a second failing grade. Compare the visible answer, frozen criteria and number of rounds.
3. Return complete JSON for the revision. In another task negotiate JSON-only mode during collection using HTTP 400 with "stream not supported" before a valid JSON reply. Repeat with an initial passing grade.

**Expected and evidence** Capture the stage sequence, mode and verdict. Only streaming mode requests streamed usage. No revision has tools. Only complete text reaches round two. The accepted answer is seven only after a pass. A failed second grade preserves eight with no further rewrite. An initial pass skips revision.

## RV-02 Replace one timed-out revision attempt

**Prerequisites** Owner and the short-deadline fixture.

1. Send only heartbeat comments beyond the first-output deadline on the first revision. Return a complete correction on the replacement and pass its recheck.
2. Repeat with a private partial text or reasoning fragment followed by a stall. Compare the two revision inputs, disclosure and request IDs.
3. Stall twice. Count revision, grading, main and tool requests. Run `uv run pytest tests/test_streaming_revision.py` to check both socket and application deadlines.

**Expected and evidence** Only the same revision is retried. Attempt two references the first failure. A successful correction enters one fresh grading round. Two timeouts preserve eight with an unverified result and no further grading. No discarded fragment is visible in the task, history or log.

## RV-03 Keep terminal revision failures closed

**Prerequisites** Owner and separate short-deadline tasks.

1. Stall after a stop signal, a refusal, a tool fragment or a length signal. Also close an incomplete SSE response without a finish signal and stall after partial nonstreaming JSON.
2. Stream meaningful fragments often enough to avoid the idle timeout but beyond the total time bound. Test cancellation separately with `uv run pytest tests/test_streaming_revision.py tests/test_model_stream_progress.py`.
3. Check that no rejected action executed and the draft remains intact.

**Expected and evidence** Save stage, safe failure reason, timing and attempt count. No timeout replacement follows these failures. No tool runs, no unapproved revision reaches round two and no partial draft is published.

## RV-04 Meter each revision attempt under current admission

**Prerequisites** Owner, usage-capable fixture and an isolated test grant.

1. Send a partial text event and usage reporting 123 input and 7 output tokens before the idle deadline. Let the second revision finish with 40 input and 3 output. Inspect both request IDs, reported usage and grading counts.
2. Repeat with no usage and output-only usage on the stalled response. Compare estimates and receipts.
3. Exhaust the input allowance on the failed send. Use `uv run pytest tests/test_revision_admission.py` for deterministic shared allowance, turn, deadline, cooldown, lease, changed model binding and changed evidence conditions.
4. In a separate disposable workspace give the Agent the test lookup and have it read the limit once before drafting. In a debugger pause only the isolated Worker at the start of `JudgeTransport.reserve` in `src/agentos/answer_verification.py` when `self.revision_retry_for` is set. Disconnect the test member's MCP account in another session before the Worker enters its write transaction. Resume within the lease. The `concurrent_access` variant in `tests/test_revision_admission.py` reproduces the same ordering without a debugger.

**Expected and evidence** Known revision usage totals 163 input and 10 output tokens. Unknown input keeps the estimate. Do not count either revision as a grading request. No denial may issue an extra reservation. After revocation expect `source_unavailable`, with only the original lookup and no replacement. Keep sensitive feedback and model reasoning out of diagnostics.

## RV-05 Preserve the revision boundary across Worker replacement

**Prerequisites** Owner, isolated Worker processes and a fixture that can hold a response.

1. Wait for a revision reservation, stop the isolated Worker before it receives a response, and wait for its lease to expire. Start a replacement against the same database.
2. Repeat with an interrupted replacement send. Compare original and final text, outstanding estimates, grading and revision counts.
3. Run `uv run pytest tests/test_native_revision.py tests/test_revision_admission.py` for committed-answer recovery and protected tasks.

**Expected and evidence** No new Worker replays either send or reopens the grading round. The original draft remains when no revision passed. An already committed passing result survives recovery. Protected tasks never grant a revision. Record Worker replacement, request IDs, final status and usage.
