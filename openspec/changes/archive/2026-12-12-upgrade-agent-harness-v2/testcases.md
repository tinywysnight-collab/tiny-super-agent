# Manual End-to-End Test Cases: upgrade-agent-harness-v2

## Shared setup

From the repository root, run `uv sync --locked`. Use the owner role in an empty temporary workspace. Keep the production database, provider credentials and daily Worker pool separate. The named pytest controls create an isolated SQLite store and scripted provider, including controlled failures. Inspect only sanitized request metadata. For interactive steps follow the local startup instructions in `README.md` with the same temporary database selected for both processes. Use a read-only test source. Record task status, model request count and tool receipt order for each case.

## HV2-01 — Virtual evidence files, manifest preview, and `query_saved_result`

Spec scenario: *Large JSON collection produces manifest, per-item files, and queryable access*.

1. Run `uv run pytest -v tests/test_harness_v2.py -k hv2_01`.
2. Confirm a large JSON array returned by an enabled tool produces `<dir>/manifest/<name>.json` and `<dir>/items/<name>/*.txt` in `state["files"]`, returns a concise manifest preview with item sizes and paths, and `query_saved_result` extracts filtered items and dot-path keys cleanly without counting against external `TOOL_LIMIT`.

3. Ask the controlled Agent to `Find mod_7` among ten records. Inspect the response to the first tool call. Confirm it includes the manifest path and the bounded item list. Check that filtering for `state=open` returns mod_7 and leaves an ordered lookup receipt. Record the path, returned item and receipt ID.

## HV2-02 — Visible per-turn budget, gentle wrap-up, and explicit Unverified section

Spec scenario: *Budget status is visible from the first collection turn and synthesis separates unverified claims*.

1. Run `uv run pytest -v tests/test_harness_v2.py -k hv2_02`.
2. Confirm turn 1 and subsequent collection turns carry `[Budget: turn ... | input ...]` in the trailing platform status and not in the system prompt, gentle wrap-up guidance appears before hard stop while tools remain enabled, and forced synthesis explicitly requires an Unverified / Low Confidence section.

3. Open the thread log and compare the last two model requests. Record the remaining budget and check the last request contains no callable tools. Confirm the previous results remain outside the status block.

## HV2-03 — Early Tier-1 tool clearing and Tier-2 compaction with observable `compaction_degraded`

Spec scenario: *Failed Tier 2 semantic compaction records compaction_degraded and continues via Tier 1*.

1. Run `uv run pytest -v tests/test_harness_v2.py -k hv2_03`.
2. Confirm old verbose `ToolMessage` payloads are cleared once usage passes ~55% of the context window, down to ~40%, without firing extra model calls (Tier 1).
3. When Tier 1 still exceeds the Tier 2 threshold and the semantic summary call fails with HTTP 429, confirm `compaction_degraded` is recorded in `run_events` with the error code and the run continues cleanly via Tier 1 deterministic compaction.

4. Send `Run deep check` with the scripted 429 summary endpoint. Open the task log and save the degraded event, its error code and the successful final status. Use HV2-08 to check the success path.

## HV2-04 — Parallel `child_limit=4` and structured findings delegation

Spec scenario: *Four isolated child contexts can run concurrently by default*.

1. Run `uv run pytest -v tests/test_harness_v2.py -k hv2_04`.
2. Confirm a parent calling `delegate_contexts` with 4 briefs without custom `harness_limits` records `child_limit: 4` with zero pending children and carries structured-findings guidance.

3. Start four test Workers, hold each of four independent briefs open and inspect their statuses. Record four running children. Set the explicit child limit to two on a new Agent version and repeat in a new task. Verify the other two wait until a slot is released. Confirm all four return summaries or a visible gap. Use `uv run pytest -v tests/test_harness_execution.py -k isolated_contexts_cap` to repeat the claims deterministically.

## HV2-05 — Changing status preserves the reusable prefix

Spec scenario: *Changing status preserves the reusable request prefix*.

Prerequisites: an administrator account, an isolated workspace database, the API and one Worker started as described in `README.md`, and a model connection whose provider reports cached input tokens.

1. Run `uv run pytest -v tests/test_harness_v2.py -k hv2_05`. Confirm that all collection requests carry the same system prompt and that each request starts with the previous request's history.
2. Sign in, create an Agent with one read-only MCP tool that returns documents, and send: `Read documents A, B, C and D one at a time, then compare them.`
3. Open the execution log and the usage view after completion.

Expected: the run completes, and cached input grows with the conversation after the first few turns. Provider caches are best effort, so individual misses are acceptable. Record the per-turn input and cached input.

## HV2-06 — Clearing happens in stable batches

Spec scenario: *Rewritten history stays stable between clearing batches*.

1. Run `uv run pytest -v tests/test_harness_v2.py -k hv2_06`.
2. Confirm that one batch clears to about 40% of the window, that several later turns reuse the rewritten history unchanged, and that the two latest tool rounds remain intact.
3. In a long live run, open the execution log and compare `compacted_turns` across model requests.

4. Check that the value rises in occasional steps and stays constant between them. Record the sequence. Save the oldest retained turn ID and the two newest call/result groups at each step. Repeat the projection from the full transcript and confirm the same retained boundary.

## HV2-07 — Parent merges reports without a second review

Spec scenario: *Parent merges returned reports without launching another review*.

Prerequisites: an administrator account, an isolated workspace, and an Agent with a read-only repository tool. Start at least three Workers.

1. Run `uv run pytest -v tests/test_harness_v2.py -k hv2_07`.
2. Sign in and send a review request that covers three separate directories, asking the Agent to use a separate context for each.
3. Wait for all children to finish, then open the parent's execution log.

Expected: the parent produces one merged report. Its run contains no `task` call. `read_child_evidence` may appear for consequential findings. Failed or unread slices are listed as unverified. Record parent and child input tokens and durations.

## HV2-08 — Successful compaction preserves complete recent exchanges

Also covers *Overflow items have valid source windows* and *Changing status preserves the reusable request prefix*. Use the fixture owner, temporary SQLite database and controlled HTTP transport in `tests/test_harness_v2.py`.

1. Run `uv run pytest -v tests/test_harness_v2.py -k 'manifest_overflow or semantic_compaction or saved_collection'`. Return 201 records each containing a 100-character body. Inspect the last manifest entry, open its path at its offset and check the first line identifies item 201.
2. Compare the two consecutive raw collection requests after saving ten long records. Remove only the trailing status from the first request. Expect an identical prefix in the second request. Record message roles and lengths.
3. Trigger the 128,000-token context control with four batches of four reads each. Return a short summary with 100 input and 25 output tokens. Check that the user request is still present and both latest assistant calls retain all eight tool responses.
4. Repeat with identical exchanges, then change one old result without changing the number of turns. Expect one cached reuse, then a fresh summary receipt. Record usage and check the 429 control still falls back with a degradation event.

## Matched live replay for HV2-05 and HV2-07

Use an isolated copy with read-only tools, the same model, Skill version and prompt as the authorized reference task `94b13875`. Keep the daily workspace stopped. Use four temporary Workers with a ceiling of four as recorded by the reference task, GLM-5.4 Max and history fraction 0.8.

1. Verify PR #2 still has head `3a69d49` and base `f534ad1`. If the revisions changed, report the mismatch. Do not publish or merge.
2. Submit the original task once. Record the parent and child statuses until all finish. Inspect any resumed parent for further delegation, tool failures and explicitly disclosed gaps.
3. Check the revisions again. Compare reported input, cached input, output, receipt counts and elapsed seconds including child work. Save only aggregate metrics and an assessment of the final answer in the repository. Keep private prompts and reports outside version control.
4. Compare the highest-priority claim to the pinned source. Inspect the corresponding tool result and look for counterevidence, including replacement lines in the same diff. Record any discrepancy separately from execution success. For this revision, compare the old and new external-result instructions in `git diff f534ad1...3a69d49 -- src/agentos/runtime.py`.
5. If the model completed without requesting children, record this and use HV2-09 for the handoff check. Compare the number of children before drawing performance conclusions.

## HV2-09 — An interrupted delegation returns the accepted reports to a replacement Worker

Use the isolated owner workspace with the controlled model from `tests/test_harness_v2.py`. Run `uv run pytest -v tests/test_harness_v2.py -k hv2_07` to reproduce both sizes. No external provider is needed.

1. Submit `Review two slices`. Let the parent request two isolated briefs with tool call ID `split`. Stop that Worker once the parent waits for its children.
2. Return `Finding-0` and `Finding-1` from the two children. Start a replacement Worker on the same database. Inspect the first parent request after resumption. Confirm the tool response has the original ID, carries both findings and contains no invalid-tool error.
3. Repeat with 4,000 extra characters per answer. For a saved collection use `query_saved_result` with `0.answer` and `1.answer` on its handle. Inspect the following model request for both markers.
4. Check every synthesis request. The model can see `read_child_evidence`, while `delegate_contexts` and `task` are absent. Confirm one completed parent answer and no second batch. Record the original ID, the result format and child count. Do not publish private report content.
5. For a live delegated run, compare the checkpoint result to the accepted child answers. Inspect whether the parent read the saved answers or reported a gap. A terminal status alone does not prove delivery.
6. To replay an earlier failure without another model call, run the large HV2-09 control in a temporary test copy with the two accepted reports from the isolated database replacing the generated findings. Use a mock HTTP transport. Check the complete saved raw array against both original answers, then confirm the next request includes the matching answer previews. Record only lengths and match status.
