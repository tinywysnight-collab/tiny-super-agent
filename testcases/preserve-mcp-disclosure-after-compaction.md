# Manual acceptance for loaded MCP operations

## Shared setup

Use a disposable workspace with the API and Worker from `README.md`, native harness enabled and a 32,000-token test connection. As owner select eight read-only fixture operations named read_0 through read_7 from the East server. Use a scripted provider and the generated catalog and long histories in `tests/test_native_context.py` and `tests/test_native_history.py`. Run `uv run pytest -q tests/test_native_context.py tests/test_native_history.py tests/test_mcp_required_inputs.py` for the deterministic equivalents. Record sanitized model request tool names, reduction type, counts and execution log outcomes only.

## MC-01 Continue using a loaded operation after reduction

**Prerequisites and roles** Owner and scripted provider. Use a fresh thread for each variant.

1. Ask "Read East item two and report the value." In the first decision read the listed read_2 entry using read_file. Return enough long tool batches to move that read outside the protected last two batches.
2. Have the summary provider return a short overview. In a second thread return a length stop to force degraded reduction.
3. Check the first compacted decision. Request read_2 directly, then return the observation. Compare the following decision and the execution log. Repeat with a later read of `/notes.txt` using the same provider call ID as the directory read. Verify that the provider sees its original ID and the correct MCP schema.

4. For a controlled comparison with the pilot, repeat using a 128,000-token connection. Load read_0 through read_3 in one batch. Complete one short answer, then use the graph fixture to add 23 single-call batches with 13,800 ASCII characters per result. Return a length stop with 6,144 output tokens on the summary request. Provide six test files named `/item0` through `/item5` and ask for those six reads and two read_2 calls together. Inspect all eight results.

**Expected results and evidence** Both reductions omit the old read from outgoing messages. The operation appears once in the offered schemas. Record the successful invocation and receipt, no repeated read and no disclosure of unread operations. In the larger fixture record the 23 evicted turns, all four schemas before and after reduction and eight successful results.

## MC-02 Recover availability within the originating context

**Prerequisites and roles** Owner with a reduced thread from MC-01 and a replacement Worker using the same test database.

1. Finish a decision, restart the Worker and continue the same thread with "Check item two again." Inspect available tools before any new read.
2. Start a fresh task with the same Agent. Ask a general-purpose child to load read_2. Return control to the parent and start a second child.
3. Inspect the first request of the fresh task, the second child and the parent after the first child returns.

**Expected results and evidence** The resumed graph retains eligible tools. The other contexts need their own discoveries. Record which context exposed the operation and the number of calls.

## MC-03 Keep unavailable operations closed

**Prerequisites and roles** Workspace administrator and owner using the disposable server.

1. Repeat MC-01 with an unsuccessful directory read and a summary mentioning read_2. Check for an absent schema. Try calling the unavailable operation and confirm the server sees no request.
2. After a successful read remove read_2 in the fixture, refresh discovery and continue the saved thread with eight other eligible operations. Inspect the outbound tools and server ledger.
3. Trigger the controlled final summary from the closed-tools fixture. Compare with a fresh Agent configured for two direct operations.

**Expected results and evidence** No failed discovery, summary mention or obsolete selection grants a tool. Finalization stays tool-free. A small catalog remains directly available. Record withheld names, rejection outcome and server counts.

## Live comparison

After controlled checks, restart five idle Workers and verify their heartbeats. Repeat the authorized MiniMax Max task once on the same PR with the original input, effective criteria, Agent, effort and budget. Record elapsed time, model and MCP receipts, compaction events, tool availability and terminal status. Do not post to the PR. If no reduction occurs, report that limitation.
