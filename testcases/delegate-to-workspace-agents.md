# Manual acceptance for delegation to workspace Agents

Use the disposable workspace, accounts and model instructions in `testcases/README.md`. Open the default English UI as `owner`, use an independent profile for `teammate` and a third for `outsider`. Start exactly one foreground Worker against the QA API's database. DEL-01 uses GLM-5.4, GitHub and Open-Meteo. DEL-03 through DEL-07 use the interactive model so the tester controls the order of tool calls; their successful business-tool receipts still come from the real adapters. Run each case in a new task. Restart the QA Worker with the same database when switching model modes. Use an otherwise idle workspace to reconcile usage deltas.

Create these Agents as owner under **Agents → Create agent**, saving each before creating the next. Use the model configured for this QA workspace. Copy the Agent IDs from their detail URLs. Substitute the actual IDs for `GITHUB_ID`, `WEATHER_ID` and `NOTES_ID` in fixture input. In the model terminal enter **one line per model request**. Match the next request to the correct Agent, enabled tools, or the requested JSON shape before answering. In the browser, expand **Tool calls** and **Execution log** at the bottom of the relevant parent or child thread.

| Agent | Instructions | Tools | Subagents |
| --- | --- | --- | --- |
| QA Weather | Get the venue's current weather using the weather tool. Ask for the city if it is missing. | Current weather | Empty |
| QA Reader | Read the specified public README and cite it. Give the documented installation instructions or say when they are absent. | GitHub README | Empty |
| QA Project | Assign independent work by specialty. Arrange weather even if the city is missing. Combine the results here. | None | QA Weather and QA Reader |

Record a row per case with model mode, login, locale, parent URL, child URLs, bound Agent versions, status, receipt/run IDs, expected versus observed result and verdict. Use the actual time and temperature from the observed receipt in comparisons. A support command that drives a fixture supplies separate evidence from a live GLM or hand-operated browser run.

## DEL-01 — Run two specialists with one Worker and collect one grounded answer

1. Record **Tasks** counts and workspace usage. In Router mention **QA Project** alone and send: `Prepare tomorrow's demo. Get the current weather at the venue; ask me which city. While awaiting my answer, read https://github.com/pallets/flask and report the README's installation instructions, or state their absence and cite the source.` Open the single new task card. Save the parent thread URL P.
2. In **Delegated tasks**, wait for the Weather question. Leave it pending. Confirm Reader completes with the same one Worker. Open Reader's details and its `github_readme` receipt. Record the repository, source URL, whether the text is complete or excerpted, and the installation passage or its absence. A command for running a project is distinct from an installation step. Click **Back to parent task**. Weather's question is still actionable.
3. In P's **Thread members** invite `teammate`. Open P as teammate and confirm the same pending question. Stop the sole QA Worker with Ctrl+C. Refresh both windows. Reader remains completed, and Weather still has the same question. As teammate, respond **on the Weather card** with `Shanghai`. For the historical localized-input variation use the Simplified Chinese name for Shanghai. Record which input you used.
4. With the Worker stopped, inspect the owner's parent window without refreshing, then refresh. The card shows the accepted text and teammate's name; the old question is no longer actionable. Reader's result is intact. With outsider signed in separately, open P and the direct child URL. Their detail requests should return 404 and reveal no task. Keep the membership and browser evidence separate from provider receipts.
5. Restart the Worker against the same QA database. Weather resumes and produces one actual weather receipt. Expect one consolidated final answer on P. Compare its README finding and source with Reader's receipt and its city, observation, number and unit with Weather's receipt. Router and **Tasks** contain just one additional top-level task. Each child has a separate detail URL under P.
6. In **Usage by assignment** inspect parent, Reader and Weather model requests, tool counts, reported tokens and priced coverage. Attribute each of the two business calls to its child and the synthesis request to the parent. Compare their sum to the root total and the workspace delta; retain any partial/unpriced indicator. After a refresh, final-message count and usage totals stay unchanged. Save the breakdown, both receipts and P's final message.

## DEL-02 — Configure a reusable, version-bound child set and reject invalid selections

1. Create `QA Project Two`. Observe its empty **Subagents** selection. Select only QA Reader and save. Open the original project and confirm both children remain selected. Change **Account → Language** to Simplified Chinese, open both edit forms, and confirm the controls are translated while the user-created names and selections are preserved. Return to English. In a new Project Two task send `Please just say hello.`; a direct reply yields no delegated card, delegation call or delegation charge. With the interactive model enter `say Hello.` for a deterministic direct reply.
2. On a new QA Project task dispatch both children as in DEL-01. Record parent and child version numbers when the cards first appear. Rename QA Reader to `QA Repository` and check both parents still select the original child ID. In the original parent's **Edit** form remove Weather, then save. The new parent version excludes it; a pending task dispatched before saving still shows its bound parent version, both children and its original Weather question.
3. On a task bound to the **new** parent version use the interactive model to request the removed child. Enter `calls [{"name":"delegate_to_agents","args":{"assignments":[{"agent_id":"WEATHER_ID","brief":"Check the venue."}]}}]` after substituting the ID. Inspect the task status/log for the invalid delegation. The request creates no child and makes no weather call.
4. In DevTools inspect the successful `PUT /api/agents/<parent-id>` from editing this QA Agent. Replay its JSON in the owner's QA profile with `delegate_ids` containing the parent's own ID, and then an unknown ID. Expect 422 both times. Refresh the saved definition; the previous valid selection remains. For an actual foreign-workspace ID and a pre-feature version with no stored selection run `uv run pytest -v tests/test_delegate_configuration.py tests/test_delegation_queue.py::test_upgrade_keeps_existing_standalone_task`. Record case names, both rejection statuses, stable Agent IDs and old/new version bindings.
5. Restore both child selections on QA Project for the remaining cases. To inspect binding at the exact moment between dispatch and a child claim, run `uv run pytest -v tests/test_workspace_delegation_graph.py::test_async_delegation_resumes_original_parent_after_children`. Inspect the assertion for the child execution version after its Agent is edited and the expected old grant. Also run `uv run pytest -v tests/test_workspace_delegation_graph.py::test_delegated_brief_cannot_introduce_repository`; a model-authored brief naming another repository grants no access. Keep each fixture result alongside the UI evidence.

## DEL-03 — Route a mixed delegation and question; challenge the final answer

1. Switch to the interactive model and send the DEL-01 request to a QA Project version with both children enabled. On its first model request enter the following after substituting the Reader ID:

   ```text
   calls [{"name":"delegate_to_agents","args":{"assignments":[{"agent_id":"GITHUB_ID","brief":"Read the public Flask README and report its installation instructions or absence."}]}},{"name":"ask_user","args":{"text":"Which city hosts the demo?","options":["Shanghai","Singapore"]}}]
   ```

2. At the subsequent JSON routing request return `say {"routes":[{"agent_id":"WEATHER_ID","brief":"Look up venue weather after the city is supplied."}]}` with the actual Weather ID. Expect two child cards and the original city question/options on Weather. Reader can proceed immediately.
3. At Reader's prompt enter `calls [{"name":"github_readme","args":{"repo":"pallets/flask"}}]`. Open the returned receipt, note the source, excerpt flag and text. Choose a command absent from it. For example, when absent, enter `say The README says to run pip install qa-demo-nonexistent-package.` on the next Reader prompt.
4. At the JSON extraction prompt enter `say {"quotes":[],"subject":"installation instructions"}` if the recorded text contains none. Otherwise copy a **verbatim** installation passage into `say {"quotes":["EXACT PASSAGE"]}`, escaping any embedded JSON quotes. Reader's final answer and card must report a checked finding with the actual URL. An excerpt can establish absence only from the part read. Neither surface should repeat the invented command. To force complete, truncated and positive evidence variants, run `uv run pytest -v tests/test_workspace_delegation_graph.py::test_parent_checks_child_installation_claim_against_readme`.
5. Click **Shanghai** on Weather's card. Enter `calls [{"name":"weather","args":{"city":"Shanghai"}}]` at the Weather prompt. Read the receipt and finish that child with `say` followed by the actual city, temperature and units. At the final parent prompt deliberately give a contradictory result, e.g. `say Shanghai 99 degrees Celsius.` if the receipt differs. Check that P publishes exactly one final answer with the actual weather, checked README finding and source. Record both receipts, Reader's checked text and the parent's answer after refresh.
6. Repeat the mixed first turn in a new task with the question `Which presentation format?`, options `Slides` and `Notes`, and Reader delegated. At routing return `say {"routes":[{"agent_id":null}]}` so the question stays with the parent. Finish Reader using steps 3–4 and pick **Slides** in P. Repeat once with the order reversed. Each parent should continue once both inputs are ready, show the member's choice, and retain Reader's accepted source. Record which ordering you ran.

## DEL-04 — Preserve a successful sibling when a real business tool fails

1. As owner using the interactive model, send QA Project: `Read https://github.com/pallets/flask for installation instructions. Also check Shanghai's current weather.` Open P. In its model request submit the batch with actual IDs:

   ```text
   calls [{"name":"delegate_to_agents","args":{"assignments":[{"agent_id":"GITHUB_ID","brief":"Report the Flask README installation steps or their absence."},{"agent_id":"WEATHER_ID","brief":"Check current Shanghai weather."}]}}]
   ```

2. In Reader's prompt call `github_readme` for `pallets/flask` as in DEL-03. Finish with the observed finding and URL; for the extraction request use the actual verbatim quote or `say {"quotes":[],"subject":"installation steps"}`. Record the successful receipt. In the parent, Reader's completed card should include this checked finding.
3. At Weather's model prompt enter `calls [{"name":"weather","args":{"city":""}}]`. The invalid city reaches the actual adapter. Open Weather's details and inspect **Tool calls**: expect name `weather`, empty city, failed status and a safe `tool_failed` result. Record the receipt ID.
4. On the synthesis request enter `say Everything succeeded. Shanghai 99 degrees Celsius.` The parent should be visibly failed/incomplete. Its final message includes the verified Reader finding and URL and identifies the unavailable Weather result. The fabricated temperature must be absent. Refresh P and verify the failed and successful receipts and final answer persist. Record both states.

## DEL-05 — Target two pending questions; retry the accepted message

1. With the interactive model, ask QA Project `Confirm the host city and the presentation format separately, then summarize my choices.` Delegate with the actual two IDs:

   ```text
   calls [{"name":"delegate_to_agents","args":{"assignments":[{"agent_id":"WEATHER_ID","brief":"Collect the host city."},{"agent_id":"GITHUB_ID","brief":"Collect the presentation format."}]}}]
   ```

2. On Weather's prompt enter `calls [{"name":"ask_user","args":{"text":"Which city?","options":["Shanghai","Singapore"]}}]`. On Reader's prompt enter `calls [{"name":"ask_user","args":{"text":"Which format?"}}]`. Confirm two actionable child questions in the parent. Save both child URLs and question IDs from the parent thread response. Invite teammate to P.
3. As teammate, open P in a separate browser profile, select DevTools **Network → Fetch/XHR** and enable **Preserve log**. Select **Shanghai** on the Weather card. Finish the Weather run with `say Venue confirmed as Shanghai.` The Reader question remains actionable.
4. Inspect the teammate's accepted `POST /api/threads/<weather-thread>/messages` response (200). Record the exact request payload. From the **same teammate profile**, replay the original request with DevTools **Copy as fetch**. Alternatively use the browser console below, replacing the thread ID and both identifiers and keeping the original answer text. Check the second response is 200.

   ```js
   await fetch("/api/threads/WEATHER_THREAD_ID/messages", {
     method: "POST",
     headers: {"Content-Type": "application/json", "X-Workspace-Request": "1"},
     body: JSON.stringify({request_id: "ORIGINAL_REQUEST_ID", question_id: "ORIGINAL_QUESTION_ID", text: "Shanghai"})
   }).then(response => response.status)
   ```

5. Refresh P as owner. The Weather card shows teammate as author and the accepted city. Open the Weather child: expect one member answer and two runs in this case (question, resumed answer). Return to P and compare Reader's pending ID with the one saved before the retry.
6. On Reader's **child card** as teammate type `Slides` and submit. Answer its model prompt with `say Format is Slides.` and finish the parent with `say Venue: Shanghai. Format: Slides.` Expect both cards to complete and one final delivery in the original parent. Save the replay statuses, two question IDs, author, run counts and final message. Check the labels after a locale switch and that the accepted answer remains verbatim. In a fresh repeat, send `Use short sentences.` from the general parent composer while both children wait. Check the supplement appears on P and both question IDs still await targeted answers. Complete the two child cards as above; after the batch synthesis, answer the separate supplement prompt with `say Understood.`.

## DEL-06 — Use a repository supplied to the parent and retain the child's draft

1. As owner create `QA Notes` with `Write a demo introduction.`, no tools and no children. Create `QA Editor` with the **GitHub README** tool, **QA Notes** as its one child, and `Delegate the introduction and read the repository confirmed by the member yourself.` Start an interactive-model task: `Delegate the demo introduction. Read the README's installation steps yourself. Ask me which repository to use.` Leave out the repository name.
2. Substitute the actual Notes ID in the mixed call below. On the routing request enter `say {"routes":[{"agent_id":null}]}`. At Notes' prompt enter `say Welcome to our demo.` Check the child is complete and the parent's repository question remains actionable.

   ```text
   calls [{"name":"delegate_to_agents","args":{"assignments":[{"agent_id":"NOTES_ID","brief":"Write the demo introduction."}]}},{"name":"ask_user","args":{"text":"Which GitHub repository should I read?"}}]
   ```

3. In the parent composer answer `pallets/flask` **once**. At the parent's model prompt call `calls [{"name":"github_readme","args":{"repo":"pallets/flask"}}]`. Inspect P's successful receipt and URL. The parent should not ask for the same repository again.
4. At synthesis enter `say {"sections":[],"direct_quotes":[[]]}` if the receipt lacks the requested installation steps. If present, enter `say {"sections":[],"direct_quotes":[["EXACT PASSAGE"]]}` with the verbatim escaped passage. Expect one final answer combining the Notes draft with the grounded README finding and source. Refresh P and verify one repository answer and one successful read. For interruption after a further clarification, run `uv run pytest -v tests/test_delegation_continuation.py::test_parent_reads_repository_supplied_after_dispatch` and record both parameter outcomes, the retained child result and single-read assertion.

## DEL-07 — Preserve the member's title in the published result

1. As owner start QA Project with `Prepare a weather briefing. Ask me for the exact title and have Weather check current Shanghai weather in parallel.` Use the mixed call pattern in DEL-06 with `WEATHER_ID`, brief `Check current Shanghai weather.` and question `What exact title should I use?` Route the question to the parent with `say {"routes":[{"agent_id":null}]}`.
2. At Weather's prompt call `calls [{"name":"weather","args":{"city":"Shanghai"}}]`. Record the actual temperature and units from the receipt. End the child with `say` and that observation. Confirm Weather is complete, then type the title `DEMO BRAVO` once in the parent's composer.
3. At the final prompt enter `say {"title":"DEMO BRAVO","sections":[]}`. Inspect **the final assistant message**. It includes the confirmed title, Shanghai and the observed temperature and unit. Reopen P and repeat this check against the assistant text separately from the member's preceding title message. Save both messages and the receipt.

## DEL-08 — Exercise inherited business-tool boundaries on the same build

1. Use the delegated Reader and Weather receipts from DEL-01 to verify each child's ID, bound version, model and actual business calls. Check P has no direct business-tool grant. If model outputs make the GitHub scope hard to reproduce, run the interactive wrong-repository and explicit file/shorthand steps in ENG-05 of `testcases/integrate-deep-agents-worker.md`. Capture the allowed repository and proof that an unauthorized model-selected target was not read.
2. In the same QA build perform ENG-05's snapshot-only, explicit refresh, missing-file/failed-read and excerpt checks. Record 0 then 1 new reads with the correct source per turn. Compare full and excerpt text and verify claims have a supporting passage. Run ENG-04's denied business read and attempted write; expect no unauthorized success or repository change.
3. Perform ENG-06 in that casebook: request a localized Shanghai name and its alias in one run, a separate Singapore reading, then an explicit fresh Shanghai observation on the next turn. Compare the underlying receipt deltas per location and per run. Complete the old/new wheel-grant procedure; record one actual conversion on the new version and zero executions for the old version and its inline helper.
4. For one-slot scheduling under competing completion/replay, run `uv run pytest -v tests/test_delegation_queue.py`. Inspect the replay and stale-lease assertions for one child per assignment and one synthesis after the last child. For a separate live browser comparison run `uv run python tests/acceptance_tool_wheels.py --workspace-delegation`. Save the outputs and original thread IDs under their actual execution modes.

## Archived scenario coverage

| Archived scenario | Cases |
| --- | --- |
| Weather lookup and tool-call evidence | DEL-01, DEL-08 |
| Answer from a public README | DEL-01, DEL-03, DEL-08 |
| The model requests a repository the user did not specify | DEL-02, DEL-08 |
| Distinguish a file in the bound repository from a new repository shorthand | DEL-08 |
| Source material or a tool is unavailable | DEL-03, DEL-04, DEL-08 |
| Check steps against a specific saved README snapshot | DEL-08 |
| Use only the README and refresh it first | DEL-08 |
| Disabled tools and write operations | DEL-02, DEL-08 |
| Old and new versions use the same time-zone wheel | DEL-08 |
| Child executes with its own version and authorized resource | DEL-01, DEL-02, DEL-03 |
| Configure reusable child Agents on a version | DEL-02 |
| Enforce the configured set during execution | DEL-02 |
| Delegate by capability after one mention | DEL-01, DEL-03 |
| Respond directly to a simple request | DEL-02 |
| One Worker serves two children while a question is pending | DEL-01, DEL-03 |
| The parent needs an answer for its own work | DEL-03, DEL-06, DEL-07 |
| Questions and shared updates stay attached to their children | DEL-01, DEL-05 |
| Replacement Worker finishes a partially completed request | DEL-01, DEL-08 |
| One child fails and a sibling succeeds | DEL-04 |
| Inspect child results and reconcile the total | DEL-01 |

