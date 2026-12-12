# Pageable tool evidence

## PAGE-01 — Review a later hunk and inspect the evidence

Prerequisites: Sign in as a thread member with an agent authorized to read a test PR. Use a PR whose plain-text diff exceeds 100,000 characters and has a distinct change well inside the diff. Note that change and its file in the GitHub Files changed tab.

1. Open the PR's thread. Send “Review this PR” and wait for the agent's reply.
2. Open Execution log underneath the conversation. Find the new run and the saved tool result event. Record its tool call ID, virtual path and line count.
3. In the same thread, ask the agent to find the distinctive change using the saved diff and read five lines around it. Open the new run's log and inspect the search and read receipts.
4. Compare the answer to the hunk on GitHub. Check that the path matches the saved event, the read window is visible and the search term and file body are absent from the read diagnostics. Inspect the original tool receipt to confirm it retains the MCP payload.
5. Switch the UI language to Simplified Chinese. Reopen the log and confirm the event label is localized. Record both runs and the relevant receipt IDs.

For an isolated deterministic reproduction, run `uv run pytest -q tests/test_page_results.py` from the checkout. Its large fixture includes a unique interior line, controlled tool choices and a real framework filesystem.

## PAGE-02 — Preserve structured values

Prerequisites: Use an isolated workspace with an authorized test tool returning a structured object or mixed MCP blocks (text plus an image or annotated text).

1. Ask the configured agent to fetch the fixture and report its keys. Open Tool calls and inspect the original result.
2. Compare each nested field and block with the fixture, including annotations. Verify the result retains its structure and small results produce no saved-result event.
3. Record the run and receipt. The structured-payload tests in `tests/test_page_results.py` also compare the complete model-visible value with the original.

Repeat PAGE-02 with GitHub `get_file_contents` returning annotated text and an embedded text resource. Include a priority, URI and MIME type. Compare all fields in the model-visible result to the fixture. Repeat with a resource exceeding 6,000 characters. Page to a known interior line, reopen the original structured blocks from the saved evidence and compare them to the original payload.
