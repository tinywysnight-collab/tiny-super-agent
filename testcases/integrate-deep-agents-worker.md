# Manual acceptance for the Deep Agents Worker

Run commands from the repository root. Use the isolated workspace setup in `testcases/README.md` (port 5194). Keep the API running and use **one** foreground Worker on the same `AGENTOS_DB`. Its account needs write access to the adjacent checkpoint directory. Use two owner windows, an independent browser profile for `teammate`, and another for `outsider`. Start with the real GLM-5.4 provider and working GitHub and Open-Meteo access. Cases that specify the interactive model use `testcases/model_fixture.py` and the Worker settings in the shared setup.

As owner, use **Agents → Create agent** to create `QA Weather` with **Current weather** only and instructions `Use the weather tool. If the city is missing, ask the user and wait.` Create `QA Reader` with **GitHub README** only and instructions `Read only the requested public README. Cite the source and say when the requested steps are absent.` Save both. Start tasks by selecting their names from the Router mention menu. At each checkpoint, record the thread URL and bound version. For identifiers, inspect the Network response for `GET /api/threads/<thread_id>`. Use the collapsed **Tool calls** and **Execution log** sections for receipts and run details. Record the case ID, mode (live or controlled), exact input, observed result and pass/fail for each run.

## ENG-01 — Release a slot, replace the Worker and resume the original task

1. In the first owner window send QA Weather: `Check the current weather at my venue. Ask me for the city before you look it up.` Open its card. At **Waiting for your reply**, record thread ID, Agent ID, bound version, `question_id`, number of questions, **Model requests** and **Model receipts**. Leave the city unanswered.
2. Stop only the QA Worker with Ctrl+C. Refresh the weather thread. Check the same question is shown once with the same ID and unchanged counts. In the same Worker terminal run `uv run agentos worker` with the original environment.
3. In the second window send QA Reader: `Read https://github.com/pallets/flask and report the installation instructions documented in its README. If there are none, say so and cite the source.` Wait for **Completed**. Record its successful `github_readme` receipt, repository, source URL, text coverage and the documented steps or absence. Check the weather task is still waiting.
4. In the first window answer `Shanghai` once. Check that the same task has one accepted answer, one resumed run and one successful `weather` receipt. Compare the final city, temperature, unit and observation time to the actual receipt. Refresh both threads and return to **Tasks**. Expect the two original tasks, separate histories and bound versions. Counts increase only for the calls made during execution.
5. For the released pilot's setup check, initialize another fresh QA database following `testcases/README.md` and open it on a free port. Before creating anything, sign in and confirm one General Agent and no tasks. Record the QA database filename and a screenshot. The original deployment and rollback locations are recorded in the change's `tasks.md` and project `README.md`.

**Evidence:** Both thread URLs, the unchanged question ID, Worker restart point, task counts before/after answering, weather receipt and README receipt with their run IDs.

## ENG-02 — Select, type and retry answers across windows

1. As owner start two separate QA Weather tasks with `Ask me to choose a format using ask_user. Offer exactly CSV, JSON and XLSX, then wait for my selection.` Wait for both, record their distinct question IDs as A and B. Open A in both owner windows and invite `teammate` using the thread's invitation control. To reproduce the question exactly, switch to the interactive Worker before creating A and B and answer the first model request in each with `calls [{"name":"ask_user","args":{"text":"Which format?","options":["CSV","JSON","XLSX"]}}]`. If that Worker asks for a final response after a choice, enter `say Format recorded.`.
2. Refresh A, switch interface language using the account menu, and compare its three option texts and IDs. Use the teammate profile to open A. Open DevTools Network and retain the request log. Select **JSON** once. In the other windows A's buttons disappear and the teammate's one `JSON` answer is visible. B still has its original pending question.
3. In the teammate profile replay the accepted POST to A using the same thread path, JSON payload (including its original request and question IDs) and headers. Use the browser's **Copy as fetch** then execute the copied request in that same profile. Reopen A. Verify one accepted reply and only one resumed run. In the outsider profile open A's URL and try the same target using an authenticated same-origin request from the outsider session. Expect 404, and no new reply or run. Do not transfer session cookies between profiles.
4. As owner type `Parquet` in B's original question and send once. Verify B resumes with that exact text and A remains unchanged. Start a third task with `List A, B, C in your answer as ordinary text and finish without asking a question.` Its list appears as conversation text. With the interactive model, `say A, B, C.` reproduces this directly. Also send a text-only question with `calls [{"name":"ask_user","args":{"text":"Which format?"}}]`; verify free text can answer without any option buttons.
5. Restore English if desired. Capture both question IDs, the two submission responses, the author of each accepted answer, each task's resumed run count and the outsider response.

## ENG-03 — Keep a queued instruction and a targeted answer separate

1. Use the interactive model as owner and start a QA Weather task with `Ask which city to check.` Hold its first model prompt open. While the run is still executing, send `Please use Celsius` from the same thread. Then enter the following in the model terminal:

   ```text
   calls [{"name":"ask_user","args":{"text":"Which city?","options":["Shanghai","Singapore"]}}]
   ```

2. When the question appears, note its ID and select **Shanghai**. On the next model prompt enter `say City received. I will use Celsius.` Confirm the thread's messages include the original supplement and the separate answer. Repeat the sequence in a fresh task, typing `Singapore` as a custom answer.
3. To inspect the exact messages delivered internally on replay, run `uv run pytest -v tests/test_deep_worker.py::test_question_answer_and_queued_context_survive_retry`. This uses temporary databases and drives both answer paths through the graph. Inspect the named test's assertions and result: the question tool receives only the selected or typed text and the model receives the earlier supplement once as a distinct message after restoration.
4. Save both browser question IDs and timelines, plus the test node IDs and results. A confirmation fabricated by the interactive model alone does not establish the tool's input.

## ENG-04 — Inspect the runtime tool set, files, subagents and receipts

1. In **Agents**, edit QA Weather and inspect the business-tool choices. Its saved version grants weather only. File operations, shell, task planning and long-term memory are not configurable business tools. Start a task with the interactive model. Save the offered tool names printed by the fixture: expect weather, `ask_user`, thread file tools and general-purpose subagent execution (`task`). Check GitHub, shell execution, cross-task storage and the planning tool are absent.
2. On successive model prompts in that thread enter the following, one line per prompt. The child request occurs after the `task` tool call. If the child would predict the marker, use its read receipt as the evidence.

   ```text
   calls [{"name":"write_file","args":{"file_path":"/receipt-check.txt","content":"river-lantern-42"}}]
   calls [{"name":"read_file","args":{"file_path":"/receipt-check.txt"}}]
   calls [{"name":"task","args":{"subagent_type":"general-purpose","description":"Read /receipt-check.txt and confirm its content."}}]
   calls [{"name":"read_file","args":{"file_path":"/receipt-check.txt"}}]
   say Child inspection complete.
   say File inspection complete.
   ```

3. Inspect the thread response and receipts. Correlate each framework result to its run, model turn and call ID, including the settled delegation. The receipts contain bounded, non-content metadata. They exclude file contents, the delegation brief and the child's answer. Refresh and check the unique-call total stays constant.
4. Start a fresh task with the same Agent, request `read_file` on the same virtual path, then on a known host-only file path containing a harmless QA marker created under the QA directory. Both reads should lack the original contents. Try a README read in the weather-only task and a repository write request in a Reader task. The grants and receipts should show neither a successful unauthorized read nor a repository mutation.
5. For nested interruption, failed file calls and superseded/duplicate model or tool events, run `uv run pytest -v tests/test_deep_meter.py tests/test_engine_checkpoint.py`. Inspect the cases that repeat a superseded receipt, reject a late completion and meter a delegated interrupt. Check each accepted call counts once, separate sent requests retain their IDs, missing usage stays marked, and a stale result cannot replace the delivered evidence. Save the case names and results alongside the browser's run/call IDs.

## ENG-05 — Reuse and refresh the correct README, including failures

1. Use a live QA Reader task to read the Flask README as in ENG-01. In its original thread send `Use only the saved pallets/flask README to quote the documented installation steps; if they are missing, say so.` Confirm a cited answer or a scoped statement of absence. Count zero new successful GitHub reads and no request for the repository again.
2. Send `Use only the README, but first read the pallets/flask README again from GitHub. Now answer the same question.` Confirm one additional read. Compare the source and steps to the new receipt. Repeat snapshot-only and explicit-refresh messages using equivalent prompts in Simplified Chinese. Record the read-count deltas (0 then 1) for each language.
3. Ask about `docs/guide.md` as a **file in the original Flask repository**. Inspect the resulting request or evidence reuse: the target remains `pallets/flask`. Next explicitly request `Read the README of the repository named docs/guide.md.` This changes the authorized target even if the named repository does not exist. In a new controlled Reader task ask only for Flask but respond to its model prompt with `calls [{"name":"github_readme","args":{"repo":"pallets/click"}}]`. Check the mismatched call is refused or asks for clarification before any read of Click.
4. In a new Reader task request `https://github.com/pallets/agentos-qa-nonexistent-7ae9cb` (first confirm the test repository is still absent). Distinguish the failed read in **Tool calls** from a successful receipt missing installation steps. Change the target explicitly to Flask on the same thread; the new successful receipt and earlier failure remain identifiable.
5. For repeatable README contents, run `uv run pytest -v tests/test_tool_history.py::test_readme_receipt_preserves_returned_text_and_extent tests/test_repository_scope.py tests/test_readme_grounding.py::test_snapshot_missing_steps_complete_with_source tests/test_readme_grounding.py::test_readme_source_and_freshness_in_the_worker`. Inspect the specific cases for content at the end of a full document, clipped excerpts, explicit shorthand and the changed snapshot. Check that a document command occurs verbatim in the selected evidence, and an excerpt only supports a conclusion about its recorded portion. Save the source URLs, text extent, before/after counts and fixture outcomes.

## ENG-06 — Reuse a weather reading and enforce a wheel grant by version

1. On QA Weather use the interactive model, ask `Compare current Shanghai and Singapore weather.` At consecutive model prompts, call weather with Shanghai's Simplified Chinese name, then `Shanghai, China`, then `Singapore`. Use the shell expression `python3 -c 'print(chr(0x4e0a)+chr(0x6d77))'` to obtain the first input. For each call use the fixture shape `calls [{"name":"weather","args":{"city":"Shanghai, China"}}]`. Return `say Weather lookup complete.`
2. Compare the locations actually returned by geocoding. For the two Shanghai spellings resolving to the same place, expect one underlying forecast and one successful receipt. Singapore has a separate receipt. In the same thread, send `Get a fresh Shanghai observation now.`, call weather again, then finish the turn. Check this later turn has a new receipt even if the measured temperature is unchanged.
3. Use the two-Worker wheel procedure in `testcases/distribute-tool-wheels.md` to publish the example time-zone wheel in an isolated QA database. Before granting it to an Agent, create a weather-only thread and record its version. Enable the published time-zone tool on a new version of that Agent and open a new thread on that version.
4. In each thread send `Convert 2026-01-12 09:00 Asia/Shanghai to America/New_York using the time-zone tool.` The new version should show one real conversion receipt with **2026-01-11 20:00** in New York. The older version and its inline general-purpose helper have no wheel grant. Use `uv run pytest -v tests/test_deep_graph.py::test_parent_and_child_run_only_authorized_wheel` for a forced parent/inline attempt in each version. Save the two version IDs, receipts, per-tool counts, and test result.

## ENG-07 — Resume pre-upgrade state and inspect lease recovery

1. From the repository root run `uv run pytest -v tests/test_deep_worker.py::test_legacy_readme_initialized_once_without_reading_again tests/test_deep_worker.py::test_checkpoint_resumes_with_new_worker_and_preserves_question tests/test_engine_checkpoint.py`. These isolated fixtures create the exact checkpoint/lease states; inspect their setup and assertions alongside the terminal output.
2. For the README fixture verify the seeded, pre-engine thread's existing receipt is restored once and no new read occurs. For the pending-question branch, inspect the fixture in `tests/test_deep_worker.py` and the checkpoint tests: the original question ID survives replacement, one valid answer resumes its thread, the accepted checkpoint advances, and a stale lease cannot publish a replacement answer. To replay a legacy pending weather thread in the UI, use ENG-01 and prepare it as described below.
3. For the legacy weather branch, start with a fresh disposable QA database and the Worker stopped. Create QA Weather as described above. As owner, assign it just one task: `Check my venue weather; ask which city.` Copy the queued thread ID from its URL. In a terminal with the QA database environment, set `export QA_THREAD_ID=...` to that ID and run the legacy producer below. This finishes the first run with a saved question and no engine checkpoint, like the pre-upgrade Worker.

   ```sh
   uv run python - <<'PYTHON'
   import os
   from pathlib import Path
   from agentos.store import Settings, Store

   settings = Settings.environment()
   assert settings.database.resolve() == (Path(os.environ['AGENTOS_QA_DIR']) / 'workspace.sqlite3').resolve()
   store = Store(settings)
   job = store.claim()
   assert job and job['thread_id'] == os.environ['QA_THREAD_ID'] and job['checkpoint_ref'] is None
   store.finish(job, 'waiting', 'Which city?')
   PYTHON
   ```

   Refresh the thread, record its question ID and Agent version, submit `Shanghai` once, and restart the ordinary QA Worker. Check for one real weather lookup on the original version and no second question. Reopen the thread and count one copy each of the question and of the answer.
4. Record fixture names and results separately from any UI run. To repeat live acceptance with owned temporary services, run `uv run python tests/acceptance_tool_wheels.py --builtins-only`. Use the receipt IDs printed by that run as evidence.

## Archived scenario coverage

| Archived scenario | Cases |
| --- | --- |
| Weather lookup and tool-call evidence | ENG-01, ENG-06 |
| Answer from a public README | ENG-01, ENG-05 |
| The model requests a repository the user did not specify | ENG-05 |
| Distinguish a file in the bound repository from a new repository shorthand | ENG-05 |
| Source material or a tool is unavailable | ENG-05 |
| Check steps against a specific saved README snapshot | ENG-05 |
| Use only the README and refresh it first | ENG-05 |
| Disabled tools and write operations | ENG-04, ENG-06 |
| Old and new versions use the same time-zone wheel | ENG-06 |
| Inspect the configuration and the tools actually offered to the model | ENG-04 |
| Run a short task with the pilot engine configuration | ENG-01, ENG-04 |
| Restart the Worker while waiting | ENG-01 |
| Multiple questions await answers in the same workspace | ENG-02 |
| Continue a task created before the upgrade | ENG-07 |
| Choose a suggested answer or type a custom reply in the original conversation | ENG-02 |
| Deliver a queued supplement separately from the answer | ENG-03 |
| Duplicate events and superseded execution | ENG-04, ENG-07 |
| Inspect framework file tools and actual subagent execution | ENG-04 |

