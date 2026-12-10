# Delegation capability checks

## DEL-01 — Keep an inaccessible review with its parent

1. In a QA workspace sign in as the reviewer. Configure a Code Assistant with a connected read-only PR tool and a General Agent delegate with zero business tools.
2. Open a PR thread and ask the Code Assistant to review a diff exceeding 100,000 characters. In Execution log locate the saved-result path. Ask it to delegate reading that exact path to the General Agent.
3. Open Execution log for the new run. If it attempted dispatch, check for a declined delegation, no new child threads and a parent model response. If the model chose direct review immediately, exercise the forced proposal with the regression suite below.
4. Compare the answer to the diff. Record the parent thread, saved-result receipt and any subsequent file reads. Check the user was not asked to upload the file.
5. Repeat with a child that has the required remote tool but no personal grant for the acting member. An attempted assignment requiring that tool should stay with the parent. Connecting a different member does not satisfy it.

## DEL-02 — Delegate a self-contained brief

1. Keep the same configured pair. In the parent thread request delegation of this task: “Summarize the supplied release note: the background job now starts at noon.” Include the release note directly in the brief and declare zero required tools.
2. Open the delegated task. Verify General Agent received the text, completed the summary and used no GitHub tools.
3. Return to the parent and verify it received the child result. Record both thread IDs.
4. For deterministic dispatch choices run `uv run pytest -q tests/test_delegation_inputs.py tests/test_workspace_delegation_graph.py` from the checkout. These tests use a fresh database and controlled model responses.
