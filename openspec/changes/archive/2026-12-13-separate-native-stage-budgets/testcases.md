# Manual acceptance for native stage budgets

## Shared setup

Follow `README.md` with a disposable SQLite database, a free loopback port, native harness enabled, test-only credentials and a scripted Chat Completions provider. Start the API and Worker against the same database. Use an owner session and a second nonmember account. Inspect only test requests in memory. Capture status, public error codes, stage counts and sanitized balances. Never retain private responses. The API and Worker must use the same test database. For a repeatable check of the matching Worker and UI scenarios, use the commands below from the repository root.

```sh
uv run pytest tests/test_main_context_guidance.py tests/test_grader_budget.py tests/test_context_guidance.py tests/test_native_revision.py tests/test_revision_admission.py tests/test_streaming_revision.py tests/test_evidence_overflow.py tests/test_stage_limit_delivery.py
uv run pytest tests/acceptance_ui.py -k "recheck_context_shows or stage_limits_keep or thread_verification_limits or thread_translates_each_failed_run or verified_partial_reply or harness_limits_and_recovery or review_budget_and_summary_failure or verification_retry or grader_action_diagnostics or verification_progress"
```

Use `tests/test_native_revision.py` for the ordinary General Agent task "The limit is seven. Return JSON." with additional criteria "Use a numeric limit field." Return `{"limit":8}` as draft, a five-check initial evaluation failing Contradiction, the tool-free correction `{"limit":7}` and a passing second grade. Use `tests/test_grader_budget.py` for controlled file reads and `tests/test_revision_admission.py` for stalls. Start each variant in a new thread. Inspect the thread and the execution log after each run.

## SB-01 Respect the default and configured collection ceiling

**Prerequisites and roles** Owner and the ordinary task. Create another agent with `harness_limits.turn_limit` set to 2.

1. Check the default first request. Ask for one file listing and inspect the next decision.
2. Repeat on the configured agent. Ask for another tool at the second decision and then return a bounded summary.
3. Repeat with an ordinary final answer on the second decision.

**Expected results and evidence** The default shows 64 and then 63 turns. The configured agent starts at two. The extra tool is suppressed and the reserved summary remains protected. The ordinary answer can enter verification. Record counts, stop reason and the presence of tools.

## SB-02 Revise a completed answer after a long initial grade

**Prerequisites and roles** Owner, a configured 36-turn agent and an authorized synthetic document. Use `test_long_grade_and_revision_do_not_share_collection_slots` in `tests/test_grader_budget.py` to prepare 32 completed model turns with matching request records. For this variant the document in `tests/test_evidence_navigation.py` gives an East total of 3 and a West total revised to 6. Use "East total 8." as the draft and "Check the corrected totals." as the additional criterion.

1. Supply ten native inspection responses followed by the negative initial verdict. Confirm the eleventh request remains within the 13-request grading allowance.
2. Return the correction and pass the second grade after reading the evidence anew.
3. Repeat with a collection ceiling equal to the completed main turn count.

**Expected results and evidence** Both runs send one tool-free revision followed by a fresh second evaluation. Record the request sequence, frozen round ceilings, cumulative charges and corrected totals of 3 and 6. No new collection occurs.

## SB-03 Charge every authorized send without reopening completed work

**Prerequisites and roles** Owner and scripted streaming transport. Use shortened test timers in `tests/test_revision_admission.py` in the isolated process only.

1. Stall the first revision after partial output. Finish the replacement and recheck. Repeat with a first-output timeout.
2. Repeat with insufficient cumulative or delegated input, expired time, changed permissions and a replacement Worker after the first reservation.
3. Try to read the thread from the nonmember account.

**Expected results and evidence** Only the authorized live timeout path can send a second physical correction request. The replacement consumes the current balance. A lost lease cannot replay the reservation. Record receipt counts, denials and nonmember refusal.

## SB-04 Update remaining steps as the phase changes

**Prerequisites and roles** Owner using the shared task with two grading rounds and the timeout replacement variant.

1. Inspect the final user message of each outgoing decision and compare it with the prior request.
2. Check phase names, remaining steps, input, optional shared input, time and context on collection, initial grading, correction and recheck.
3. Reload the thread. Inspect history and the execution log for injected prompt text.

**Expected results and evidence** Record the stage and numeric balances only. Each notice counts the current decision. Both correction attempts show one step. The second grading round starts with a fresh allowance. The stable prefix, original messages and tool results never accumulate these notices.

## SB-05 Communicate a verdict-only decision

**Prerequisites and roles** Owner, 32,000-token test context or a small shared allowance. Follow the file fixtures in `tests/test_context_guidance.py`.

1. Return a large inspection result or constrain the shared input until only a verdict fits.
2. Inspect the next tail and tool list. Request a further file read in one variant and a valid verdict in another.

**Expected results and evidence** The notice gives one usable step and only GraderResponse is offered. No further inspection executes. Record the count and outcome in both variants.

## SB-06 Keep an existing draft when a later stage cannot finish

**Prerequisites and roles** Owner using the original eight and a budget just sufficient for the draft. Use `test_later_input_denial_keeps_original_and_reports_phase` in `tests/test_native_revision.py` to return the entire 1,500,000-token allowance as the previous response usage. Use the controlled shared balances and 32,000-token window in `tests/test_revision_admission.py` and `tests/test_context_guidance.py` for additional variants.

1. Deny the initial grade, a correction and the second grade on separate tasks. Use input, delegated input or context limits.
2. Open the answer and its log in English and Simplified Chinese. Compare the visible draft with the original.

**Expected results and evidence** Eight remains in the conversation with an unverified warning, affected phase and the specific limit. Record available spend, cap and request estimates. A context denial identifies the full context window and separately lists the 2,048 tokens reserved for output. Neither the rejected seven nor private feedback is published.

## SB-07 Deliver safe partial work or a complete failure explanation

**Prerequisites and roles** Owner, nonmember and an isolated read-only tool returning a unique private fixture. Use the two-turn agent in `tests/test_stage_limit_delivery.py`. After its second tool request return HTTP 400 from the summary endpoint. For the truncated variant, return a public fragment and a separate private reasoning field with finish reason `length`.

1. Complete a tool read, request more work at the ceiling and make the final summary fail. Repeat without a successful tool and with a truncated public answer.
2. Check the message order and the final error in the thread and log in both languages. Reopen the task from the nonmember session.
3. Repeat with revoked source authority before delivery. Check for provider errors, private reasoning, working notes and raw payloads.

**Expected results and evidence** Available safe work precedes the error. The thread identifies the stage, triggering limit, available numbers and terminal cause even when no text can be salvaged. Record redacted message order and status. No access is granted to the nonmember and revoked material stays private.
