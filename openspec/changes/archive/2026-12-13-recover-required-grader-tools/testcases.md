# Required lookup recovery acceptance

## Isolated setup

As a workspace owner, follow `README.md` to initialize a fresh database. Set the same absolute `AGENTOS_DB`, `AGENTOS_NATIVE_HARNESS=1`, a dummy `AGENTOS_MODEL_KEY` and `AGENTOS_MODEL_URL` pointing at a local scripted Chat Completions provider for the API and Worker. Use an unused port for `uv run agentos serve --port 5184` and run `uv run agentos worker` separately. Never interrupt an active workspace. Connect a local read-only MCP fixture and publish an Agent with just its lookup tool.

Use the synthetic observation in `tests/test_evidence_repair.py` containing East total 3, a West region total 5, its correction to 6 and 160,000 padding characters. Follow the lookup and verdict payload examples in `tests/test_large_answer_verification.py` and `tests/test_native_revision.py`. Give each call a fresh ID. Include the Task criterion in verdicts. A missing call means an assistant message with a normal stop, text "Synthetic omitted lookup" and no tool calls. Report 20 input and 5 output tokens per simulated verification request.

For each run, sign in, submit an authenticated `POST /api/tasks` with `X-Workspace-Request: 1` and body `{"agent_id":"<fixture agent>","text":"Compare East and West totals.","request_id":"rc-01-a","verification_criteria":"Use the corrected totals."}` using a fresh request ID. Have the Agent invoke the fixture once and produce "East total 3." and "West total 6." in separate paragraphs. Open the thread and execution log. Record only synthetic counts, classifications, task status and redacted screenshots.

## RC-01 Recover a missing initial lookup

**Role and prerequisites** Owner with the isolated setup and a large observation.

1. Respond to the first mandatory tool request with the missing call.
2. Confirm the next request still requires only the local lookup. Return section 1 term `East total` and section 2 term `West revised`. Return a passing verdict when offered.
3. Repeat once without the omission, then once with a streamed omission using `tests/test_streaming_verification.py`.

**Expected and evidence** Three physical verification requests with the omission, two without. Record 75 or 50 verification tokens respectively, one external read, one real search and a verified answer. The retry contains a reminder and excludes the discarded text.

## RC-02 Recover a missing follow-up lookup

**Role and prerequisites** Owner with RC-01 setup.

1. For the first lookup use `East total` and `absent region` for sections 1 and 2. Observe one missing check.
2. Send the missing call for the follow-up. Check the next payload includes the identical first lookup and exact result. Replace only the missing term with `West revised`.
3. Return a passing verdict after both tool results arrive. Repeat with the omission in the first step instead.

**Expected and evidence** Each run records four physical verification requests, 100 verification tokens, two searches and one external read. Confirm the first hit survives and a verdict can follow only the complete replacement.

## RC-03 Restrict recovery to an omitted call

**Role and prerequisites** Owner with RC-01 setup and control of provider responses.

1. In separate tasks, replace the first lookup with a premature verdict, mixed calls, malformed arguments, a refusal, truncated output and a disconnected stream.
2. Repeat with a valid search using two absent terms. Then use a small uncited observation enabling a direct verdict and return that verdict.

**Expected and evidence** Record request counts and final status. No omission retry occurs. Incomplete cases retain the original answer unverified. The direct verdict path remains available. A query with no matches earns no extra attempt.

## RC-04 Guard the round limit across steps and replacement

**Role and prerequisites** Owner and Worker operator with disposable storage and the RC-02 setup.

1. Return omissions twice in succession. Repeat with an initial omission, a partial hit on retry and another omission during follow-up.
2. In separate runs pause before releasing the first missing response. Disable the fixture tool, exhaust the remaining task input allowance with reported usage, or let the run deadline expire. Resume and inspect admission.
3. Stop only the disposable Worker after the retry reservation and before its reply. Wait for the lease to expire and start a replacement on the same database.
4. In a fresh run allow a recovered lookup and a verdict requiring correction. Supply a corrected draft and request a fresh lookup on recheck. Omit that lookup once and then supply complete evidence and a passing verdict.

**Expected and evidence** Record request IDs per round, authorization state, usage and status. No round spends two extra requests. Blocked attempts and unresolved omissions cannot yield a pass or trigger a correction. Replacement retains reservations. Only the separately authorized recheck gets fresh evidence state and its own allowance.

## RC-05 Inspect the omission and the next attempt

**Role and prerequisites** Member with access to the RC-01 to RC-04 threads and an older thread without the new fields.

1. Open the execution log for a recovered and a failed run. Inspect the request, response and final verification details.
2. Switch from English to Simplified Chinese, then reopen the older thread. Compare the log with the synthetic provider counters.
3. Inspect event JSON for generated text, unknown tool names, arguments, source contents and reasoning markers.

**Expected and evidence** Save redacted labels and counts. Both languages distinguish initial and follow-up phases, the missing call, a retry if sent and the response category. The older thread remains readable. No private payload appears in the new diagnostics.
