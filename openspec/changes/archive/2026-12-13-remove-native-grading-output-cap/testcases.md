# Manual acceptance for verification output limits

## Shared setup

Use `README.md` to start an isolated API and Worker with a fresh database, the native harness and a scripted Chat Completions provider. Use an owner account and a second account without access to the task. Inspect requests at the disposable transport only. Save sanitized counts, timestamps, stage names and public statuses. Never save reasoning, credentials or raw evidence.

Create an ordinary General task with text "The limit is seven. Return JSON." and the separate line `/verify Use a numeric limit field.` in the same message. Return `{"limit":8}` as the draft. Use the structured negative and passing grade fixtures from `tests/test_native_revision.py` and the stream frames in `tests/test_streaming_revision.py`. For repeatable checks run the following from the repository root.

```sh
uv run pytest -q tests/test_streaming_revision.py tests/test_streaming_verification.py tests/test_revision_admission.py tests/test_context_guidance.py tests/test_grader_budget.py tests/test_verification_retry.py
```

## OC-01 Send inspections and corrections without an imposed completion cap

**Prerequisites and roles** Owner. Use one fresh thread per transport and the controlled provider. For a file inspection use the large receipt and search fixture in `tests/test_streaming_verification.py`.

1. Return a negative initial grade, a complete tool-free correction `{"limit":7}` with 4,096 reported output tokens including reasoning, then a passing recheck.
2. Repeat in buffered mode by having the provider decline streaming on the initial collection request, following the fallback fixture.
3. Repeat with one eligible revision stall before the successful replacement. Exercise an initial inspection with a native read and a structured verdict.
4. Inspect every verification request including the correction replacement. Review the final public answer and receipt usage.

**Expected results and evidence** The serialized request lacks `max_tokens`, `max_completion_tokens` and `max_output_tokens` at every verification stage. The complete correction can pass. Record the request options and reported output count. No extra logical revision occurs.

## OC-02 Advise about known constraints only at the request tail

**Prerequisites and roles** Owner. Use the task above and the shared balance and 32,000-token fixtures in `tests/test_context_guidance.py` and `tests/test_revision_admission.py`.

1. Compare system, evidence and final user messages before each inspection and retry in both transport modes.
2. Check the final notice against the configured stream first-output and idle timers, or the buffered timeout. Check remaining steps, input, shared balance, deadline and context space.
3. Reduce context or remaining input until a protected request cannot fit. Try again after the deadline in a separate thread. Reload the task.

**Expected results and evidence** Only the transient tail shows these dynamic values. Record refreshed balances and timers. No fixed output cap is advertised. A protected request still requires room for 2,048 tokens of generation headroom. Resource denials cause no send. The original answer stays unverified and the notice is absent from history.

## OC-03 Keep the authorized draft on a provider length stop

**Prerequisites and roles** Owner and nonmember. Use the controlled streams from `tests/test_streaming_revision.py`.

1. Send a private fragment with finish reason `length` and reported usage of 3,000 output tokens in a correction. Repeat with unavailable or malformed usage and with a grading response.
2. Inspect the conversation, warning and execution log. Check the failed stage, usage and model-attempt error. Try to open the same task as the nonmember.
3. Confirm that no automatic length retry occurs and that a correction or attempted file action was not published or executed.

**Expected results and evidence** The owner sees the original eight, an unverified status and an output problem at the correct stage. Valid usage is retained without claiming a known provider limit. There is no invented 2,048-token cap, private fragment, added automatic recovery or access for a nonmember. Record sanitized error codes and counts.
