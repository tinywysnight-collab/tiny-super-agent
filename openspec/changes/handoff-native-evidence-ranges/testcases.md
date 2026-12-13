# Native evidence transfer acceptance

## Shared setup

As a workspace owner, use `README.md` to run the API and Worker on a temporary database with the native harness enabled. Use a local scripted Chat Completions endpoint and a read-only test MCP tool named policy, with a temporary credential. A lookup returns a single text block containing 80,000 lines of filler, with line 31 replaced by "Current limit 7." and line 70,000 by "Check for subsequent amendments." Use distinct task IDs and an ordinary Agent enabled only for this lookup. See `tests/test_native_receipt_references.py` and `tests/test_native_revision.py` for tool responses and native Task grading criteria. Keep synthetic provider captures private.

Submit a task in the UI or via authenticated `POST /api/tasks` with header `X-Workspace-Request: 1`, the Agent ID, a unique request ID, text "Return only JSON with the current numeric limit." and verification criteria "Use the observed value." Have the model call policy, then native read_file on the returned saved file with offset 30 and limit 1. Return the exact draft `{"limit":7}`. Use the conversation, Execution log, sanitized request counts and the disposable database as evidence. Never use live credentials for failure injection.

## EH-01 Hand off a large observation without altering the answer

**Prerequisites** Owner and shared fixture with sufficient input.

1. Inspect the first grading request and let the scripted model grade immediately if it sees the original line. Otherwise request that line with native read_file, then grade. Record model and tool counts.
2. Run an equivalent task without a saved range by skipping the main file read, keeping the same draft. Compare grading requests. Confirm the original business lookup ran once in each task.
3. Repeat with a later amendment changing the value to eight. In the first grade read the later line and reject the original answer. Inspect the tool-free correction input, return eight and pass a fresh check after inspecting the amendment.

**Expected and evidence** The first case supplies line 31 and can grade in one request. The comparison needs a read before grading. Both deliver valid unmodified JSON. The correction receives the early and later evidence and no tools. The fresh grade can inspect contrary content independently. Record counts, answer and verdict.

## EH-02 Give priority to exact citations and complete inputs

**Prerequisites** Owner with fresh variants of the shared task.

1. Request prose instead. Inspect the main Agent's trailing guidance. Return "The limit is seven [R<n>:L31-L31]." using the actual business receipt number. Repeat with an unknown receipt number.
2. Repeat the JSON task with a short inline result and no file read. Repeat the large case with duplicate observed windows.
3. Run `uv run pytest tests/test_evidence_handoff.py` for tight message, input, shared and context limits. Compare mandatory inputs, supplied ranges and physical model calls.

**Expected and evidence** Record direct citation counts and safe rejection reasons. Valid citations and inline text require no extra automatic passages. Unknown explicit citations cannot pass. No duplicate windows, partial source lines or displaced mandatory messages can support a verdict. No extra allowance is granted.

## EH-03 Revalidate positions and preserve evidence boundaries

**Prerequisites** Owner with temporary service processes and revocable test credentials.

1. Write "PRIVATE draft note" with the native file tool and read it after the real lookup. Inspect the frozen candidate in `run_harness_policy` and the captured first grading request.
2. Pause the provider on the first grading request. Stop the temporary Worker, wait for its lease to expire and start a replacement with the same database. Permit a passing grade after it receives line 31. Repeat with the test grant disconnected before recovery.
3. Use `uv run pytest tests/test_evidence_handoff.py tests/test_native_receipt_references.py` to exercise unavailable positions, partial windows and old candidates.

**Expected and evidence** Record the original and replacement request counts, run ID, authorization result and final answer. Only authorized positions are retained as transfer metadata. No private note is passed. Recovery reconstructs the excerpt without repeating the business call. Revocation prevents disclosure. Old candidates can still use native evidence tools.

## EH-04 Inspect evidence transfer and recover safely

**Prerequisites** A member with access to the isolated tasks above and both UI languages.

1. Expand Execution log for the automatic, explicitly cited and legacy cases. Switch languages, reopen the log and inspect the verification row and expanded details.
2. Compare counts with the scripted requests and actual model receipts. Check that excerpt content, private paths and reasoning are absent from diagnostics.
3. For the separately authorized live comparison, after verification restart the five pilot Workers. Run a fresh single-Agent task matching baseline `607f7af2d0034e2c8452d4336e4e01cf` on the same target, version, model, Max setting, criteria and allowance. Check the target revision and final status. Do not record credentials or raw source text.

**Expected and evidence** Record the two localized labels, separate counts, outcome, timings and token usage. Zero or unavailable counts do not invent activity. A real run may choose a different investigation. Report any changed target, missing receipt, failed verification or unavailable step separately from the controlled comparison.
