# Native Grader recovery acceptance

## Shared setup

Use the workspace owner in a disposable instance. Follow `README.md`, `testcases/use-native-grader-filesystem.md` and `testcases/share-agent-context-guidance.md` for a fresh temporary SQLite database, API, native Worker, owner login, local scripted Chat Completions endpoint and one read-only MCP lookup. Use the same absolute `AGENTOS_DB` and `AGENTOS_NATIVE_HARNESS=1` for API and Worker. Use dummy keys, a 32,000-token model window, no fallback and no live business services.

Submit `POST /api/tasks` with `X-Workspace-Request: 1` and `{"agent_id":"<fixture agent>","text":"Compare East and West totals.","request_id":"gr-01","verification_criteria":"Use the latest totals."}`. Change the request ID for every variant. Return one lookup with "East total 3", "West total 5" and "West revised to 6" on separate lines followed by 160,000 filler characters. Have the main Agent provide "East total 3. West total 6." after that lookup. With two main turns the grading ceiling is four sends. Use native tool schemas and unique call IDs unless the case specifies otherwise. A correct read uses `read_file` on `/evidence/RN/1.txt` with offset 0 and limit 3, replacing N with the observed receipt. A final grade uses `GraderResponse` including Task as in `tests/test_native_revision.py`. Record request IDs, sanitized counters, status and screenshots of synthetic data only.

## GR-01 Explain a rejected action in the execution log

**Prerequisites** Owner, baseline fixture and the workspace language selector.

1. Return two file calls in one response, a valid listing and a grep with an object instead of a string pattern. Include the synthetic string "PRIVATE-GR" in the invalid argument and model text.
2. Return a correct read on the following request and a passing grade. Open the thread and expand Execution log.
3. Inspect the rejection and later request, switch from English to Simplified Chinese, refresh and inspect again. Check a historical event without diagnostics.

**Expected and evidence** Both languages identify bad arguments, two proposed calls and position two. The actual corrective request is identifiable separately from answer revision. Neither original call ran. Record the visible labels and check that the rejected string, raw arguments and model reasoning are absent from diagnostics. Historical activity still renders.

## GR-02 Preserve integrity failures and refusals

**Prerequisites** Owner and separate disposable tasks, including an isolated test grant that can be revoked.

1. Return a duplicated ID, an unknown write tool, or a verdict mixed with a read in separate tasks. Include one invalid argument alongside a forbidden tool to test the entire batch.
2. Repeat with refusal, incomplete stream, malformed call envelope and length truncation. Return a complete JSON message with invalid file arguments and either omit `finish_reason` or set it to null. Inspect recorded usage and any provider retries.
3. On another task revoke the lookup permission after issuing the first invalid read and before sending the corrected request.

**Expected and evidence** Record zero dispatches from every rejected batch, one original business lookup and no special recovery for terminal failures. Capture the safe category or transport outcome. Revocation blocks further delivery and verification.

## GR-03 Correct an omitted action or bad argument

**Prerequisites** Owner and local provider supporting complete JSON and streamed replies.

1. Return a normal stop containing only text instead of an action. Repeat with `read_file` missing its required path. Include a known synthetic marker in the rejected text.
2. Inspect the replacement request. Return the correct read, then a complete verdict. Repeat with a valid listing before the bad call and compare the retained exchange.
3. Repeat with a second invalid response, and separately with an immediate positive verdict where no evidence body was read. Try a normal empty grep followed by a read as a control.

**Expected and evidence** Record three requests for recovery from the first decision. The tail contains a brief correction only once and no rejected text. The earlier valid call and result remain paired. Only a delivered body supports a pass. A second error ends the check and an ordinary miss leaves the next action to the model. Every physical send is charged once.

## GR-04 Keep physical limits and verdict-only closure

**Prerequisites** Owner and the four-slot fixture with controllable token usage and response delays.

1. Return a correct read, a listing and then an omitted action. Inspect the fourth request and grade. Repeat with an attempted file call on that last request.
2. Repeat with critical context pressure using an 82,000-character synthetic reasoning block on the first read. Attempt a file call during the early verdict-only decision.
3. On separate runs exhaust input on the rejected response, expire the deadline or remove access. Run `uv run pytest tests/test_grader_call_recovery.py tests/test_lookup_retry_limits.py tests/test_context_guidance.py` for deterministic deadline, shared input and cooldown checks.

**Expected and evidence** Capture only the verdict schema at closure, no fifth request, no unauthorized dispatch and no new reservation for denied work. Usage, granted steps and checked references match admitted sends.

## GR-05 Preserve the correction allowance across retries and recovery

**Prerequisites** Owner, one isolated Worker at a time and a provider that can hold a request.

1. Return incorrect known-tool arguments. After the corrective request arrives, stop only the isolated Worker before returning any response. Wait for lease expiry and start a replacement against the same database.
2. Return another invalid inspection. Repeat with a valid read and grade on recovery instead. Compare physical request counts and remaining input.
3. Run `uv run pytest tests/test_grader_call_recovery.py tests/test_native_revision.py` to exercise interruption before reservation, a native coverage retry and a permitted revised draft in separate temporary workspaces.

**Expected and evidence** The interrupted reservation stays charged. A replacement does not grant another correction in the same round. An unsent pending correction can still be reserved once. Native coverage retries share the allowance. A revised draft gets a fresh independent round with no evidence carried over. Record attempt IDs, round numbers and final verdict.

## GR-06 Reject a batch beyond the inspection limit

**Prerequisites** Owner and the large source fixture.

1. Ask for seventeen `ls` operations on `/evidence/` in one response with unique IDs. Compare the proposed and executed counts.
2. In another task return sixteen legitimate operations in one response, then one correct read and the grade.

**Expected and evidence** Record a distinct size rejection for seventeen proposals, zero executions, no corrective send and no evidence credit from that batch. Sixteen legitimate operations do not prevent subsequent reads. Record the number of checked receipts.
