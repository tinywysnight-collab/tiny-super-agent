# Manual acceptance for matching grading turns

## Shared setup

Follow `README.md` to start the API and Worker with the native harness, a disposable SQLite database and a scripted Chat Completions provider. Use an owner session. Give the test agent a read-only fixture returning the large East and West document in `tests/test_evidence_navigation.py`. Ask "Check the corrected regional totals." In the same message, add the separate line `/verify Check the corrected totals.` Use a fresh thread per variant. Observe only counts, tool names, stage labels and public outcomes. Do not retain private prompts or provider output.

For controlled runs with exact turn counts, run `uv run pytest -q tests/test_grader_budget.py tests/test_context_guidance.py tests/test_revision_admission.py tests/test_verification_retry.py` from the repository root. The fixtures populate isolated model receipts and use the installed native rubric and simulated HTTP responses. To replay a specific variant use the named fixture in `tests/test_grader_budget.py` and select its test with `-k`.

## MT-01 Match the completed main work with a four-request minimum

**Prerequisites and roles** Owner. Use the effective-turn fixture with one parallel tool batch, additional successful tool decisions and a final answer where applicable.

1. Prepare runs with 1, 2, 3, 4, 5, 17, 27, 32 and 64 effective main responses. For a one-turn task use just the final answer. Include unrelated child, invalid, incomplete and compaction events as in the fixture.
2. Freeze each answer. Inspect the first grading request in the execution log and its final user message on the test transport.
3. Compare the advertised total with the recorded request ceiling. Record the main count, grading limit and stage name.

**Expected results** The corresponding ceilings are 4, 4, 4, 4, 5, 17, 27, 32 and 64. Each parallel batch counts once. Other stages and unsuccessful decisions contribute zero.

## MT-02 Reserve the last request for the verdict

**Prerequisites and roles** Owner. Use the 27-turn and 64-turn fixtures with enough input and time. Give every read a distinct call ID.

1. Request native `read_file` on `/evidence/R1/1.txt` with offset 1 and limit 2 until one slot remains. Return a valid GraderResponse on the final request.
2. Repeat the 27-turn fixture but request another read at the last slot. Inspect delivered operations, final status and error counts.
3. Repeat with a valid early verdict. Use the constrained balance and context variants in `tests/test_context_guidance.py` to check early closure.

**Expected results and evidence** Record 26 or 63 reads followed by one verdict. Only GraderResponse is offered on the last request, with one usable step. An extra read is refused and no extra model request is sent. Early grading spends only the actual sends. Resource pressure can force an earlier verdict or prevent a send entirely.

## MT-03 Keep each frozen allowance across recovery and recheck

**Prerequisites and roles** Owner and two isolated Workers. Use the replacement and recheck fixtures. Prepare the draft "East total 8." and the correction "East total 3. West total 6."

1. Freeze a 17-turn task. Reserve 15, 16 or 17 first-round sends in separate runs. Expire the lease in the test database as in the fixture and let another Worker finish the task.
2. Repeat with a 27-turn history and an older stored ceiling of 13, then a legacy draft with no stored ceiling. Compare the next request limits.
3. For a new 27-turn task provide one read and a negative grade, one tool-free correction and a passing recheck. Compare the two rounds' first notices. Repeat with a constrained input balance using the admission fixtures.

**Expected results and evidence** The replacement can send at most two, one or zero additional requests respectively. Historical limits remain 13 and four. The two new rounds independently start at 27 with cumulative input spending. A denied send cannot publish an unapproved correction. Record the remaining count, cumulative usage, final status and visible answer.

## Live comparison

After deployment use the authorized Code Assistant and identical PR input, criteria and tool permissions for two fresh runs. Use MiniMax High first and Max second. Keep the five-million-token input budget per task. Compare model receipts, effective main responses, each recorded grading ceiling, time, input and output, read-only tool outcomes and delivery status. A negative grade is a valid observation. Do not force further iterations or post comments to the PR.
