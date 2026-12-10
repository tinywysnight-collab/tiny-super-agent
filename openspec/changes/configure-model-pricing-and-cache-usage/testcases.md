# Manual end-to-end acceptance

Use a disposable workspace with an administrator, API and Worker. Start a controllable OpenAI-compatible endpoint and connect an Agent to it.

## TC-01 — Enter optional rates

1. Open Model connections and add the endpoint. Expand Pricing, leave the fields blank and save.
2. Reopen the connection. Enter 1 for input, 0 for cached input and 2 for output, all in USD per million tokens. Save and reopen. Confirm that the cached rate shows zero.
3. Change only the display name and save. Confirm all three prices remain. Clear the output rate, save, and confirm it is blank. Restore 2 before continuing.

## TC-02 — Price receipts across an edit

1. Send a message in the Agent thread. Have the endpoint report 1,000 input, 100 output and 200 cached input tokens. Open task usage. Expect 200 hits, 800 misses and an estimated USD 0.001000.
2. Change the ordinary input rate to 3. Refresh the original task. Its existing amount must remain USD 0.001000.
3. Send a second message in the same thread using the same receipt quantities and a fresh request ID. Expect USD 0.003600 in total. Check the same figures in Usage by model and the workspace totals for an otherwise empty workspace.

## TC-03 — Check missing cache details

1. Submit a new task. Have the endpoint report 100 input and 10 output tokens without any cache detail. Confirm both cache counters display Not reported.
2. In the same task have it report 100 input, 10 output and explicitly zero cached tokens. Confirm a known zero for hits, 100 known misses and partial coverage.
3. Switch to Simplified Chinese and reopen the task list. Verify localized cache and estimate labels and that no vendor price list or link is present.
