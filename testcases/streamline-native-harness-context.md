# Native context acceptance

Use an isolated database and one API and Worker following `README.md` with `AGENTOS_NATIVE_HARNESS=1`. Sign in as the test owner. Record each run ID and status alongside redacted evidence. Use a controlled OpenAI-compatible model endpoint that records only test requests and can issue tool calls in order with unique IDs. Use a disposable MCP fixture exposing eight read-only functions named read_1 through read_8 and a ninth unselected read_secret. Give each a different description. Set read_2 to "Look up harbor water levels by public reference number." Give it a required integer argument named number. For 72 return "Harbor water level = 4.27 m". The other tools return their own names except where specified. Supply the server guidance "Use English units". For scripted steps, configure the fixture model to emit each requested call at its next response. For the unscripted test, use the configured test model against the same disposable MCP service. Do not connect production services.

## NC-01 · Load a selected operation from a large catalog

1. Refresh the fixture under MCP connections. Select the first eight tools in an Agent and save. Start a task with "What is the harbor water level for public reference number 72? Give the measurement only."
2. Inspect the first fixture request for a short purpose, server name, operation name, path and read-only hint. Invoke read_file on the listed entry for read_2, then call its disclosed wire name with number 72 and return its value.
3. Open the task execution log. Check "Tools available this turn" and "MCP call result" in English and switch to Simplified Chinese. Record schema counts before and after, the server guidance count and the successful read receipt.
4. Repeat with an unscripted test model and no tool names in the question. Check which tool it chose and what the server received. Then add a second server with another read_2 for invoices and verify that the two purposes and server names are distinct.

Expect a directory entry before disclosure, only the requested MCP schema after disclosure, one guidance copy and a single authorized business result of 4.27 m. The displayed available set is distinct from the call receipt.

## NC-02 · Protect selection across reuse

1. In the same workspace select only read_1 and read_2. In a new task ask "List the two available operations". Record both directly available definitions and one server convention.
2. Restore eight selected tools, include a published skill with metadata.include_tools claiming the selected read_2 and ask "Read the published instructions". Have the model read that skill. Inspect the next tool list. No MCP schema should appear. Read the authorized MCP entry and confirm that only read_2 appears.
3. Disable read_2 in the fixture and refresh the catalog. Continue in the same thread, then begin a fresh task with the same Agent. Inspect definitions and receipts. Retry with read_1.

Expect no unselected or removed tool, no corresponding dispatch and a working remaining tool. Save redacted request names and execution outcomes.

## NC-03 · Recover an old passage

1. Set read_1 to return a long numbered document with "Harbor 72" near the beginning. Start "Find and confirm the Harbor value".
2. Request the evidence in windows large enough to approach the configured window over at least four batches. Read the saved early passage again by path and offset. Finish with "Harbor 72".
3. Inspect the execution log and switch between English and Simplified Chinese. Compare numeric estimates against actual provider receipts.

Expect a recoverable reference, complete recent exchanges and one original fetch. Record the cleared or summarized history, the localized estimates, the model receipt and totals. No text from the document or private model fields belongs in the metrics.

## NC-04 · Use a remaining opportunity

1. On a new long-document task request "Check Harbor and unresolved exceptions". Write an open todo, read a saved window and write the verified reference and outstanding check in `/working_notes.md`.
2. Repeat that window twice. Inspect the reminder. Use an unread offset to progress, then modify the note and complete the plan.
3. Use a large JSON array of documents with a unique "Harbor exception" line. Run grep in content mode for that line in a previously unread saved item. Look up its original offset in the manifest, then read the same line from the source. Check that the search earns coverage once.
4. Repeat in another task with three stale evidence batches. Inspect the closing request and delivery.

Expect actionable outstanding work on the second stale batch, no new coverage for notes, recovery on genuine new evidence and one tool-free close on continued stalls. Record the streaks and tool lists.

## NC-05 · Explain a protected or unsuccessful grade

1. Use the NC-04 stall fixture with the additional verification criterion "Give a line reference". Make one selected read return an error before the repeats.
2. Return an incomplete grading response. Inspect verification status, blockers and absence of revision. Switch languages and check both labels.
3. Start a clean task with the same criterion. Provide complete evidence and a normal draft. Return a valid rubric requesting a correction, a corrected draft and a passing recheck with identical criteria.

Expect a protected draft to survive and only the passing eligible correction to replace its original. Record attempt counts, verification reasons, reference counts and visible answers. Keep evidence bodies out of diagnostic exports.
