# Trace explorer manual acceptance

Use an isolated PostgreSQL schema in `agentos_test`. Follow `README.md` to run the API and Worker on an unused loopback port with the same schema and a test-only model. Use an administrator and two ordinary members. Keep private prompts and credentials out of recorded evidence. The fixtures in `tests/test_trace_explorer.py` and `tests/acceptance_ui.py` provide controlled histories without a provider account.

## TE-01 — Search and open one run in a multi-run thread

Also covers “Filter, paginate and recover from an empty search”. As a member, prepare at least eleven conversations. Start one with “Compare calendar options” and follow up with “What about Monday?” after completion.

1. Open Observability. Look up “calendar” in the trace list, choose completed tasks and the last day, and submit. Expand the calendar task. Confirm both runs appear in sequence with distinct trace IDs.
2. Copy the older trace ID, search by it and check the matching run is visible and marked. Follow its link. Verify the inspector expands directly at the older run. Reload and compare its ID again.
3. Return, enter “no-match-84951” and search. Check the empty state. Clear filters, open the next page and return. Check stable order and absence of duplicate task IDs. Confirm a multi-run task occupies one slot on a ten-task page.

Record the matched IDs, page boundaries and inspector position.

## TE-02 — Enforce conversation access on both reads

Use an administrator, a task owned privately by a member and a shared task. Use a test repository mapping in an isolated deployment as described in `README.md`.

1. As administrator search for the private task by title and ID. Confirm it is absent before invitation and visible after invitation.
2. As a mapped member select an accessible Channel task and another task. Remove the repository grant in the test mapping, refresh and try comparing the earlier IDs.
3. Inspect the list and comparison responses. Expect no revoked metadata, a generic unavailable response for the mixed comparison, and no prompts or trace payloads. Restore the test mapping and repeat.

Record response codes and visibility, excluding actual content.

## TE-03 — Select distinct tasks across searches

Also covers “Compare attempts, idle time and unavailable data”. Use the member from TE-01 and two other completed tasks named “Travel budget” and “Restaurant list”. For historical or reclaimed runs use the controlled tests in `tests/test_trace_explorer.py`.

1. Select the calendar task. Confirm only the task has a checkbox and comparison needs a second task. Search for each other title and select it.
2. Compare the three tasks. Switch to Simplified Chinese, then back to English. Confirm order, links, labels and values persist. Verify the calendar column includes both runs even when only one matched the filter.
3. Compare the figures against the inspector and task receipts. Count only canonical chat spans. Sum root run durations without idle gaps. Check partial, estimated and unavailable values. Remove a task and clear the rest.
4. Run `uv run pytest tests/test_trace_explorer.py -q` for the superseded and missing span fixtures. Check that mobile scrolling exposes every metric without clipping the page.

Record the number of columns, timing calculation, usage totals, missing values and test outcome.

## TE-04 — Distinguish a resolved interruption from a pending question

Use the isolated member workspace from TE-01. Configure the test model to ask “Which city?” on the first run and give a final response on the next run. The clarification test in `tests/test_trace_explorer.py` supplies the controlled sequence.

1. Send “Check the forecast”. Open Observability and filter for waiting tasks. Confirm one waiting task. Expand it and verify that the only run is waiting for a reply.
2. Reply “Shanghai” in the conversation and let the Worker finish. Refresh Observability. Verify the waiting filter excludes this task and the completed filter includes it once.
3. Expand the completed task. Verify the first run describes a past wait and the second shows completion. Open the earlier run and check that the inspector also describes the wait as historical. Verify the conversation has no outstanding question.
4. Search for the first trace ID. Compare the result with the calendar task. Verify one column per task and that the forecast task shows completion, two runs and the same totals as its task row. Check both languages and a 390-pixel viewport.

Record task and run statuses, run order, aggregate totals and the number of selectable checkboxes.
