# Manual acceptance

## TC-01 Review a directory

1. Open the Router with a GitHub-enabled assistant and a connected account. Choose a PR with changes in src/, docs/ and tests/.
2. Ask the assistant to review only src/ changes and list the files examined.
3. Expand the thread's tool calls. Inspect the PR file read and verify that review_directories lists src/. Confirm every returned filename is under src/ and that the report describes only this scope.
4. For a full page with no matches, check the next page number and verify the assistant continues until it reaches the final page. A changed binary file without patch text must be identified as unavailable.
5. Repeat with tests/. Verify that the new tool response contains test files.

## TC-02 Review the entire PR

1. Start a new task with the same assistant and PR. Request a review of all changed files.
2. Inspect the PR reader call. Verify that it omits review_directories and that its response includes files from multiple directories.

## TC-03 Page and bound review evidence

1. In an isolated workspace configure a GitHub MCP fixture with a mixed-directory PR. Return its first file page as compact JSON in one text block. Put a unique marker in the last hunk of a source file and prepare 17 large file reads. Capture sanitized outbound request sizes.
2. Request a review, first without a directory and then in a fresh thread limited to src/. Inspect saved evidence and search for the marker. Read its window by line number and match it to the fixture. Confirm that the unfiltered business receipt is intact.
3. Force enough page reads to exceed the documented evidence budget. Inspect each model request, including the last one. Check evidence size against the budget and verify that an earlier window can be reopened from its reference. Check that the final report cites the marker and records any missing coverage.

## TC-04 Exercise long and interrupted streams

1. Connect a test model that emits SSE data every second. Set a five-second test read timeout and stream for twelve seconds, including interleaved tool argument fragments and a final usage-only event.
2. Inspect the thread and tool receipts. Verify one completed turn, dispatch of each complete tool call exactly once, one usage receipt and first-data/last-data timings. Check that logs do not expose private continuation fields.
3. Start new runs with three fixture modes: no initial data for six seconds, a six-second gap after the first chunk, and a connection that closes partway through tool arguments. Verify the reported stage and missing usage in each case. Check that no incomplete tool ran.
4. Run a short request against an existing non-streaming configuration and verify its reply and reported usage.

## TC-05 Count MCP initializations

1. Use a test MCP server that counts initialize and tool requests. In one run issue three sequential reads with one member's authorized connection.
2. Verify one initialization, three ordered tool receipts and separate initialization and operation durations.
3. Repeat in a new run under a second member. Then rotate the first member's credential and repeat. Verify fresh sessions, the expected acting identity for each request and closure of sessions when their scope ends. Record measured timings.

## TC-06 Resume a partial review

1. Prepare a PR at a known head with files A, B and C. Make only B's read return a recoverable file error and omit its patch. Request a review and inspect the report and per-file evidence. Confirm findings for A and C and a visible gap for B.
2. Restore B, restart the test Worker and send “Continue” in the same thread. Confirm B is reviewed and A and C's existing findings are reused without fetching their bodies again.
3. Repeat with a changed head before continuation. Check that the new report identifies the revision and revalidates affected findings. Expire the execution credential and verify that the approved member can reconnect and continue.
4. Have the test server accept a publication but drop its response. Resume the task. Check the server ledger and thread receipts for a reconciled outcome and a single publication. When the ledger is unavailable, verify that the task reports the pending outcome.

## Reproduce the controlled conditions

From the repository root, install the locked dependencies with `uv sync --locked`. For TC-03 run `uv run pytest -v tests/test_bounded_mcp_context.py`. For TC-04 through TC-06 run `uv run pytest -v tests/test_review_transport.py`. The socket test scales the idle deadline to 300 ms and sends data for longer than that deadline. The replacement-Worker and publication tests use temporary databases and controlled provider responses. Run `uv run pytest -v tests/test_mcp_connections.py` for the loopback OAuth, authorization recovery and approval integration scenarios.

For TC-03, search the evidence directory itself ten times, returning 5,000 characters each time. Check that at most 24,000 evidence characters are replayed and older searches retain retrieval coordinates. For TC-06, start with “Review demo/sample PR #1” and read the PR before reading files A, B and C. Make B fail. Confirm the reported gap and verify that only B is fetched when another Worker continues at the same head. For publication reconciliation, lose the receipt for comment A, then request B with different text. Verify B never receives A's confirmation; retry A to reconcile, then check B can be posted separately if authorized.
