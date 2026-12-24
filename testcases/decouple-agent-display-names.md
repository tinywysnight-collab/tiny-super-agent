# Manual acceptance: rename an Agent without losing its identity

Use this casebook with the live workspace. Start the isolated API and one Worker using the shared instructions in `testcases/README.md`. Use two windows in the same browser profile, signed in as `owner`. Window A is for conversations. Window B is for Agent configuration. In A and B, enable **Preserve log** in the browser's Network panel. Record request methods, selected response fields and thread URLs. Leave login requests and credentials out of the evidence.

## NAME-01: Resume an older weather task after a rename

**Prerequisites.** An empty QA workspace, a working model and Open-Meteo access. Use the English interface initially.

1. In B, open **Agents**, choose **Create agent**, enter `QA Weather` and set the instructions to `Use web_search with kind="weather" for current conditions. If the city is missing, ask for it and wait.` Keep the **Web** and **Conversation** capability groups enabled and save. Open the detail page and record the ID from `#agent/<id>`, version v1, model and enabled capability groups.
2. In A, open **Router**, use **Mention an agent** to select **QA Weather**, and send `Check the current weather at the venue. Ask me for the city.` Open its task card and wait for **Waiting for your reply**. Record the precise question text. In the response to `GET /api/threads/<thread_id>` record the task `id`, `thread_id`, `agent_id`, `version` and `question_id`. Save the messages and first run's execution events for comparison.
3. In B, edit just the instructions by appending `Include the observation time.` Save and check that the version becomes v2. Edit again, append `Include the temperature unit.`, save and check for v3. In A the task must still be waiting on v1.
4. In B, change only the name to `QA Travel` and save. Inspect the write request: `PATCH /api/agents/<id>` carries the name. The list and detail page show **QA Travel**, v3, and the same instructions, model and tools as immediately before the rename. Open Edit and save the same name again. Reopen the detail page and confirm v3.
5. In A, open the task again first from its Router card and then from **Tasks**. The card, task list and thread show **QA Travel**. The published user message still says `@QA Weather`. The question and all earlier event payloads match step 2. Check the five recorded identifiers, including the v1 binding and the pending question ID.
6. In the pending question, submit `Shanghai`. Wait for **Completed**. Expand **Tool calls** and **Execution log**. The accepted weather call names Shanghai and shows an actual observation. The new run links back to the recorded question ID. The thread no longer has that pending question. The task, thread, Agent ID and bound v1 are unchanged.
7. Start an unsent draft `Keep this draft` in the same thread. Switch the account language to Simplified Chinese and back to English. The draft, URL and user-assigned Agent name remain the same. In each language check the list, detail, Router card and mention menu show the current name. For a reproduction of the archived Chinese input, use the Simplified Chinese spelling of Shanghai in a separate fresh waiting task. One way to obtain the exact string is to evaluate `String.fromCodePoint(0x4E0A, 0x6D77)` in a browser console and copy the result into the question.

**Evidence.** Keep the five identifiers, the original and resumed run IDs, version history, both name-only saves' resulting versions, before/after event excerpts, the accepted weather receipt and language-switch screenshots.

## NAME-02: Save name and configuration together and handle invalid input

**Prerequisites.** Complete NAME-01. In B open **QA Travel** at v3. A second editor in A must have permission to edit the same Agent.

1. Open Edit in A and B before making changes. In B change the name to `QA Field`, append `End with a one-line summary.` to the instructions and save once. The detail page now shows both changes and exactly v4. Record the ID and returned definition.
2. In A's still-open edit form change only the name to `QA Field West` and save. Inspect the outgoing name-only PATCH. Reopen Edit. The newer summary instruction from B must still be present and the version must still be v4.
3. Clear the name and try to save. Record the validation feedback. Reload the detail page. It still reads **QA Field West**, v4. To check the atomic API failure as well, open DevTools on this QA page and run the following, replacing the example ID with the recorded Agent ID.

   ```js
   const fieldId = "REPLACE_WITH_RECORDED_ID"
   const definition = (await (await fetch("/api/agents")).json()).find(a => a.id === fieldId)
   const invalidSave = await fetch("/api/agents/" + fieldId, {
     method: "PUT",
     headers: {"Content-Type": "application/json", "X-Workspace-Request": "1"},
     body: JSON.stringify({name: "Should not be saved", instructions: definition.instructions,
       tools: ["missing_test_tool"], model: definition.model})
   })
   console.log(invalidSave.status)
   ```

4. Expect HTTP 422. Reload **Agents** and the original thread. The effective name is **QA Field West**, the definition is still v4 and the thread retains v1. For a cross-workspace check on a disposable database run `uv run pytest -v tests/test_workspace.py::test_rename_by_id_is_scoped_and_idempotent`. Its fixture attempts a name-only update for an Agent in another workspace and checks the 404 response and the accessible Agent's unchanged configuration.

**Evidence.** Save the v3/v4 IDs and versions, PATCH body, failed combined-save status, persisted settings and the named fixture outcome if run.

## NAME-03: Route a selected mention, a typed mention and a reused name

**Prerequisites.** NAME-02's Agent still has the unique name **QA Field West**. Use A for Router and B for editing. Record the initial **Tasks** count.

1. In A select **QA Field West** from the mention menu. Type `Report the QA result.` after the selected mention. Move the caret to the start and type `Please forward to: ` incrementally. Keep this draft unsent.
2. In B rename that Agent to `QA Travel West`. Create a second Agent named `QA Field West`, with instructions `Reply with a brief acknowledgement.` Save and record its different ID. Do not reselect the mention in A.
3. In A send the existing draft. Inspect the POST to `/api/tasks`. Its `agent_id` is the **first** ID, and the task card shows the first Agent's current name, **QA Travel West**. Open the mention menu again and compare both names and candidates.
4. In an empty Router composer, type `@QA Field West Report the QA result.` by hand without selecting a suggestion. Send. The task belongs to the **second** Agent. In B rename that second Agent to `QA Travel West`. Open each detail by ID. Both show the same valid name and their respective configurations.
5. Record the tasks count again. Type `@QA Field West Report the QA result.` by hand and send. Expect the unknown-name prompt. Clear the composer, hand-type `@QA Travel West Report the QA result.` and send. Expect **Choose a specific agent.** Both attempts leave the count unchanged. Select one entry from the menu and submit; inspect the ID to distinguish the entries.
6. In B restore the second Agent's unique name **QA Field West**. In A type `Forward @QA Field West please. Also `, then select a mention of the first Agent from the menu. Delete only that selected token. Send the remaining text. Inspect the outgoing body: it omits the explicit `agent_id`. The remaining hand-typed mention resolves to the second Agent's current ID.

**Evidence.** Capture both IDs and names, the request body and resulting task ID for each accepted send, the two rejection messages and task counts. For ID-only legacy event rendering, `uv run pytest -v tests/acceptance_ui.py::test_agent_rename_across_windows_preserves_selection_and_history` creates that historical event and checks that it displays the recorded ID after the rename.

## NAME-04: Retry automatic selection after the candidate's name and version change

**Prerequisites.** Use an isolated workspace with at least two Agents. Switch its single Worker to the interactive model as described in `testcases/README.md`. Keep the model terminal visible. These receipts come from the controlled model.

1. Create `QA Select` with instructions `Prepare meeting agendas.` Record its ID and v1. In Router send `Prepare a short agenda for tomorrow's meeting.` without mentioning or selecting an Agent. Record the new task and thread.
2. At the routing model prompt enter `http 503`. Open the task. Confirm the selection failed before an Agent version was bound. In B edit **QA Select**, change the name to `QA Select New`, add `Always include the meeting date.` to the instructions and save. Confirm v2.
3. In A, in the same failed thread, send `Retry`. At the routing prompt enter `say RECORDED_ID`, substituting the exact v1 Agent ID. At the following execution prompt enter `say QA agenda ready.` Check the reply appears in the original thread, a new run is recorded, and there is still only one task for this request.
4. In **Execution log**, compare the routing decision and the assignment. The selection snapshot uses the original candidate ID, name **QA Select** and v1. The assignment is to that ID and v1. The current thread heading shows **QA Select New**. The controlled fixture can be repeated with `uv run pytest -v tests/test_route_recovery.py::test_retry_failed_selection_uses_original_candidate_snapshot`.

**Evidence.** Save the original failure, both run IDs, selection/assignment event data and the completed thread response.

## NAME-05: Upgrade a disposable v3 Agent and resume its v1 task

**Prerequisites.** Start a **fresh, disposable** QA environment with its own API and Worker using the shared setup. Repeat NAME-01 steps 1 through 3 only. The resulting Agent is still named **QA Weather**, its latest definition is v3, and its thread is still waiting on v1. Record the five identifiers and latest name. Run all commands below in the QA terminals with the database path from that setup.

1. Stop the QA Worker and QA API with Ctrl+C. Confirm that `AGENTOS_DB` targets your disposable schema inside PostgreSQL `agentos_test`, then simulate the pre-`display_name` table layout inside that disposable schema:

   ```zsh
   uv run python - <<'PY'
   import os, psycopg
   from agentos.db import assert_test_database_dsn
   dsn = os.environ["AGENTOS_DB"]
   assert assert_test_database_dsn(dsn)["dbname"] == "agentos_test"
   with psycopg.connect(dsn, autocommit=True) as conn:
       conn.execute("ALTER TABLE agents DROP COLUMN IF EXISTS display_name")
       cols = [r[0] for r in conn.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = 'agents'").fetchall()]
       assert "display_name" not in cols, cols
   PY
   ```

2. Verify that `display_name` is absent. Run `uv run agentos init` against the same `AGENTOS_DB`, restart the QA API on its original port and restart the QA Worker against the same database. In B sign in and open the recorded `#agent/<id>`. Expect **QA Weather** from the latest version and v3. **General Agent** is still present. In A open the saved thread and confirm v1 and the original pending question ID.
3. Rename the Agent to `QA Travel`, save twice and confirm the same ID and v3. Run `uv run agentos init` again with the same QA database. Refresh B. It still shows **QA Travel**. In A answer `Shanghai` on the original question and wait for the weather receipt. Compare the task, thread, Agent ID, v1 and referenced question ID with your saved values.
4. Run `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run pytest -v tests/test_workspace.py::test_upgrade_agent_names_from_latest_version_once` for an independent check using three distinct version-name snapshots. The fixture asserts the latest name is used initially and all historical names, old task references and foreign keys survive. For the browser E2E wheel and built-in tool check, run `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python tests/acceptance_tool_wheels.py --builtins-only` from the repository root with the live model, internet access and Chrome.

5. If repeating the original engineering acceptance, run the project checks from the repository root: `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/`, `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` and `uv build`. Record each exit status and the reported coverage alongside the live evidence.

**Evidence.** Save the schema output before and after initialization, original IDs, v3 display name across the second initialization and the resumed weather receipt. Mark any external service interruption separately.

## Archived scenario coverage

| Archived spec scenario | Manual case |
| --- | --- |
| Rename an Agent in an existing workspace | NAME-01, NAME-05 |
| Change the name and execution configuration together | NAME-02 |
| Duplicate names and names that fail existing validation | NAME-02, NAME-03 |
| Resume a waiting task after renaming its Agent | NAME-01, NAME-05 |
| Select a candidate before a rename and submit after it | NAME-03 |
| Rename during automatic dispatch or a retry | NAME-04 |

The two source specs and historical verification report are under `openspec/changes/archive/2026-12-09-decouple-agent-display-names/`. Record the actual outcomes of your own run alongside the case IDs.
