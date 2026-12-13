# Stalled collection stream acceptance

## Shared setup

As workspace owner, start a disposable API and Worker using `README.md`, a fresh SQLite database, `AGENTOS_NATIVE_HARNESS=1`, loopback ports, dummy credentials and a scripted Chat Completions provider. Use the local MCP service in `tests/mcp_fixture.py` for a read-only lookup. Never use a live business service. Configure an ordinary Agent with no verification criteria and no fallback unless specified. Use a fresh task for each variant. Record provider requests and tool counters with synthetic content only.

Submit "Find the current East total and answer in one line." from New task. Return HTTP 200 with content type `text/event-stream`. Send each JSON object as a `data:` event followed by a blank line. For example, send `{"choices":[{"index":0,"delta":{"content":"DISCARD-ME"}}]}` and keep the socket open without any further bytes beyond the read timeout. For faster isolated testing shorten just the test Worker's HTTP read timeout to 0.4 seconds and hold the response for two seconds. Keep application retry, admission and tool code unchanged. Close each successful stream with a finish reason and `[DONE]` or return a complete JSON response. Open the task's execution log and inspect the corresponding `run_events`, `model_calls` and `tool_calls` rows in the disposable database.

## ST-01 Replace a stalled collection response before delivery

**Prerequisites** Owner and shared setup. Enable provider request capture in the fixture.

1. Stall the first response after the text event. Repeat with `reasoning_content` carrying the marker instead.
2. Return "East total 6." on the next request. Compare the original question, tools, accepted history and temporary budget notices.
3. Repeat with a 429 on the first request and then a success. Use 401 in a new task.

**Expected and evidence** Record a stalled first attempt, a separate retry and one final answer. No marker survives in the new request, final answer, log or assistant messages. The rate limit still retries and authentication failure remains terminal. Save attempt counts and sanitized timing.

## ST-02 Preserve prior actions on a stream retry

**Prerequisites** Owner, shared setup and a reset read-only MCP counter.

1. Return a complete lookup action and let the Agent receive the East total.
2. On the next decision stream another tool proposal, including an ID and partial function arguments. Stall before a finish reason. Repeat with syntactically complete arguments but no finish reason.
3. Inspect the replacement history. Return the final answer. In another task have the replacement request one legitimate tool call followed by a final answer.

**Expected and evidence** The original lookup and its result stay paired. The replacement contains no discarded call. Only complete, authorized actions run once each. Record the MCP ledger, platform tool IDs and final conversation.

## ST-03 Enforce admission on every replacement

**Prerequisites** Owner and shared setup. For fallback use a second local endpoint configured in the Agent version.

1. Stall on every attempt. Run once without fallback and once with a fallback returning "East total 6.". Keep test waits short enough to exercise the count limit.
2. In a separate task include usage large enough to exhaust the input limit before the stall. Inspect whether another collection request reaches either provider.
3. Run `uv run pytest tests/test_stalled_collection.py tests/test_stalled_admission.py tests/test_harness_model_policy.py tests/test_delegation_budget.py` for controlled lease, deadline, cooldown, permission, turn and shared budget variants. Use only temporary test databases.
4. Check the test cases for a compatibility downgrade on the last attempt and expiry during failure logging. Inspect the fixture request count. No additional send is allowed on the exhausted connection.

**Expected and evidence** Capture at most three sends per connection and the configured fallback only after primary exhaustion. Record the attempt numbers, connection and budget outcomes. No denied collection retry reaches a provider. The original reserved finalization limit still applies.

## ST-04 Keep terminal and noncollection decisions closed

**Prerequisites** Owner and separate disposable tasks from the shared setup.

1. Send text with a stop, length or content filter finish reason and stall before the trailing usage event. Repeat with a refusal and an invalid tool envelope.
2. End the connection without a finish reason instead of stalling. Repeat with a partial JSON body and a read timeout.
3. Run `uv run pytest tests/test_stalled_collection.py tests/test_compaction_stream.py tests/test_streaming_verification.py` to exercise cancellation, invalid fragment indexes or types, reserved finalization, structured responses including prompt-only fallback, semantic summaries and grading under controlled conditions.

**Expected and evidence** Capture the failure class and request count. No new partial stream recovery runs for these cases. No unfinished tool proposal executes. Preserve the existing stage-specific outcomes and single reserved final attempt.

## ST-05 Account for a stalled attempt without publishing its content

**Prerequisites** Owner and shared setup. Enable synthetic usage events.

1. Before the first stall send `{"choices":[],"usage":{"prompt_tokens":123,"completion_tokens":7}}`. Return a successful response reporting 40 input and 3 output tokens on the next attempt.
2. Repeat with no first usage and with output usage only. Compare request estimates with remaining input in the next request and examine the execution log.
3. Check the request IDs, failed attempt and usage rows. Confirm the incomplete receipt contributes no finished action.

**Expected and evidence** The fully reported case records 163 input and 10 output tokens once across two unique IDs. Without reported input the original estimate stays reserved. No artificial usage receipt is created for an entirely unknown first attempt. Capture sanitized balances, attempts and the final answer.
