# Review workflow acceptance

## Shared setup

Use an isolated workspace and temporary database following `README.md`. Start the API and a Worker with the same database. Use test accounts Owner and Guest, a controlled OpenAI-compatible model connection and the test material below. Do not grant production credentials. In Agents create Reviewer and Verifier with no tools. Give Reviewer the instruction "Review the supplied patch. Give one concise finding." Give Verifier "Check each reported defect against the input." Multiple Worker slots are optional. Use this input throughout unless specified.

```text
Review this Python patch. The function should add two integers.
def add(a, b):
    return a - b
```

## WF-01 Start a review with repeated Agents

Owner uses the shared setup. Configure the model to return "Subtraction replaces addition" for each review and "One confirmed finding" for verification.

1. Open Workflows. Select Reviewer in all three review positions, select Verifier and paste the input.
2. Start the workflow and inspect the thread and all three child links. Check the test model request log and the task list.
3. Replay the launch request from browser developer tools with the original request ID. Replay again with a changed review slot. Try submitting an empty list of slots.
4. Inspect the final answer and usage.

Expect three different child threads and one parent. Each reviewer sees only its own assignment. The verifier receives the reports in slot order once. Replaying returns the original thread. Conflicting and invalid submissions are rejected. Record thread IDs, request counts, status codes and usage.

## WF-02 Join once after a pause or Worker replacement

Owner uses the shared setup. Configure the test model to call ask_user once on the first review with "Expected result for 2 and 3?" and return the finding on the others.

1. Launch as in WF-01. Wait for two results, then stop the Worker.
2. Reload the thread and verify the pending review and blocked verifier.
3. Start a replacement Worker on the same database. Reply "5" to the outstanding child question.
4. Inspect the completed workflow and reload again.

Expect exactly one verifier response after all three results. Preserve the first two results and the reply. Record child states before and after replacement and the verification request count.

## WF-03 Incomplete reviews

Owner uses the shared setup. Give one review slot an Agent with a separate controlled model connection that returns a permanent invalid-request response with no fallback.

1. Start the workflow and let all reviewers finish.
2. Inspect the failed slot, successful siblings and verifier state. Reload the page.
3. Restore the connection and start a new workflow.

Expect a visible failure, two readable sibling reports and no verification model invocation for the failed batch. A new submission can complete independently. Record both thread IDs and the failing slot.

## WF-04 Follow a review from the workspace

Owner and Guest use the shared setup. Keep Guest outside the thread.

1. Open Workflows in English, fill the form as in WF-01 and switch the interface to Simplified Chinese.
2. Check the draft and selections. Launch, reload the thread, inspect the diagram and open a reviewer. Return to the parent and switch back to English.
3. Repeat at a viewport width of 390 pixels. Open the parent and a child link in a separate Guest session.

Expect translated labels, three labeled branches converging on one verifier, readable statuses and no clipped controls. The draft and selections survive switching. Guest cannot read either thread. Record both layouts and access results.

## WF-05 Adjust the reviewer count before submission

Owner uses the shared setup with the model behavior from WF-01. Keep the original three-slot thread available for comparison.

1. Open a new workflow. Choose Reviewer and Verifier and paste the same patch. Remove the last slot twice. Check that removing the remaining reviewer is disabled.
2. Run the one-reviewer plan. Inspect the one report and one verifier response.
3. Open another form, increase the count to five, select a different Agent for the second review, and switch languages. Verify that the request and all selections are preserved.
4. Submit the five-slot plan. Check the progress denominator before all reviews finish, then inspect each child and the verifier. Reopen the earlier one-slot and three-slot threads.

Expect one and five isolated reviewer tasks respectively, one verifier per submission and no changes to any earlier diagram. Record the selected counts, child thread IDs, join state, verifier invocation count and a narrow-screen screenshot.

## WF-06 Give repeated Agents different instructions

Owner and Guest use the shared setup. Use a model that records synthetic requests, asks the WF-02 question once and then responds as in WF-01.

1. Select Reviewer in two slots and as verifier. Enter "Check retries" in the first slot, "Trace totals" in the second and "Look for omissions" in the verifier. Leave slot three on its default and its instructions blank.
2. Add and remove a fourth slot, switch to Simplified Chinese and back, then submit. Replace the Worker at the question and answer "5" as in WF-02.
3. Inspect model requests, reload the diagram, then open the Agent configuration and check its version. Replay with the same request ID, then change only verifier instructions and replay. Attempt thread access as Guest.
4. Start a separate normal task with Reviewer and inspect its model request.

Expect the three texts to survive edits and reload. Each workflow request includes only its own extra instructions alongside the original role and Agent instructions, including after recovery. The third slot and the normal task have no added text. The Agent version and tools stay unchanged. Identical requests reuse the thread, changed instructions return 409 and Guest receives 404. Record the role, instruction matches, version and response statuses.

## WF-07 Read formatted review reports

Owner uses the shared setup. Have the controlled provider return the following Markdown for the review and verifier.

~~~text
## Findings

**High** risk

- Check `amount`

| File | Result |
| --- | --- |
| ledger.py | Check |

```python
return x < y
```

[Source](https://example.org/review)
<img src="/not-requested">
![External](https://example.org/image.png)
~~~

1. Submit the workflow and open a child, then the parent. Expand older results and inspect the latest reply.
2. Reload at 390 pixels wide. Switch the language. Inspect the table, code, links, DOM and browser network requests.
3. Paste the same text as a user message in a normal conversation. Compare with the assistant reply.

Expect structured headings, lists, tables, safe HTTP links and literal code in assistant replies. Raw HTML stays inert. No external image is fetched. Wide content stays inside the reply. User content retains its original text. Record both layouts, link attributes and network results.
