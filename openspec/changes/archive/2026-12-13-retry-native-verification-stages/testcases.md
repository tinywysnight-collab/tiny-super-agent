# Manual acceptance for native verification retries

## Shared setup

Use `README.md` to start a disposable API and Worker on the same fresh SQLite file with the native harness enabled. Use a local scripted Chat Completions server with dummy credentials. Keep this workspace separate from any existing service. Sign in as owner. Assign the General Agent no business tools. Use the fixtures in `tests/test_native_revision.py` and `tests/test_streaming_verification.py` for the provider response format.

Submit "The limit is seven. Return JSON." with additional verification criteria "Use a numeric limit field." through the task composer or authenticated `POST /api/tasks` with `X-Workspace-Request: 1` and a unique request ID. Return the draft `{"limit":8}`, five ordered criteria including Task with a Contradiction gap of `[conflict] PRIVATE_FIX`, then the correction `{"limit":7}` and a passing grade using the same names. Use a fresh task for each variant. Simulate a technical failure with an HTTP 503 or an interrupted stream at the indicated stage. Inspect the thread, network requests, execution log and provider call counts. Save safe metrics only.

## VR-01 Restart initial grading without collection

**Prerequisites** Shared setup and a recoverable error on the first grading request.

1. Open the completed, unverified answer. Record the original run ID and grader count. Restart the isolated Worker.
2. Select the initial grading retry action. Allow the new grader to request a correction and pass the recheck.
3. Inspect both attempts and their input, criteria, model and task history.

**Expected and evidence** One original generation, followed on retry by grading, correction and recheck only. The thread retains eight and a new verified seven. Record the run link, stage sequence and counts. A protected initial answer cannot acquire correction rights.

## VR-02 Restart the failed correction

**Prerequisites** Shared setup and a successful initial grade requesting changes.

1. Fail the revision. Confirm eight is retained and no successful recheck appears.
2. Refresh, select the revision retry and inspect the first provider request in memory. Return seven and then a passing grade.
3. Repeat with an authorized source passage using the controlled evidence fixtures. Inspect the public thread and event data.

**Expected and evidence** Only the correction and second grade run again. The first request has original feedback, evidence and current allowance with no tools. No new external read or visible raw feedback occurs. Record the two request types and result.

## VR-03 Restart only the second grade

**Prerequisites** Shared setup, complete correction and failure on the second grade.

1. Confirm the correction is absent from the thread API, logs and visible answer. Restart the Worker and click the recheck action.
2. Return a passing recheck. Ask "What did you return?" and inspect the accepted answer in the next request.
3. In separate tasks return a valid negative recheck or changed criterion names. Observe the retained answer and count correction requests.

**Expected and evidence** Recovery sends one second-round assessment with seven and frozen names. Only a pass publishes seven and updates the next turn. A negative decision ends without another correction. Changed names cannot pass. Record assessment counts, round and publication status.

## VR-04 Reject unsafe or obsolete recovery

**Prerequisites** Owner, another authorized viewer, an outsider and a controlled read-only receipt where applicable.

1. Open the same recoverable answer as each user. As a viewer and outsider, try `POST /api/tasks/{task}/retry-verification` with `{"run_id":"<source>"}` and the usual same-origin header.
2. As owner, submit the same source twice concurrently. In another case add a later turn before submitting. Try a historical result without private recovery and a completed negative assessment.
3. Revoke source access or change a receipt before the Worker sends. Exercise pending writes and consumed child outcomes with `tests/test_verification_retry.py`.

**Expected and evidence** Only one authorized continuation can enter the queue. Other submissions are denied or unavailable. Changed authority and evidence prevent reuse. Record status codes, row counts, request counts and absence of private data.

## VR-05 Keep retries bounded across failures and replacement

**Prerequisites** Owner and separate fixtures for a repeated outage, constrained input and a shared allowance.

1. Fail a retry again and recover from the newest eligible result. Inspect all physical requests, receipts and the remaining balance. Confirm the older button is gone.
2. Exercise insufficient remaining input and prior requests without usage in `tests/test_verification_retry.py`. Check the shared budget of a delegated parent.
3. Stop an isolated Worker after its revision reservation, expire its lease in the isolated fixture, and claim with a replacement. Inspect the requests and previous outcome.

**Expected and evidence** Earlier usage and estimates remain charged once. A replacement cannot replay a reserved correction. No new entitlement is created when an allowance is exhausted. Record balances, source links, attempts and private state cleanup.

## VR-06 Request recovery from the thread

**Prerequisites** One fixture for each stage, two browser tabs and an unsent draft reading "Keep my draft".

1. Toggle English and Simplified Chinese, check stage and cost text, and submit in one tab. Check the pending action while the provider is paused.
2. Try the stale action in the second tab and refresh. Confirm the unsent draft remains during UI updates and inspect the linked execution log.
3. Reopen after completion. Inspect earlier warnings, the new answer and the button state. Repeat with a task that has no recovery metadata.

**Expected and evidence** The latest eligible answer has a single correctly localized action. No duplicate run appears. A stale request refreshes safely. Historical answers retain warnings and the new attempt links to its source. Record localized labels, draft preservation, request counts and thread identity.
