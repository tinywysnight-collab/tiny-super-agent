# Native task execution acceptance

## Shared setup

Use a disposable workspace as its owner. Set `AGENTOS_NATIVE_HARNESS=1` on both processes before initialization. From the repository root follow the initialization instructions in `README.md` with a fresh absolute `AGENTOS_DB` in both terminals. Run `uv run agentos serve --port 5184` and `uv run agentos worker` on an isolated host, or substitute a free port. Sign in, add a test Chat Completions connection and publish an Agent with only the fixture's read tools. Enable native verification for grading cases and keep the task deadline above the injected delays. Use a loopback Chat Completions stub to script tool calls, inspect synthetic model inputs and return controlled chunks. Configure a disposable read-only tool server with two independent region records (East 3, West 5), a detail lookup by record ID and a large numbered catalog. Never capture real credentials or private data. Use the task timeline, run events and fixture timestamps as evidence.

## NT-01 Independent and dependent information requests

**Prerequisites and role** The owner uses the shared setup with two slow region reads and a detail lookup. Withhold a fourth write tool.

1. Start a task with "Get East and West totals, then fetch details for the larger region."
2. Inspect the primary instructions and have the provider return both authorized reads in one assistant turn. Return West first. Request details only after observing both results.
3. Repeat the instruction inspection with a general-purpose delegate. Attempt to invoke the withheld tool in a separate run.

**Expected and evidence** Both prompts guide grouping known independent reads. Record the overlapping intervals, ordered matched results, individual tool receipts, the later West lookup and the absence of any unauthorized dispatch.

## NT-02 Continue from private working notes

**Prerequisites and role** The owner uses a long catalog task with native files, todos and a user question available.

1. Ask "Compare the catalog regions. Save progress and ask which month to use."
2. Have the model use `write_todos` and write a private working note to `/working_notes.md` containing "East checked, West pending". Ask for the month, then resume with "May".
3. Inspect the next model request and read the note before further lookups. Try to read it in a separate thread and a separate delegate scope.

**Expected and evidence** Record the progress cue, original note readback and isolated reads. No note body is promoted into system instructions or counted as external evidence. The resumed agent retains native tools.

## NT-03 Repeated inspection of an immutable result / Different or untrusted windows

**Prerequisites and role** The owner uses a numbered catalog large enough for the worker to return a saved-result path. Use a large context limit to avoid pressure clearing.

1. Ask "Compare the opening catalog pages with the appendix." Have the model read a window over 600 characters long from the saved result alongside a short unrelated read.
2. Issue at least two intervening tool rounds, then read the identical saved window. Inspect the next model request and one more after an unrelated call.
3. Repeat with different offsets, a different path, mutable working notes, a missing file and a recent adjacent read. Open the reference produced for the eligible earlier read.

**Expected and evidence** Save request sizes, `/run_history/` reference readback, original transcript and recent tool pairings. The older redundant body shrinks, its sibling and the last two batches stay intact, the prefix stays stable on unrelated turns and control windows receive no duplicate clearing.

## NT-04 Streaming lookup and verdict

**Prerequisites and role** The owner uses a long policy document with an earlier retired rule and a mandatory replacement. Enable evidence verification.

1. Ask "Is the daily check required under the replacement rule?" Return the document and a supported answer.
2. For grading, stream a single evidence lookup in function name and argument fragments, including a synthetic reasoning marker with the lookup. Return a complete native verdict in a second stream with reported usage. End each response with a finish reason and stream terminator.
3. Repeat with a failing verdict, one tool-free correction and a passing recheck. Reuse the same lookup call ID but provide a distinct reasoning marker for the second evaluation.
4. Repeat with two swapped criterion labels. Inspect the decision and confirm the result cannot pass.

**Expected and evidence** Capture stream flags, timing, local lookup count, verdict, correction count and usage receipts. Each marker appears only on the matching lookup in the next grading request. No marker reaches the correction, another round or the execution log. The model sees the required criterion prefixes and a completion cue after the local search. Each evaluation has at most two physical grading requests. The native rubric receives whole function calls and the grader has no new external access.

## NT-05 Slow, stalled or incomplete grading

**Prerequisites and role** The owner uses NT-04 with a controllable streaming provider and a long task deadline.

1. Return heartbeat or role frames alone for over 30 seconds. In a fresh run send meaningful output then pause over 30 seconds.
2. In another run send meaningful fragments every ten seconds for over 300 seconds. Repeat with a shorter task deadline. In a controlled test allow 500 ms of task time and delay the second output by two seconds.
3. Break a stream after a partial tool argument and usage. Repeat with a length finish, a refusal and cancellation during a delay. Restore normal responses and submit a fresh task.

**Expected and evidence** Switch the workspace from English to Simplified Chinese and check that the execution log displays localized first and last output times for requests that made progress. Record phase codes and durations for initial, idle and total timeout, failed or cancelled status, and a subsequent successful run. No partial verdict is used. Received usage is charged once. Logs and the timeline omit raw chunks, reasoning and evidence.

## NT-06 Compatible JSON and restricted evidence

**Prerequisites and role** The owner uses NT-04 with a stub that returns complete JSON to the streaming request. Use a second agent with a small input budget.

1. Complete one supported answer with ordinary JSON responses. Check the native result.
2. In separate runs request mixed lookup and verdict, a repeated lookup and an unavailable external tool named `external_write`. Check actual provider and tool receipts.
3. Constrain the available budget below the next grading estimate, then retry with a fresh task and enough budget.
4. In the isolated provider, return HTTP 400 with `stream not supported` on the first ordinary model call and accept plain JSON. Have the provider hold grading open while stopping the test Worker. Let the lease expire and run a new Worker on the same database. Inspect the reclaimed request.

**Expected and evidence** Save response modes, safe failure reasons, request counts and usage totals. Valid JSON works, restricted actions cannot dispatch, rejected budget produces no extra grading request, and restored capacity permits a new evaluation. A reclaimed frozen answer retains negotiated JSON mode and does not replay the original tool activity.
