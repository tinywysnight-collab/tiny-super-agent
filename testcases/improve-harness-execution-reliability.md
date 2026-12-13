# Execution reliability acceptance

## Shared setup

Use a disposable workspace with its own database and two Workers following `README.md`. Start both Workers with `AGENTOS_NATIVE_HARNESS=1`. Use an administrator named Alice and invite Bob as a second member. Configure an isolated Chat Completions fixture and a local Streamable HTTP MCP test server with read-only `lookup` and mutable `create_record`. Use only synthetic data. Start with empty provider and tool ledgers for each case. Capture the task and run IDs from the authenticated task API and thread execution log. Preserve timestamps and receipt IDs without credentials.

## ER-01 · Per-request deadlines

Scenarios — A shared session stops answering one read / A submitted write times out.

1. As Alice, ask the test Agent to read records A and B. Have the fixture model emit both lookups in one turn. For A, return HTTP 202 and never deliver the JSON-RPC result. Return record B immediately.
2. Keep the collection deadline above two minutes. Observe the failed A receipt after the 60-second RPC limit and B in declaration order. Have the model request record C next and check for a new initialization.
3. In a fresh task ask to create record D. Commit D in the fixture, leave the RPC unanswered and then request the same operation again in the same task.
4. Expect an unknown outcome and exactly one mutation. Save the tool ledger, initialization count, read durations and both execution logs.

## ER-02 · Shared quota protection

Scenarios — Two Workers share a depleted binding / Independent credentials and transient rate limits.

1. As administrator configure two independent model connections A and B. Set A to reply with HTTP 429 and a usage-limit error. Send a direct question through A on Worker 1.
2. After failure, send another question through A on Worker 2. Expect the same quota reason with no second provider request. Ask through B and expect a normal reply.
3. Restore A and retry a new question after five minutes. Check that a request reaches A. Repeat with a longer Retry-After and check that suppression lasts through that delay, bounded at 24 hours.
4. In a clean workspace return one HTTP 429 per-minute rate limit followed by success. Check bounded retry and no persistent block. Record attempt counts, errors, binding identifiers and times.

## ER-03 · Bounded partial outcome

Scenario — A parent cannot synthesize a large batch.

1. As Alice ask the Agent to compare two inventories. Have the model obtain a large catalog including a 320,000-character padding value and dispatch two independent assignments.
2. Return a supported count of 12 for the first assignment. Fail the second. Make the parent provider return a hard quota error during synthesis.
3. Reopen the thread. Confirm failed status, a short partial result with the first count, an explicit gap for the second assignment and receipt references. Check the original catalog remains in its receipt and the padding is absent from the assistant message.
4. Repeat with the source disconnected before delivery. Verify that protected excerpts are withheld. Record the message sizes, receipt IDs and reasons.

## ER-04 · Explicit synthesis recovery

Scenarios — Retry after quota recovery / Reject unsafe recovery.

1. Use ER-03 after quota recovery. Record the failed run ID, task ID, tool ledger, child count and initial model request count. Configure the fixture to answer only from saved observations.
2. In the authenticated browser console run `await fetch('/api/tasks/TASK/retry-synthesis', {method:'POST', headers:{'Content-Type':'application/json','X-Workspace-Request':'1'}, body:JSON.stringify({run_id:'RUN'})})` replacing TASK and RUN. Submit twice.
3. Confirm one accepted run, a conflict on the stale retry, at most one synthesis request without tools, the original model attribution and no new children or mutations. Any required verification is separately metered. Confirm the failed run remains visible.
4. On independent copies, repeat as Bob, after a later message, after revoking the grant and while a write is unresolved. Expect denial or safe failure without sending saved evidence to the provider.
5. On another copy stop the Worker after the summary reservation and before the response. After lease expiry start a replacement. Expect no repeated summary attempt. Record HTTP statuses, Worker identities, task states and ledger deltas.
6. In an isolated fixture, use a completed read and an unresolved write with the same model turn and call ID but different tool names. Repeat the request. Expect a conflict and no queued run. Only the corresponding business tool can confirm a write.
