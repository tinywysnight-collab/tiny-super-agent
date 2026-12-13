# Native stream and grading diagnostics acceptance

## Shared setup

As the owner of a disposable workspace, follow `README.md` to run the API and Worker with the same fresh SQLite file, native harness enabled, a local scripted Chat Completions provider and dummy credentials. Use an ordinary General Agent without business tools. Never change the running workspace's clocks. For fast variants use only an isolated Worker with first and idle timers shortened to 0.5 and 1 second, or use deterministic clock tests. Retain normal settings for the long-stream case.

Use the task UI or send authenticated `POST /api/tasks` with `X-Workspace-Request: 1` and `{"agent_id":"general","request_id":"sg-01","text":"The limit is seven. Return JSON.","verification_criteria":"Use a numeric limit field."}`. Change the request ID for each variant. Follow `tests/test_native_revision.py` for scripted native criteria including Task. Return the draft `{"limit":8}`, a grade requesting correction with a failed Contradiction gap beginning `[conflict] Correct the number.`, a revision `{"limit":7}` and a passing grade. Stream SSE events as in `tests/test_streaming_verification.py`. Inspect the thread, Execution log, model receipts and run events. Retain only safe metrics.

## SG-01 Continue a progressing response beyond five minutes

**Prerequisites** Owner, normal timers and at least 350 seconds remaining at revision start.

1. Start the shared task. Send a reasoning fragment within five seconds of the revision request. Continue emitting meaningful text or reasoning every 15 seconds for at least 305 seconds.
2. Finish the seven response with stop, usage and DONE, then pass the recheck. Inspect the answer before and after recheck.
3. Use the focused stream tests to check equivalent long grader behavior and ordinary main Agent streaming.

**Expected and evidence** Record duration, configured timers, four physical requests and the final verdict. The stream survives 300 seconds, no partial correction appears, and only the passing recheck replaces eight with seven. No business tool runs.

## SG-02 Stop a silent stream or an expired task

**Prerequisites** Owner and fast timers, with fresh IDs.

1. Return only heartbeat comments on the first revision, then a valid replacement. Repeat with partial private text followed by a stall. Repeat again with both attempts stalled.
2. In a separate isolated task shorten the remaining outer deadline to below the idle limit. Stream meaningful fragments and an early usage receipt until that deadline expires.
3. Run `uv run pytest tests/test_streaming_verification.py tests/test_streaming_revision.py tests/test_revision_admission.py tests/test_stalled_collection.py` to check cancellation, socket failures, terminal markers, negotiated JSON, budgets and replacement.

**Expected and evidence** Record failure codes, attempts, request links and usage. Only eligible timeouts allow one replacement of the same correction. Two timeouts or an expired task keep eight without a new grade. No partial output, duplicate charge or extra action appears.

## SG-03 Explain a revision after interruption or recheck

**Prerequisites** Owner and a second authorized viewer where available.

1. Pause the revision provider before returning its first fragment. Inspect Execution log while the task is running. Release the response and pass a fresh grade.
2. Repeat with a failing second grade. Compare the two assessments, warning and visible answer.
3. In a separate task stop the isolated Worker after the original revision reservation. Let the lease expire, start a replacement on the same database and inspect the original grade and terminal warning after refresh.

**Expected and evidence** Capture safe criterion rows, request IDs, round numbers and terminal status. The original conflict and proposed correction remain visible. A passing second check returns seven. A failed second check or interrupted revision retains eight. A replacement cannot replay the revision or invent a second assessment.

## SG-04 Reject untrusted feedback in diagnostics

**Prerequisites** Owner, restricted nonmember and a local synthetic source if testing receipt IDs.

1. Add `PRIVATE_MARKER` to criterion descriptions, explanation and the free-form part of the failed gap. Repeat with an unknown reason prefix and a known prefix with nonexistent section and receipt IDs.
2. Return ordinary prose instead of calling the only offered grading tool. Then submit a valid grade. Confirm the first receipt shows a missing call and only the second request has an assessment. In separate tasks return an incomplete rubric and simulate a transport failure without a grade. Inspect UI rows, expanded details and persisted events. Run `uv run pytest tests/test_native_grading_diagnostics.py tests/test_native_revision.py` for validated locations, lost leases and a frozen criterion mismatch.
3. Switch between English and Simplified Chinese. Inspect a historical task without new events and attempt to open the current thread as a nonmember with no task access.

**Expected and evidence** No raw marker, feedback, evidence text or invented location appears. Unknown reasons use a neutral label. An unusable assessment cannot masquerade as a grade. Record the access denial, sanitized fields and localized outcomes. Historical records remain readable.

## SG-05 Refresh the revision notice without replaying the task

**Prerequisites** Owner and a provider that captures synthetic requests in memory.

1. Stall the first correction after reporting 123 input and 7 output tokens. Inspect both outgoing revision messages before allowing the replacement to pass.
2. Compare model, task, draft, evidence, feedback, fixed prefix and current time, context and input balances. Use `uv run pytest tests/test_revision_admission.py` for shared balances and exhausted allowances.
3. Open the delivered conversation and a follow-up request. Search for leaked revision guidance.

**Expected and evidence** Save only numeric balances and counts. The transient tail reflects current spending and remaining time. The serialized notice counts toward admission. No extra model call, tool, durable guidance or new entitlement appears.

## SG-06 Inspect interleaved or interrupted stream output

**Prerequisites** Owner with both supported UI languages and short timers.

1. Stream reasoning, a content fragment, more reasoning and the remainder of the answer with small pauses. Repeat with a reasoning-only stall and a text-only response.
2. Use a streamed grading function call and a complete JSON response as controls. Inspect model rows and expanded details for each request, including a failed attempt.
3. Switch languages, refresh and compare with a task created before channel timings existed.

**Expected and evidence** Record first and last offsets for each observed channel. Interleaving may overlap. Tool arguments and JSON alone do not create text or reasoning windows. No fragment or private reasoning appears in the log. Missing or historical values are omitted.
