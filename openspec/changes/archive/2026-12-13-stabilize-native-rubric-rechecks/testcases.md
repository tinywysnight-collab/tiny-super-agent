# Manual acceptance for native rubric rechecks

## Shared setup

Follow `README.md` to run the API and a Worker with the native harness on a fresh temporary SQLite database. Use a free loopback port and a test-only Chat Completions endpoint with dummy credentials. Use separate owner and nonmember sessions. Keep this setup isolated from active tasks. Use the fixture formats in `tests/test_answer_verification.py` and `tests/test_native_revision.py`. For repeatable controlled execution use `uv run pytest -q tests/test_rubric_rechecks.py tests/test_verification_retry_stages.py tests/test_verification_retry.py`.

As owner, start a fresh General Agent task without business tools for each variant. Enter "The limit is seven. Return JSON." and set additional verification criteria to "Use a numeric limit field." Return `{"limit":8}`, then a native grade requesting revision with five names in order, Fulfillment, Evidence, Contradiction, Scope and Task, each followed by `: ` and a detailed description. Give Contradiction a failing gap of "[conflict] PRIVATE_FIX". Return the tool-free correction `{"limit":7}`. Inspect requests in memory and the thread execution log. Retain counts, sanitized results and status codes only.

## RC-01 Evaluate a correction using short identifiers

**Prerequisites and roles** Use the shared owner setup with descriptions longer than 150 characters.

1. Submit the task and inspect the second grader's checklist, tool schema and rubric. Confirm the full descriptions are available beside their references.
2. Return a satisfied GraderResponse using the ordered names `C1-Fulfillment`, `C2-Evidence`, `C3-Contradiction`, `C4-Scope` and `C5-Task`.
3. Repeat with a pending native todo "Verify the limit" before the draft. Add Plan to the first grade and `C6-Plan` to the second. Check both the task and plan instructions.

**Expected results and evidence** Record two evaluations and one revision per task. Seven is published only after a complete pass. Public criteria use ordinary labels. Check both name variants in the tool and the absence of private descriptions in public output.

## RC-02 Resume an existing correction on a replacement Worker

**Prerequisites and roles** Use the owner setup. Return HTTP 503 on the first recheck after the correction has been generated.

1. Confirm eight remains visible. Restart the isolated Worker on the same database. Keep the full original names in the existing retry record.
2. Request the offered recheck from the thread. Return a satisfied grade with short references. In another task repeat with the exact original names.
3. Open the execution log and inspect the new run, associated model requests, tool calls, answer and token counts.

**Expected results and evidence** Record the attempt link and the second iteration. The new run charges only the recheck and publishes seven in both variants. No draft generation, external action or revision repeats.

## RC-03 Reject a changed or ambiguous list

**Prerequisites and roles** Use the owner setup with an otherwise passing correction.

1. Swap the first two identifiers. Repeat with a duplicate, an added check, a missing check, an unknown identifier, a mixture of short and long names, and changed descriptions carrying valid prefixes. Repeat an omission if the native grader asks to correct it.
2. Inspect the answer and the last verification event. Check that no rejected text appears in public messages or the execution log.
3. Use the offered retry after a platform mismatch. Confirm the original definitions are still present, then return the complete ordered identifiers.

**Expected results and evidence** Record each rejection, the bounded diagnostic when platform identity checks run and the eventual pass. Native undercoverage may request its own correction within the existing allowance. No invalid list publishes seven or causes a platform-generated extra call.

## RC-04 Retain a negative decision and enforce recovery rights

**Prerequisites and roles** Use the recoverable owner setup from RC-02 and a nonmember account.

1. As the nonmember, attempt the recheck with the source run ID via `POST /api/tasks/{task}/retry-verification` and the same-origin header. Record the refusal.
2. As owner, request one recheck and repeat the request with the same source ID. Return a complete short-identifier evaluation with Contradiction failing and a valid gap.
3. Inspect the original answer, recovery actions, evaluation and model request count.

**Expected results and evidence** Only the first owner request starts a run. Record the access and duplicate status codes, final negative result and single recheck. Eight remains visible. No further correction, retry action or private feedback appears.
