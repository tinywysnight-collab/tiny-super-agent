# Adaptive native grading acceptance

## Isolated setup

Use the owner account in a disposable workspace. Follow `README.md` for the API and Worker. Set a fresh absolute `AGENTOS_DB`, `AGENTOS_NATIVE_HARNESS=1`, a dummy `AGENTOS_MODEL_KEY` and an `AGENTOS_MODEL_URL` for a local scripted Chat Completions provider on both processes. Use free ports and local fixtures only. Follow the fixture setup in `testcases/use-native-grader-filesystem.md` for the read-only lookup and structured verdict. Use unique ids for every tool call and request. Log sanitized request counts, tool names, usage and results. Never record credentials or private reasoning.

As owner send `POST /api/tasks` with `X-Workspace-Request: 1` and body `{"agent_id":"<test agent>","text":"Compare East and West totals.","request_id":"gb-01","verification_criteria":"Use corrected totals."}`. Supply distinct record numbers on each main lookup. Return "East total 3", "West total 5", "West revised to 6" on separate lines. For large evidence put 160,000 filler characters after the final record. Return "East total 3." and "West total 6." as the final answer. Model one successful final answer plus N minus one successful tool responses for N turns. Each grader response reports 20 input and 5 output tokens. Use the last observed receipt number for RN in `/evidence/RN/1.txt`.

## GB-01 Count effective main Agent turns

**Prerequisites** The owner has the isolated provider and task above.

1. Send six single lookup decisions and a seventh decision with two lookups together, then return the answer.
2. Inspect the first grader request and the task execution log. Compare the number of root responses with the count of individual tool calls.
3. Run `uv run pytest tests/test_native_parallel_children.py tests/test_grader_budget.py` to exercise parallel children, fallback, failed or incomplete responses and non-Agent stages in temporary databases.

**Expected and evidence** Record eight effective turns and at most five grader requests. A parallel decision counts once. Child work, failures, verification, compaction and corrections add no turns.

## GB-02 Scale the inspection allowance and stop early

**Prerequisites** Use separate owner tasks with unique request IDs and at least one authorized receipt.

1. Use 3, 8, 17 and 24 main turns. Have the grader issue one `read_file` with offset 0 and limit 3 in each of 3, 4, 8 and 12 successive responses respectively. Submit a passing verdict next.
2. On another 17-turn task submit the verdict right after the first successful read. Repeat with a file request on the ninth response instead of a verdict.
3. Run `uv run pytest tests/test_grader_budget.py` for the 50-turn upper boundary and inspect the provider ledger.

**Expected and evidence** Capture totals of 4, 5, 9 and 13 requests, with only GraderResponse available on the last one. The early verdict uses two requests. The invalid final file request remains unverified with no tenth send. Record usage and actual reads separately.

## GB-03 Keep the frozen allowance across recovery and recheck

**Prerequisites** Use a disposable owner task and a local provider that can pause a response. Run one Worker at a time.

1. Start a 17-turn task. Pause the eighth grader response after admission. Stop only the isolated Worker, let its lease expire, then start a replacement on the same database. Examine the next provider request.
2. On a second task with the same number of turns return an incorrect draft, inspect evidence and give a negative grade. Supply the corrected draft to the tool-free revision request. Inspect the fresh grader input, read again and pass.
3. Run `uv run pytest tests/test_grader_budget.py tests/test_lookup_retry_limits.py tests/test_delegation_budget.py` for seeded reservations, legacy candidates, revoked authorization, deadline and budget interruptions. Check the execution log for prior attempts.

**Expected and evidence** The replacement has only the ninth verdict slot and cannot reuse unconfirmed reads. The recheck has a fresh nine-request ceiling and independent evidence. Record the single revision, all metered attempts and any earlier denial. Old frozen candidates keep four sends.

## GB-04 Continue inspecting after sixteen native file operations

**Prerequisites** Use the owner setup with one large lookup source.

1. Return sixteen `ls` calls for `/evidence/` in a single grader response with unique IDs.
2. In the next response request a three-line read on the observed source. Inspect the result and grade.
3. Compare the execution log with the external business tool ledger.

**Expected and evidence** Capture seventeen native operations in two steps, one checked source, one business lookup and three grader sends. Only the read provides source credit.

## GB-05 Reject an oversized single batch before dispatch

**Prerequisites** Use another owner task with the large source and no answer citation.

1. Submit seventeen `ls` calls in a single response with different IDs.
2. Inspect the task result, the file operation counts and the provider log.

**Expected and evidence** The evaluation remains unverified. Record one billed grader send, zero local file calls, zero checked receipts and no second business lookup.
