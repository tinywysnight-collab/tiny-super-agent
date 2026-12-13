# Manual acceptance

### Controlled workspace for CE-01 through CE-07

Follow the local run instructions in `README.md` with a fresh `AGENTOS_DB` and `AGENTOS_NATIVE_HARNESS=1` on the API and three Workers. Sign in as the owner and add a second test member. In Model connections register a controlled OpenAI-compatible endpoint that can delay or reject requests, stream responses and supply usage. Enable a credentialed read-only test MCP tool serving numbered inventory items. Create a Reader with this tool and a 32,000-token model window. Use the authenticated Agent API to set any specified `harness_limits` on a new version before opening a task.

Use a fresh task for each variation. Inspect the thread execution log and the controlled endpoint's request log. For internal accounting use a read-only view of the disposable database and match `run_events` to `model_calls` by run and request ID. Capture identifiers, counts, timings and sanitized reasons. Exclude credentials, private evidence and reasoning. The controlled tests in `tests/test_native_history.py`, `tests/test_native_compaction_limits.py`, `tests/test_shared_evidence.py` and `tests/test_delegation_budget.py` provide reproducible inputs for the corresponding cases.

## CE-01 · A large recent exchange and a failed summary

1. As owner ask the Reader to compare four editions of inventory item 17. Script four successive pairs of tool results with unique IDs and enough data for the history to cross the summary threshold. Use separate 17,500-character records and repeat with larger reads from a saved result if offload keeps the request below the trigger. Return an incomplete summary containing “Wrong limit” with finish reason `length`.
2. Inspect the next request and the execution log. Open the stored receipt and request the missing window. Repeat with a 128,000-token profile and compare summary limits.
3. Repeat with an oversized user message that has no saved source.

Expect a degradation event for the failed summary, no “Wrong limit” in history, paired call IDs, accessible original records and a bounded request. The unsaved overflow must stop before reaching the provider. Record each profile, request size, source reference and stop reason.

## CE-02 · A sibling needs the same observation

1. As owner ask the Reader to split an inventory comparison into two isolated contexts. Script the first to read item 17 and await its successful read receipt. Have the second call `read_shared_evidence` with no arguments and then request the first 80 characters by receipt ID.
2. Change the live value and issue a fresh MCP read. Confirm the new value and the earlier snapshot are distinct.
3. Replace the credential, then request the old ID again. Try from an unrelated batch, as the other member and with a synthetic write receipt ID from the isolated fixture. Issue no actual write.

Expect the saved window without another remote call, a fresh observation on explicit live read and no disclosure on any denied lookup. Record tool counts, receipt IDs and denial results.

## CE-03 · Competing children approach the collection boundary

1. Configure the owner Agent with a 100,000 input limit and a 32,000-token connection. Script a parent dispatch with 55,000 cumulative reported input across several calls. Request two child comparisons in one batch.
2. Hold two competing collection requests of about 15,000 estimated tokens each. Inspect provider arrivals before releasing the accepted request. Omit its usage. Replace that Worker after the lease expires.
3. Let the parent synthesize a concise answer. Inspect attempt IDs, budget stop events, reserved input and actual model receipts. Repeat with a configured specialist and with a new independent message.

Expect at most one of the competing collection requests to pass admission. Missing input stays unreported in billing. Remaining capacity is available for final delivery and required checks within their limits. The replacement sees the same consumption and the new independent message receives its own budget.

## CE-04 · A summary progresses beyond the previous timeout

As owner use the Reader and tool sequence from CE-01 with at least 150 seconds left for collection.

1. Inspect the outgoing summary request. Confirm the active model, enabled streaming and absence of tools. Reply with a reasoning increment at 10 seconds and a content increment every 20 seconds through 90 seconds. Return the final content, a normal stop and usage at 100 seconds. Use “Item 17 checked” as the assembled content.
2. Inspect the next collection request and the summary receipt. Repeat with a single immediate complete JSON reply from the same endpoint. Repeat again with an incomplete stream that closes after the first content increment.
3. On a fresh connection, return an explicit unsupported-stream error on the first ordinary request and allow the plain JSON retry. Delay the JSON summary for 40 seconds without sending any bytes. Confirm this known non-streaming connection still accepts the complete response within the total limit.
4. Force a switch to the authorized 32,000-token fallback from a 128,000-token primary before reduction, then repeat the complete response. Inspect the actual model for both summary and collection.

Expect one summary request per reduction and one accepted summary for each complete response. The next collection contains the assembled content, source references and the latest paired exchanges. The interrupted reply must degrade without reusing partial text. Record model IDs, timings, request counts, `compaction_semantic` and `compaction_degraded` events and usage.

## CE-05 · A summary waits, stalls or reaches its overall deadline

As owner use fresh copies of the CE-04 task. Give the test model no tools during reduction. Keep the Worker lease active.

1. Send only heartbeat comments, role-only events and empty increments every five seconds. Observe when the Worker closes the request.
2. Send “Partial” at five seconds, then only heartbeats and usage events for 35 seconds. Inspect subsequent collection for the partial text.
3. Send genuine content every ten seconds for over 120 seconds without a stop. Repeat with `harness_limits.collection_seconds` set to 20 on a new Reader and immediate scripted tool responses. Keep the summary stream progressing until collection expires.
4. Return valid ordinary answers after each reduction. Inspect retained references and the finalization request if collection has closed.

Expect a first-output timeout near 30 seconds, a stall near 30 seconds after the last increment, and a total timeout near 120 seconds or sooner at the collection deadline. No progress timer extends the absolute limit. Expect no duplicate summary attempt or partial text in the answer history. Use the worker-level deadline cases in `tests/test_compaction_stream.py` to exercise expiry during admission and outer cancellation. A known unsent request should never reach the provider or hold input. Record elapsed time, failure stage, deterministic fallback, preserved references and any finalization reason.

## CE-06 · A summary would leave too little room for collection

As owner use the CE-03 dispatch and one paused sibling. Use the exact boundary inputs from `tests/test_delegation_budget.py` to reproduce the one-token difference independently of provider tokenization.

1. Leave 20,000 tokens of child collection capacity after the 55,000-token dispatch. Trigger a 5,000-token summary with a next collection estimate of 15,001. Inspect the provider arrival count, budget event and retained references.
2. In a fresh copy reduce the next estimate to 15,000. Hold the admitted summary response, release the sibling for a 15,000-token collection request, then complete the summary with 5,000 reported input. Inspect admission of the original child's next request.
3. Repeat the two boundary checks in a standalone Reader with 80,000 input tokens consumed against a 100,000 limit.

Expect no summary call or reservation above the boundary. At equality only 5,000 tokens enter the ledger for the summary. The sibling can use the remaining 15,000 and the original child must check its next request again. Record both estimates, ceiling, admission decisions, provider count and actual usage. Check the final answer still has access to its own reserved stage. Switch between English and Simplified Chinese in the account menu. Confirm that the execution log explains the budget skip in both languages and remains on the same thread.

## CE-07 · A rejected attempt and an uncertain failure have different costs

As owner use the CE-03 batch with fresh copies for each scripted response. Include a verification check by supplying “Cite the item number” as task criteria.

1. Return HTTP 429 before any model output. Inspect the request, failure and accounting events. Let normal recovery proceed. Repeat for a summary and for a grader request in fresh tasks.
2. Repeat with HTTP 503, a read timeout, a broken stream after content and a successful reply missing usage. Compare the next admission decision and billing records.
3. Return a summary with a stop and a usage frame reporting 77 input and 8 output tokens, then stream only heartbeats until the stall timeout. Check for one usage receipt, no accepted summary and a preserved source reference. Repeat with a 429 containing generated choices and confirm its estimate remains reserved.
4. Use the isolated ledger cases in `tests/test_delegation_budget.py` to replay one confirmed rejection twice, reuse its request ID on a different run, reconcile a matching request with 777 reported input tokens and inspect a historical failure without a trusted rejection flag.

Expect only the proven unreceipted rejection to release its estimate. Every attempt remains visible and retry limits still apply. Uncertain failures and unknown usage retain estimates. The sibling remains charged independently and 777 replaces the matching estimate once. Record request IDs, admission totals, audit counts and provider-reported usage separately.

## CE-08 · Matched review of PR #2

This integrated case covers the summary progress, timeout, admission and failed-attempt scenarios using an authorized review workflow. Use a separate pilot workspace with the original owner's read-only MCP access and the same two reviewer versions, verifier, instructions, criteria and model bindings as batch `ee8d4a0a97bb44e1933c58208517e6d1`. Retain the original results. Start the native API and five Workers against the same pilot database. Never post findings to the remote repository.

1. Inspect the original MCP receipts for `tinywysnight-collab/tiny-super-agent` PR #2. Record base `f534ad150625d1a576760d288f8f048d8c86a26c`, head `3a69d49d5feb43b7289bc3b6a0a857e2676844a8` and the original 101 changed files. Verify the workflow allowance remains 1,500,000 input tokens.
2. In Workflows submit the original request and ordered participant settings once, or replay the same authenticated review payload with a fresh request ID as described in `README.md`. Inspect the resulting thread IDs and MCP receipts. Record any revision mismatch, provider switch, rate limit or missing source.
3. For both batches match accepted semantic summaries to attempted summary request IDs. Record skips separately, including their reasons. Compare actual input and estimated reservations separately. Count `revision` requests per node and inspect `answer_verification` outcomes. A grader call alone does not count as a revision.
4. Count distinct changed files for which the model received source content at the matched revision. Map recorded line ranges through file aliases and header offsets. Include inline patches only when the tool call ID was carried by a receipted model request. Separate patch excerpts, complete head files, previews, metadata-only results and unavailable windows. Deduplicate across nodes. Show the denominator and any limits of the evidence.
5. Compare distinct findings against independently inspected source at the same revisions. Check cited lines, relevant callers and contradictory evidence. Classify each as supported, refuted or unresolved. Record counts, supporting receipt references and remaining unknowns separately from grader verdicts.
6. If the repeat has no summary attempts, record its success rate as unavailable. For a separate diagnostic with sufficient remaining input and original read access, recover the first seven and six complete assistant exchanges from the original Reviewer 1 and Reviewer 2 checkpoints. Use the message writes in checkpoint and task order through the last paired tool result before the next assistant turn. Keep the original run data read-only. Confirm the original request estimates of 42,417 and 37,809, the same acting member, enabled read tools, current grant revisions and effective model revision. In a temporary copy run each input once through the native metered summarizer, without tools. Stop if access, revision, estimated input or remaining budget fails the check. Record time to first output, total elapsed time, output length, provider usage and acceptance separately from the matched workflow. Keep the combined input accounting within the original 1,500,000 allowance.

Expect a comparable observation only where revisions and evidence match. Record completion, timeout and budget outcomes even if the review fails or requires finalization. Mark unobserved behavior and missing denominators explicitly. Keep credentials and source bodies out of the comparison.
