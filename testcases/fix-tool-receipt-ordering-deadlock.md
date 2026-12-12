# Mixed tool receipt ordering

Run these cases from the project root with the locked Python environment. The tester acts as the owner of a disposable workspace. The controlled provider determines tool order, while the actual Worker, middleware and SQLite store handle execution. No provider account or GitHub access is required.

## ORD-01 — Two history reads followed by a saved-result read

1. Run `uv sync --locked`. Choose a fresh temporary directory and pass it as the pytest base directory in the next command.
2. Run `uv run pytest -v tests/test_tool_receipt_ordering.py::test_two_history_reads_then_saved_result --basetemp=<fresh-directory>`. The fixture creates a reader and asks it to compare two records. Two earlier model turns establish transcript IDs and save a long, numbered document.
3. The controlled model requests both transcript paths followed by the saved document at offset 1581 with limit 190 in one turn. Expect the following model request to contain the three original call IDs and corresponding payloads, then a completed answer in the same thread.
4. Open the fixture's followups.sqlite in the chosen directory. Run `SELECT call_id, status, model_turn, run FROM tool_calls WHERE name='read_file' ORDER BY seq;`. Record three completed rows, in order: history-A, history-B, saved. Check that they share one model turn and run. Record the final assistant message from the messages table. On a stall, retain the rows already present and the last tool_dispatch event.

## ORD-02 — Independent reads overlap and one fails

1. Run `uv run pytest -v tests/test_harness_execution.py::test_parallel_reads_commit_in_proposed_order`.
2. This fixture submits four reads for pages 0 through 3. A barrier requires all four handlers to start before any can finish. Page 2 returns an error.
3. Confirm that the thread completes with three documents available. Record the test result and, when inspecting the disposable database, the four receipt statuses in page order: completed, completed, failed, completed.

## ORD-03 — A waiting sibling is cancelled

1. Run `uv run pytest -v tests/test_tool_receipt_ordering.py::test_cancelled_middle_slot_preserves_predecessor_order`. Cancellation is injected at the scheduler boundary because there is no user-facing control for cancelling a single read.
2. Hold the first slot, let the middle and last calls enter, then cancel the middle call. Check that the last receipt still waits for the first.
3. Release the first call. Confirm that the final call finishes within the bounded wait and the turn has no retained ordering slots. Record the test outcome.

## ORD-04 — Direct local readers share the ordered receipt queue

Use an isolated workspace as its owner. Enable the controlled document tool from `tests/test_harness_v2.py` and the scripted model. Keep external writes disabled.

1. Run `uv run pytest -v tests/test_harness_v2.py -k saved_collection_receipts`. In the mixed case return ten long records from the first call. Ask for two lines at offset zero, key `0.name`, and two lines at offset two in one turn.
2. Open the task's execution log. Compare the tool IDs and sequence with the scripted request. Expect exactly one receipt each for `read1`, `lookup` and `read2` in that order. Check the next model turn receives all three results. Repeat with a missing key and check the failed lookup is recorded.
3. Run `uv run pytest -v tests/test_harness_execution.py -k isolated_contexts_cap`. Open the parent after its children finish. Verify one parent receipt for `read_child_evidence` and a final response even when one child failed.
4. Run `uv run pytest -v tests/test_skills.py -k skill_receipt`. In a fresh isolated run, enable a test Skill containing `SKILL.md`. Script an earlier delayed read, then a direct Skill read, then a file read. Repeat with an absent Skill file. Confirm the Skill success or failure follows the first receipt and leaves no blocked successor. Record IDs, statuses, external dispatch count and the final task status without copying Skill content.

## ORD-05 — Resume a declined delegation in the middle of a tool turn

Use the owner of an isolated workspace with no external tools. Use the controlled response in `tests/test_harness_v2.py` to reproduce the mixed turn without contacting an external provider.

1. Execute `uv run pytest -v tests/test_harness_v2.py -k declined_delegation`. Submit `Compare samples`. In one turn write `Checked A` to `/working_notes.md`, delegate a brief referencing `/large_tool_results/a` and a second brief for B, then list the root directory.
2. Observe the decline event for the parent-only file. Confirm the run stays with the parent and no child starts.
3. Inspect the next model request. Confirm `notes`, `split`, and `listing` appear exactly once each in that order. Return `Completed by parent`.
4. Confirm one write and one listing receipt, one decline and a completed parent within the four-second fixture timeout. Record the receipt sequence and final status.
