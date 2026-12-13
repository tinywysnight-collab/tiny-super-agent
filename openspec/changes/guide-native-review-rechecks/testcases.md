# Native review rechecks

Use a fresh local database as described in `README.md`, one API and one Worker with AGENTOS_NATIVE_HARNESS=1. As workspace owner and plugin administrator connect an isolated OpenAI-compatible scripted provider and a read-only MCP fixture. Capture redacted request tool names, timing and counts. Configure a Reader with the single lookup tool. Return 200 numbered lines of 80 characters, including "Daily check retired" on line 60 and "Daily check remains mandatory under the replacement rule" on line 180. Each model tool response below uses a unique ID. Use the saved path from the tool result. Inspect the thread execution log after each run. Never use production sources.

## NR-01 · Course correction before synthesis, Resume productive reading, Complete a recheck without losing ordinary evaluation

1. Start "Is the daily check still mandatory?" and set additional verification criteria to "Check both rules". Have the model fetch the source once, read lines 60 and 180, then reread previously delivered windows in three separate turns with different limits.
2. Inspect the second and third reminders. Have the reviewer answer "The replacement keeps the daily check mandatory." Return a passing verdict for the ordered rubric including Task. Repeat with a negative grade, correction and passing recheck on an eligible draft.
3. In a separate run after the third stale batch, update the native plan with "Compare the replacement to the earlier rule". Read an unseen offset and then finish. In another run use a fourth stale window and then answer normally.

Expect a normal decision with tools after three stale turns. An answer remains eligible for grading. A plan update adds no coverage. A new window resets the streak. Save the streaks, requested tool names, revision eligibility and final answer. No synthetic decision call should appear.

## NR-02 · Repeated searches and reads trigger synthesis, A summary request is rate-limited, A turn without saved evidence is not an evidence turn

1. Repeat NR-01, pausing after the third stale batch. Have the reviewer write a short note in /working_notes.md, reread a fourth overlapping window and propose another lookup.
2. Check the fixture invocation count and the closing model request. Repeat with HTTP 429 on the final summary. In the isolated test harness expire the lease after the coverage event and resume with a replacement Worker. Repeat with a three-turn hard limit.
3. Restart both services against a separate empty database with native mode disabled and repeat the three stale batches.

Expect at most one tool-free summary, no dispatch of the excess lookup, no extra allowance after recovery or a note edit and no resumed collection on rate limiting. A hard limit still wins. Legacy collection closes at three. Record the stop reason, request statuses and fixture counts.

## NR-03 · Retrieve before grading a large evidence set

1. Extend the fixture with 160,000 filler characters between the two rules. Ask the NR-01 question and have the model answer in one short sentence. Inspect the first evaluator request. Check that the tool description lists exactly answer section 1, independent of the rubric criteria.
2. Return a single search_evidence call with checks [{"section":1,"term":"Daily check"}]. Inspect the next evaluator request and return a passing GraderResponse including Task.
3. Repeat with a correctable draft and a negative first verdict. Give a corrected answer, repeat the search and return a passing verdict. Repeat with a short inline source and a direct passing verdict.
4. For a live variant, place an old and a replacement statement for each of Daily check, Harbor survey, Transit report and Cargo inspection on either side of the filler. Ask which activities remain mandatory. Submit a separate short paragraph for each activity to the configured test grader. Inspect the four section IDs, the returned passages and the final receipt IDs.

Expect only the search on the first mandatory request, both excerpts and only the verdict tool on the next. Each evaluation has at most two metered requests. A correction gets a fresh evaluation. Inline evidence permits one direct verdict. Save the tool choices, receipt IDs, billed request counts and verdicts.

## NR-04 · Reject conflicting or repeated grader actions

1. Repeat NR-03 with separate scripted responses for two parallel searches, search alongside a verdict, an early verdict without retrieval, a second search after successful retrieval a search omitting a required section of a two-paragraph answer and a batch with "Daily check" plus an absent term "optional".
2. Repeat after revoking access to the fixture between retrieval and grading. Inspect the next request if any.
3. Check the final thread, verification details and the source call ledger.

Expect the original draft to survive with no passing grade. No stale or unauthorized excerpt reaches a further request. There is one original business fetch and at most two physical evaluator requests per evaluation. An incomplete first lookup spends only one evaluator request. Record redacted failure details and counts without search text or document contents.
