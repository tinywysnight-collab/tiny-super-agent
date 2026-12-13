# Manual acceptance for native grading file batches

## Setup

Use the isolated API and native Worker from `README.md`, a fresh database and a separate owner and viewer. Use the fixture in `tests/test_grader_budget.py` and `tests/test_evidence_overflow.py` to supply deterministic model actions and inspect provider requests. Run `uv run pytest tests/test_grader_budget.py tests/test_evidence_overflow.py tests/test_verification_retry.py` at the repository root to reproduce the controlled journeys. Record public event fields and counts only.

## FB-01 Inspect more than sixteen files in one response

Prerequisites and role. Owner with a read-only fixture containing the East total.

1. Submit "Report the East total." with a second line `/verify Check the total against the source.`
2. Have the provider request 18 independent native reads with distinct IDs in one message and then score. Repeat with a larger batch and during recheck after a single correction.
3. Inspect the grading prompt, following request and execution log.

Expected results and evidence. No count ceiling appears. Record one model decision for the batch, all ordered call and result IDs, delivered source count and verdict. No external tools run during grading.

## FB-02 Reject invalid operations anywhere in a large batch

Prerequisites and role. Owner in a fresh fixture task for each variant.

1. Repeat FB-01 with a duplicate final ID, an unavailable tool, a mixed verdict and a final invalid grep count in separate proposals.
2. Inspect the failure position and tool counts in the execution log. Repeat using a verdict-only request and an exhausted input budget.
3. Inspect an existing historical batch-limit receipt in the execution log in English and Simplified Chinese.

Expected results and evidence. No valid prefix executes. Record the actual cause, position, correction count and zero evidence from rejected calls. Existing closure and budget rules hold. Historical labels remain readable.

## FB-03 Retry a previously interrupted recheck

Prerequisites and roles. Initiator and invited viewer. Use a disposable saved recheck as in `tests/test_verification_retry.py` or an authorized existing task with that retry action.

1. Open the thread as the viewer and verify that no retry is available. As initiator, inspect the source run and cost notice.
2. Select **Retry recheck** once. Inspect the linked run, original model, remaining allowance and first grading request. Confirm no main Agent, external call or revision runs.
3. Inspect the final warning or accepted answer. In an isolated copy revoke access before retrying and verify that the stale action cannot start grading.

Expected results and evidence. Record source and retry IDs, first stage, model usage, delivered evidence and final status. Only a passing assessment may release the saved revision. Record denied access separately.
