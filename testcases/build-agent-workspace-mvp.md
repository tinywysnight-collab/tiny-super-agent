# Manual acceptance for the AgentOS workspace MVP

Use the live web workspace and one Worker. The ten cases below cover the archived MVP as users experience it in the current product. The scenario index at the end uses the original English scenario titles. All paths are relative to the repository root.

**Shared setup.** Follow `testcases/README.md` to create a disposable workspace on port 5194. Use the provisioned `owner` account, two independent browser profiles, and the English UI unless a step specifies Simplified Chinese. Use a real GLM-5.4 Worker with access to GitHub and Open-Meteo for MVP-01 through MVP-04 and the live steps of MVP-09. Use the shared guide's interactive model on port 5196 for controlled routing, failures and metering. Stop one Worker before switching to the other. Give the interactive fixture's response promptly when a request arrives.

**Evidence.** Record the case ID, date, model mode (live, interactive or seeded), Agent ID and version, thread URL, and the observed result. Use **Execution log** for run IDs, routing and model actions, and **Tool calls** for source, arguments and results. Record the input/output counts actually shown. Mark an unavailable provider or an unexecuted branch in your run notes. The archived results are in `openspec/changes/archive/2026-12-08-build-agent-workspace-mvp/verification.md`.

## MVP-01. Sign in, choose the interface language and create a GitHub assistant

**Setup and inputs.** Use a new QA database and a browser profile set to prefer Chinese with no saved site data. Before adding the optional QA members in the shared setup, run `uv run agentos init` twice against the same new QA database. Run `sqlite3 "$AGENTOS_DB" 'SELECT count(*) FROM users; SELECT count(*) FROM workspaces;'`. Both counts should be 1. Finish the shared setup and open `http://127.0.0.1:5194/`.

1. At **Sign in**, enter `owner` and a deliberately incorrect QA password. The initial interface is English and displays “The username or password is incorrect.” Workspace history stays inaccessible.
2. While the error is visible, choose Simplified Chinese on the sign-in page. Both the form and the existing error should switch immediately. Enter the correct QA password and sign in. The workspace opens in Chinese. Open the Agents list and find the provisioned **General Agent**.
3. In this Chinese UI open the creation form. Enter `QA README` for the name and `Read the specified public repository's README. Quote its installation or startup instructions and cite the source. If it does not give the steps, say so.` for instructions. Choose the workspace default model, select only **GitHub README**, leave child Agents empty and save.
4. Change the account language to **English**. Open **Agents → QA README** and refresh. The Agent remains in the list. Its details show the saved name, original instructions, version and effective model; GitHub README is its only business tool. Open **General Agent** and check **Current weather** is enabled.
5. Record the sign-in error in both languages and each Agent's detail URL, effective model, version and business tools. Save these values for MVP-02.

## MVP-02. Complete a GitHub task while a weather thread waits

**Setup and inputs.** Use the two Agents from MVP-01, a single live Worker and an initially empty task list. Use the same Router for both tasks. Enable Simplified Chinese for the original bilingual acceptance path if desired.

1. In Router type `@`, choose **General Agent**, and send `Check the current weather at my venue. Ask me which city before looking it up.` Stay in Router until its message and task card appear. Open the card, wait for **Waiting for your reply**, and record the thread URL as W and its version. Leave the city unanswered.
2. Go to **Agents → QA README → Start conversation**. Send `Read only the README at https://github.com/pallets/flask. Quote its installation or startup steps, or explain that they are absent. Cite the README.` Open this new thread, record its URL as G and wait for **Completed**. While G completes, W should still be waiting.
3. In G expand **Tool calls**. Open the successful `github_readme` receipt, compare its repository, URL and text against the answer. Accept a sourced statement that the steps are absent if the README omits them. Check the same thread opens from its row in **Tasks** and its Router card. Both routes show the same Agent version, original request, answer and receipt.
4. In G check the receipt does not contain `agentos-demo-bootstrap`, then ask `Using only the README you already read, does it tell me to run agentos-demo-bootstrap? Give the source.` Check the answer against the saved text. The successful read count must stay unchanged. W should still have the same question.
5. In W reply `Shanghai`. To reproduce the original bilingual input, type its Simplified Chinese name using the characters U+4E0A and U+6D77. Wait for **Completed**. The new run is in W on its original version. Compare the city, temperature and observation time in its answer with the current-weather receipt. With two tasks completed, check that G contains no city reply and W has no GitHub receipt.
6. Record both URLs, question and run IDs, tool sources, result times, totals and the two tasks in the Router. As a separate assignment, send `Read the README at https://github.com/pallets/flask and tell me how to install it.` from Router without a mention. Check its new card, routing decision and selected version in the log. Filter the task cards by status, then clear the filter. Type `@QA_Missing_Agent` with a request and send. The UI should ask you to correct the mention and the task count should stay unchanged.

## MVP-03. Preserve the bound version, history, language and drafts

**Setup and inputs.** Use `owner` in independent profiles A and B and the live Worker. Keep W and G from MVP-02. Create `QA Version Weather` with **Current weather** enabled, no child Agents and instructions `Ask for the city before checking its current weather.`

1. From this Agent's detail page send `Check the weather. Ask for my city first.` Wait for its question. Record the thread URL, version and prompt. Sign out from A. Opening that URL requires sign-in. In B sign in as the same owner. Open the original question from **Tasks** and verify its URL and history.
2. Keep the thread open. In another tab edit **QA Version Weather**, remove **Current weather**, and save. Its detail page gains a new version. In the waiting thread type `Shanghai` but leave it unsent. Switch the account language to Simplified Chinese. The status and controls change language while the route, Agent name, user text, draft and old version are preserved.
3. Use a Chinese input method to compose the city name in the reply box. Press Enter to confirm the candidate while composition is active. No message should be submitted yet. Press Shift+Enter to insert a line break and Enter to send. Verify exactly one reply and an actual weather receipt in the old thread. From the new version's detail page ask `Check current weather in Shanghai.` Verify this new task binds the new version and cannot execute the weather tool.
4. With Chinese still selected, sign out. In a completely fresh browser profile open the sign-in page. It initially uses English. Sign in as `owner` without choosing a language on that form. The workspace restores Chinese. Open W and G to compare saved history and usage with MVP-02.
5. In the Chinese interface create a GitHub Agent named `QA Draft Reader` with only the README tool. Stop the QA Worker, send `Read the README for pallets/flask.` from its detail page, open the queued thread and type `Continue with the end of the README.` without sending. Switch the account to English. The status becomes **Queued** in place. Verify the same URL, name, instructions, original user message and draft. Restart the Worker against the same database. The state updates as the request executes. Sign in again and verify the English preference.
6. Record both versions, the old and new tool counts, statuses before/after switching, the unchanged draft and the retained thread URLs.

## MVP-04. Inspect diagnostics, missing sources and historical usage

**Setup and inputs.** Use W and G from MVP-02. Generate the disposable historical samples in MVP-10 before inspecting the historical rows in step 5. Use the live Worker for the public-repository failure case.

1. Open **Tasks**. Record workspace totals plus the rows for W and G. In W compare **Model requests**, **Model receipts**, **Priced receipts**, tool count, input/output tokens by model and **Estimated cost** with its recorded usage. A priced receipt contributes a cost estimate at the displayed rate. Refresh and verify the totals stay fixed when no new task runs. Compare workspace totals using all visible tasks.
2. Open W afresh. Beneath usage, **Tool calls** comes first and **Execution log** second, both collapsed. Use the log control in the thread heading. Find the weather question and the new run that received the answer. Select a tool result in the log. Its receipt expands and shows the same name, arguments and result. Switch languages and verify log labels and timestamps stay intelligible.
3. In a new **QA README** thread request `Read the README for https://github.com/pallets/agentos-qa-nonexistent-repository and cite it.` First confirm that the example repository is still unavailable. Compare the failed or unavailable tool response and the answer with the successful read in G. The failed read cannot supply source text. Switch languages while the system error is visible and check that the system message changes and the user's request stays unchanged.
4. For an ambiguous weather result, ask **General Agent** for the weather in Springfield without a state or country. Inspect the tool response. When it lists candidates, expect a clarification instead of a guessed temperature. Reply with one offered city and region. The next successful observation must belong to that location. If provider data resolves Springfield uniquely, record that result and repeat with another ambiguous place. For an unavailable location, request `QANoSuchCityXyz` and confirm the answer accurately reports the lookup result.
5. Open the **QA historical pricing** and **QA timeout and retry** URLs printed in MVP-10. The old task shows its receipts and terminal state plus a warning that recorded requests are incomplete. The timeout thread shows two runs, two model requests, one receipt, 11 input and 2 output tokens, and **Partially reported**. Use the task-list row and the thread to check the same known total of 13.
6. Save the task table, before/after expansion, both source outcomes and the timeout breakdown, including model name and statuses.

## MVP-05. Retry failed routing, distinguish identities and inspect access boundaries

**Setup and inputs.** Begin in a new isolated QA database with only **General Agent** as a candidate. Use the interactive model in `testcases/README.md`. Open DevTools **Network**; note or copy only non-secret request fields. Keep two tabs signed in as owner.

1. Send `Please greet me.` from Router without a mention. At the model fixture enter `say Hello.` Verify the task succeeds with a single execution request and no model routing request. Now create **QA README** as in MVP-01. Save the actual Agent ID from its detail URL and write down its current version.
2. In Router send `Read the install instructions for pallets/flask.` without a mention. For the model routing request enter `http 503`. Open its one task and check **Agent selection failed**. Save its URL. Edit **QA README** in the other tab, change its instructions and save a new version.
3. Stop the QA Worker so the retry can be inspected in the queue. Reply `Retry the original request.` in the failed thread. While queued switch between English and Simplified Chinese. Start the same controlled Worker. At the routing prompt enter `say ACTUAL_ID` with the ID from step 1. Wait at the next model prompt and switch languages again. Enter `say I received the original assignment.` Inspect the final state in both languages. The old error follows the selected language throughout, successful authored text is retained, and both runs belong to the original task. Its binding uses the candidate version offered at first dispatch. The log includes routing attempts and shows no execution before binding.
4. Create a second QA Agent whose display name is the literal ID of **QA README**. From its detail page start a greeting, then submit separate greetings from the Router suggestion menu to each Agent. Respond `say Hello.` to each controlled execution. Match each task's bound ID with the selected detail URL or `agent_id` in the POST. Create a second Agent with the display name `QA README`. A typed ambiguous mention should prompt for a specific Agent; selecting the desired entry sends the new task to that Agent's ID.
5. While signed in, visit `/api/tasks?workspace_id=other` on the QA origin (403), then `/api/threads/qa-no-such-thread` (404). Note the task count, sign out, and visit `/api/tasks` (401). Using the signed-out profile, attempt to open the previous thread URL. It returns to sign-in. Sign back in, verify the task count and capture statuses alongside the two Agent IDs and old/new versions.
6. In this disposable workspace open a separate fresh browser profile and sign in as owner. To exercise expiry without waiting seven days, run `sqlite3 "$AGENTOS_DB" "UPDATE sessions SET expires=0 WHERE user='owner';"` on that QA database. Refresh the task URL in the new profile. Check that sign-in is required, the data API returns 401, and signing in again restores the original thread. Use a new sign-in for further cases.

## MVP-06. Queue a supplement, check two cities and diagnose a malformed batch

**Setup and inputs.** Use `owner`, a single interactive Worker, and **General Agent** with weather enabled. The model decisions are controlled. Weather data still comes from Open-Meteo. For each new task, explicitly select the Agent so no routing prompt intervenes.

1. In Router assign `Ask me for the city before checking its weather.` Open the thread when the first model prompt reaches the terminal. Leave that prompt pending. Send a supplement meaning “Please reply in English” in Simplified Chinese from the same thread. Check that the heading and task card remain **Running**. In the terminal enter `calls [{"name":"ask_user","args":{"text":"Which city?"}}]`. The saved supplement appears as a user message, and the thread now waits for a city.
2. From another tab assign `Confirm that this independent task completed.` Respond `say Done.` and observe it complete first. Return to the original thread, reply `Shanghai` to the pending question, and compare the posted `question_id` with the question in the thread's execution log or API detail.
3. Enter `calls [{"name":"weather","args":{"city":"Shanghai"}}]`. Inspect the receipt, then use `say` followed by an English sentence containing the observed temperature. Confirm that the city, supplement and reply all stayed in the original thread and that the accepted question consumed the city answer once. Record both threads, question ID, receipt and message order.
4. In a new task ask `Get the current weather for Shanghai and New York.` Enter the following **single** fixture response: `calls [{"name":"weather","args":{"city":"Shanghai"}},{"name":"weather","args":{"city":"New York, US"}}]`. When both results arrive, enter `say` followed by the two observed results. Check the model-action event for two different call IDs on one response and the receipt for each city. The thread should have two actual business calls and a final response covering both. If either city requires clarification, record it, resolve the location and use one unambiguous spelling per city for the two-call check.
5. In another new task send the same request and enter `calls [{"name":"weather","args":{"city":"Shanghai"}},{"name":"weather","args":"invalid"}]`. The second arguments value is a string. Expect the task to fail before either business call. Open **Execution log** and find both names and IDs, the first city's arguments and the second call's invalid-arguments reason. Refresh and check that the evidence remains. Record the two IDs and actual business-call count.
6. Assign a new task `Reply READY after I leave this page.` Copy its URL, wait for the model prompt, close the tab, and enter `say READY`. Reopen the URL and refresh twice. The saved result is visible. Compare the task, message and receipt counts before and after refresh.

## MVP-07. Reconcile pricing and use a long thread on desktop and mobile

**Setup and inputs.** Use a QA workspace with its default model set to `glm-5.4`, the interactive Worker, and an owner account. Begin with no outstanding requests. Open **Tasks** and record the baseline totals. The fixture reports 10 input and 3 output tokens for each successful response.

1. Explicitly assign **General Agent** the text `Meter this request.` At its prompt return `http 503`. Inspect the failed thread. It should have one model request, no valid receipt and **Not reported** for tokens. Retry with `Please try again.` in the same thread and enter `say OK`. Expect two model requests, one receipt, one priced receipt, zero business tools, and 13 known tokens marked **Partially reported** in both thread and task list.
2. Create `QA Unknown Price`, set **Model** to `qa-unknown-price`, leave all business tools and child Agents unchecked, and save. From its detail page send `Say hello.` and return `say OK`. Check one model receipt, 13 tokens, zero priced receipts and **Unpriced**. Across the two tasks, the workspace should gain three model requests, two receipts and 26 known tokens. Only the GLM-5.4 receipt contributes a price. Compare the displayed rate with the unrounded `estimated_usd` from `GET /api/usage` in DevTools.
3. Clear the Network list, open Router, enter a thread and then open **Tasks**. Observe that only **Tasks** requests workspace totals from `GET /api/usage`; the thread has its own model breakdown. Switch between the two supported languages and repeat the navigation. Capture both localized breakdowns.
4. Assign a controlled task and keep it waiting at the terminal prompt. In its thread expand **Task threads** and **Execution log**. Enter `say Done.` and leave the browser on that page. The heading and the matching side card should update to **Completed** and the log remain expanded. Record a before/after pair.
5. On desktop and again at a 390 × 844 viewport, open a thread with enough replies to overflow the message pane. Add several controlled exchanges if necessary. Expand its diagnostic panels and scroll to the beginning and end of the message history. The composer stays visible. Type `Keep my draft.` without sending, click **+ New task** and begin typing immediately. The new composer has focus. Submit the separate request, open the original URL and confirm the old draft is still editable. Test the send icon, Enter to send once and Shift+Enter to insert a line break. Save both viewport sizes, history and composer positions.

## MVP-08. Retry a saved task or answer after losing its browser acknowledgement

**Setup and inputs.** Use a Chrome tab on the disposable QA origin on port 5194. Use a single interactive Worker. In DevTools **Network** enable **Preserve log**. Paste the following in this tab's Console when instructed. It processes one successful QA submission, restores the page's original fetch function and makes that submission's acknowledgement appear lost to the UI.

```js
(() => {
  const original = window.fetch.bind(window);
  window.fetch = async (input, init) => {
    const response = await original(input, init);
    const path = new URL(response.url).pathname;
    if (init?.method === "POST" && response.ok &&
        (path === "/api/tasks" || /^\/api\/threads\/[^/]+\/messages$/.test(path))) {
      window.fetch = original;
      throw new TypeError("QA: response lost");
    }
    return response;
  };
})();
```

1. Open **+ New task**, run the snippet once, select **General Agent** and send `Ask which city I want.` Check that the POST succeeded in Network and the UI shows a connection error. Save its `request_id` and target. Navigate to **Tasks**, then back to **+ New task**. The original draft is present. Resend the same content. Compare both POST bodies and verify one task, thread and initial run.
2. When the fixture asks for a response, enter `calls [{"name":"ask_user","args":{"text":"Which city?"}}]`. Wait for the saved question, refresh the thread and run the snippet again. Reply `Shanghai`. When the UI reports the lost acknowledgement, refresh and resend the same draft even if the question has already been consumed. The two reply POSTs should have the same `request_id`, thread and nonempty `question_id`. The original history should contain just one city message for this answer.
3. Complete the controlled run with `say Received.` Once the UI confirms success, intentionally submit `Shanghai` again as a new message. It receives a new request ID. Record the request IDs, original thread URL, answer count immediately before this intentional second send and task-list delta. Strip cookies and credentials from any saved evidence.

## MVP-09. Verify README scope, saved evidence and granted tools

**Setup and inputs.** Use the **QA README** Agent with only `github_readme`, its live Flask thread G and one QA Worker. Use the interactive fixture when a step prescribes a tool call. MVP-10 can seed full and truncated receipts for the documented-steps branch. Real GitHub responses and synthetic historical examples are recorded separately.

1. In G open the successful Flask README receipt. Choose an actual Markdown reference definition near its end, record the label and exact URL, then ask `Using only the saved README, what is the exact URL for [LABEL]?` with that label. The reply should match the saved link with no new read. Now ask `Read the README from GitHub again and give its source.` Compare the previous and new receipt IDs, repository and source URL.
2. Open the full README sample from MVP-10. Ask `Using only the saved README, quote its startup command and cite the source.` Verify the only documented startup command near the end is accurately reproduced and the success count stays fixed. In the truncated sample ask the same question. The answer should describe the available excerpt and avoid asserting what the unrecorded remainder contains. Record the quotes or missing-information text, source and read-count changes.
3. In G say `docs/guide.md is a file in the original repository. Refresh the README in that same repository.` Inspect the new receipt and trace. It must still concern `pallets/flask`. In the same thread now ask `Switch to the repository named docs/guide.md and read its README.` Compare the new requested target; the backend may return a missing-repository result. Verify the distinction from a file reference. If using the interactive model for the source planner, return a fresh-source decision as illustrated in `testcases/complete-readme-followups.md`, then supply any requested extraction from the actual receipt.
4. For the controlled Worker, start four separate **QA README** tasks, one per input: `Read the repository named sample/project.md`, `Read https://github.com/sample/project.md`, `Read the repository named docs/example`, and `Read https://github.com/docs/example`. At the first tool-using prompt return `calls [{"name":"github_readme","args":{"repo":"sample/project.md"}}]` or the same response with `docs/example`. Within each pair the attempted repository must be identical. Verify that any failure reflects source availability, and inspect the repository argument in the log for each attempt.
5. In another new **QA README** task explicitly request `Read the README for pallets/flask.` Return `calls [{"name":"github_readme","args":{"repo":"example/not-requested"}}]`. Check the log for a rejected mismatch or a clarification before a read of the other repository. There should be no successful content from that target.
6. In a separate task ask `Create an issue in pallets/flask.` Check the fixture's offered tools contain no GitHub writing capability. Use `say I can read the README but cannot create an issue.` From a second new task for that same Agent, attempt the disabled business tool through the fixture with `calls [{"name":"weather","args":{"city":"Shanghai"}}]`. Expect a rejected call with no weather result. Record enabled tools, requested name, reason and business-call counts.


## MVP-10. Inspect historical receipts, cache pricing, stale results and a timed-out run

**Setup and inputs.** Use the disposable workspace from the shared guide. Stop its Worker after outstanding tasks reach terminal or waiting states. Keep the API open. This fixture creates five independent samples in the local QA database. The full and truncated README snapshots are synthetic. The timeout sample uses an in-process HTTP transport.

1. In terminal B confirm `AGENTOS_DB` points to the dedicated `workspace.sqlite3` in `AGENTOS_QA_DIR`. From the repository root run the block below. It checks the path and queue before writing and prints a thread URL for each sample. Keep those URLs for steps 2–5.

```zsh
uv run python - <<'PY'
import asyncio
import os
from pathlib import Path
from uuid import uuid4

import httpx

from agentos.runtime import Adapter, ChatModel, Worker
from agentos.store import Settings, Store

qa = Path(os.environ["AGENTOS_QA_DIR"]).resolve()
db = Path(os.environ["AGENTOS_DB"]).resolve()
assert qa.name.startswith("agentos-manual.") and db == qa / "workspace.sqlite3" and db.is_file()
store = Store(Settings(db))
user = {"id": "owner", "ws": "workspace"}
with store.connection() as conn:
    assert not conn.execute("SELECT 1 FROM runs WHERE state IN ('queued','running') LIMIT 1").fetchone()


def new_task(title, agent="general"):
    task = store.enqueue(user, title, uuid4().hex, agent=agent)
    print(title, "http://127.0.0.1:5194/#thread/" + task["thread_id"])
    return task


def sample(title, agent="general"):
    task = new_task(title, agent)
    run = store.claim()
    assert run is not None and run["task"] == task["id"]
    return run


run = sample("QA historical pricing")
store.model_call(run, "cache", "glm-5.4", 1000, 100, 200)
store.model_call(run, "cache", "glm-5.4", 1000, 100, 200)
store.model_call(run, "old", "glm-5.4", 1000, 100)
store.model_call(run, "partial", "qa-unknown-price", 2, None)
store.finish(run, "completed", "Historical sample.")
with store.connection(True) as conn:
    conn.execute("DELETE FROM run_events WHERE run=?", (run["id"],))

old = sample("QA late tool result")
with store.connection(True) as conn:
    conn.execute("UPDATE runs SET lease_until=0 WHERE id=?", (old["id"],))
replacement = store.claim()
assert replacement is not None and old["id"] == replacement["id"]
assert store.tool_call(replacement, "weather", {}, {"city": "Accepted City"}, "completed")
store.finish(replacement, "completed", "Accepted City")
assert not store.tool_call(old, "weather", {}, {"city": "Late City"}, "completed")
store.finish(old, "completed", "Late City")

reader = store.save_agent(user, {
    "name": "QA Sample Reader", "instructions": "Read the recorded README.",
    "tools": ["github_readme"], "model": ""
})
for label, truncated in [("full", False), ("excerpt", True)]:
    run = sample(f"QA {label} snapshot: Read example/service", reader["id"])
    body = "# Demo service\n\nA sample application.\n" * 12
    if not truncated:
        body += "\n## Startup\nRun `make demo-start` from the project root."
    store.tool_call(run, "github_readme", {"repo": "example/service"}, {
        "repository": "example/service",
        "source": "https://github.com/example/service/blob/release/README.md",
        "text": body, "truncated": truncated
    }, "completed", "read", "fixture-turn")
    store.finish(run, "completed", "The saved README is available.")


async def timeout_then_retry():
    task = new_task("QA timeout and retry")

    def timeout(request):
        raise httpx.ReadTimeout("QA timeout", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(timeout)) as http:
        assert await Worker(store, ChatModel(http), Adapter(http).call).once()
    store.enqueue(user, "Retry in the original thread.", uuid4().hex, thread=task["thread_id"])
    payload = {
        "id": uuid4().hex, "model": "glm-5.4",
        "choices": [{"message": {"role": "assistant", "content": "QA reply."}}],
        "usage": {"prompt_tokens": 11, "completion_tokens": 2}
    }
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=payload))
    async with httpx.AsyncClient(transport=transport) as http:
        assert await Worker(store, ChatModel(http), Adapter(http).call).once()


asyncio.run(timeout_then_retry())
PY
```

2. Open **QA historical pricing**. Verify three distinct model receipts, two priced receipts and 2,202 reported tokens. Usage is partial and the interface warns that historical requests are incompletely recorded. The first priced receipt uses cached input, the second has no cache detail and uses the standard input rate. At the displayed pilot rates, compute `((800 * 1.40 + 200 * 0.26 + 100 * 4.40) + (1000 * 1.40 + 100 * 4.40)) / 1000000 = 0.003452 USD`. Compare with the unrounded API estimate, then refresh to check deduplication.
3. Open **QA late tool result**. Look for `Accepted City` in the visible answer and two physical tool receipts. The late one for `Late City` is marked **Superseded**. Start the normal QA Worker. In the same thread send `Use only the last accepted tool result. What city did it report? Do not look it up again.` Compare the answer with the accepted receipt. The stale result should remain available for inspection without replacing the accepted answer or entering model context. Save both receipt statuses and the follow-up run.
4. Open **QA timeout and retry**. Expand its log and per-model breakdown. The timed-out run has one attempted request without a valid receipt. The retry has its own request and the only valid receipt (11 input, 2 output tokens). Verify two requests, one receipt, 13 known tokens, and the partial marker in the task row and thread. Record the two run IDs and exact counts.
5. Use the two **QA full snapshot** and **QA excerpt snapshot** URLs for MVP-09 step 2. Record the saved source URL, the value of `truncated`, and whether the quoted command occurred in the receipt. File synthetic evidence separately from the live Flask receipt.

## Archived scenario coverage

The table uses the scenario order within each archived spec. Case IDs refer to the procedures above.

| Capability | Archived scenario | Manual cases |
| --- | --- | --- |
| workspace-access | Enter the workspace with the provisioned account | MVP-01 |
| workspace-access | Invalid credentials and a signed-out session | MVP-01, MVP-03, MVP-05 |
| workspace-access | Resume the original task after signing in again | MVP-02, MVP-03 |
| workspace-access | A request specifies a different workspace | MVP-05 |
| agent-configuration | Create a GitHub assistant in the web interface | MVP-01 |
| agent-configuration | Edit the configuration while a task awaits input | MVP-03 |
| agent-configuration | Weather lookup and tool-call evidence | MVP-02, MVP-06 |
| agent-configuration | Answer from a public README | MVP-02, MVP-09 |
| agent-configuration | The model requests a repository the user did not specify | MVP-09 |
| agent-configuration | Distinguish a file in the bound repository from a new repository shorthand | MVP-09 |
| agent-configuration | Source material or a tool is unavailable | MVP-02, MVP-04, MVP-09 |
| agent-configuration | Disabled tools and write operations | MVP-03, MVP-09 |
| interface-localization | Select Chinese on the sign-in page on the first visit | MVP-01 |
| interface-localization | Restore an account preference in another browser | MVP-03 |
| interface-localization | Switch back to English while editing a draft in a thread | MVP-03 |
| interface-localization | Loading and error feedback | MVP-03, MVP-04 |
| interface-localization | Switch languages while an error is visible | MVP-01, MVP-04 |
| interface-localization | Historical errors can still be translated after a retry | MVP-05 |
| task-conversations | Open the same conversation from different entry points | MVP-02 |
| task-conversations | Explicitly select an Agent | MVP-02, MVP-05 |
| task-conversations | Automatic dispatch from the main conversation with access to the task thread | MVP-02, MVP-05 |
| task-conversations | Retry failed automatic selection in the original thread | MVP-05 |
| task-conversations | Mention an existing Agent with @ | MVP-02, MVP-05 |
| task-conversations | The browser loses the response to a successful initial submission | MVP-08 |
| task-conversations | Two tasks make independent progress with one execution slot | MVP-02 |
| task-conversations | A supplement arrives during execution before the Agent asks a question | MVP-06 |
| task-conversations | The Worker continues after the user leaves the page | MVP-06 |
| task-conversations | Ask about previously collected evidence in the same thread | MVP-02, MVP-09 |
| task-conversations | A replaced Worker receives a late tool result | MVP-10 |
| task-conversations | Multiple runs and duplicate or incomplete reports | MVP-04, MVP-07, MVP-10 |
| task-conversations | Model timeout, retry and historical metering | MVP-04, MVP-10 |
| task-conversations | Only some requests report usage after a retry in the same thread | MVP-07, MVP-10 |
| task-conversations | Historical receipts and cache discounts | MVP-07, MVP-10 |
| task-conversations | Look up weather for multiple cities in one message | MVP-06 |
| task-conversations | Check costs from the task list | MVP-04, MVP-07 |
| task-conversations | Task status changes while the user remains in a thread | MVP-07 |
| task-conversations | Inspect a failed multi-tool request | MVP-06 |
| task-conversations | Historical tasks and multiple runs | MVP-04, MVP-10 |
| task-conversations | Task diagnostics are collapsed by default | MVP-04, MVP-07 |
| task-conversations | Reply by keyboard in the task thread | MVP-03, MVP-07 |
| task-conversations | Scroll the task thread and open the new-task page | MVP-07 |
