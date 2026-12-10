# Manual acceptance for README follow-ups

Run DOC-01 through DOC-04 as the workspace owner. The cases exercise the browser, API, Worker, thread and run receipts. The controlled model, document versions and weather readings below let the tester reproduce an invalid plan, a format rejection and an ambiguous city. The temperatures are fixture values.

## Set up the workspace and providers

1. From the repository root, follow **Set up a test workspace** in `testcases/README.md`. Start the API in terminal A on port 5194 with a fresh temporary database. Sign in as `owner`. Keep the ordinary QA Worker stopped. In terminal C, run `python3 testcases/model_fixture.py` (port 5196).
2. In terminals B and D, paste the `export AGENTOS_QA_DIR=...` command printed by A, then set `export AGENTOS_DB="$AGENTOS_QA_DIR/workspace.sqlite3"`. In B, generate `tool-worker.py` from **Controlled README and weather providers** in `testcases/fix-worker-and-tool-followups.md`, through the closing `PY` of its heredoc. That helper implements the v1/v2 README and the Shanghai forecast. Use the following commands in B to add two equally populated Springfields and a switch for failed forecasts, then start the Worker.

   ```sh
   cp "$AGENTOS_QA_DIR/tool-worker.py" "$AGENTOS_QA_DIR/manual_provider.py"
   cat > "$AGENTOS_QA_DIR/document-worker.py" <<'PY'
   import asyncio

   import httpx
   import manual_provider as base

   upstream = base.provider

   def provider(request):
       url = request.url
       if url.host == "geocoding-api.open-meteo.com" and url.params["name"] == "Springfield":
           regions = ["Illinois", "Missouri"]
           return httpx.Response(200, json={"results": [
               {"id": index, "name": "Springfield", "admin1": region,
                "country": "United States", "country_code": "US", "population": 10000,
                "latitude": index, "longitude": -90}
               for index, region in enumerate(regions, start=3)
           ]})
       if url.host == "api.open-meteo.com":
           if (base.qa / "weather-outage").exists():
               print("GET FORECAST unavailable", flush=True)
               return httpx.Response(503)
           place = int(url.params["latitude"])
           if place in (3, 4):
               print("GET FORECAST", place, flush=True)
               return httpx.Response(200, json={
                   "timezone": "America/Chicago", "current_units": {"temperature_2m": "°C"},
                   "current": {"time": "2026-12-09T10:00", "temperature_2m": {3: 14, 4: 8}[place],
                               "weather_code": 0},
               })
       return upstream(request)

   if __name__ == "__main__":
       base.provider = provider
       asyncio.run(base.main())
   PY
   export AGENTOS_MODEL_URL=http://127.0.0.1:5196/v1 AGENTOS_MODEL_KEY=manual-test
   echo v1 > "$AGENTOS_QA_DIR/source"
   uv run python "$AGENTOS_QA_DIR/document-worker.py"
   ```

3. In **Agents → Create agent**, create `QA Document` with **GitHub README** and **Current weather**, no subagents, and instructions `Quote the requested public README and cite its source. Use the weather tool for weather observations.` Save the Agent. For each baseline below, use **Start conversation** on this Agent's detail page, or explicitly select `@QA Document` in Router. Continue the case inside the resulting task thread.
4. At C, enter one `say`, `calls` or `http` line per model prompt. Check request mode (`json=True` or `json=False`) before replying. In the thread, expand **Tool calls** and **Execution log**. For exact counters and IDs inspect the authenticated response to `GET /api/threads/<thread-id>` in the browser's Network panel. Count per run or subtract the before value from the after value. A request rejected by the model provider can appear in actual model requests without a successful model receipt.

### Create a saved v1 baseline

1. In D, run `echo v1 > "$AGENTOS_QA_DIR/source"`. Start a **new** QA Document task with `Read the README of https://github.com/qa/manual.` In C enter the following on the two successive prompts.

   ```text
   calls [{"name":"github_readme","args":{"repo":"qa/manual"}}]
   say I read the README.
   ```

2. Open the thread and check for one completed `github_readme` receipt containing `Run make serve.` and `https://github.com/qa/manual/blob/v1/README.md`. Record the thread URL, run ID, tool receipt ID, model request count and successful model receipts.
3. In D, run `echo v2 > "$AGENTOS_QA_DIR/source"`. A new read now returns `Run make launch.` with the v2 URL. A saved-source answer should still cite v1. Start each independent variation with a new v1 baseline unless it explicitly continues in the same thread.

## DOC-01 — An unrelated task in a repository thread

1. In the baseline thread send `Give me two names for tea breaks.` C should receive an ordinary chat request (`json=False`). Enter `say Morning Leaves and Afternoon Cup.` Expect the completed reply in the original thread, one new model request with one successful receipt, and no new GitHub read or README source-planning request.
2. Send `Leave the README for later. Just check Shanghai weather.` At the planning prompt, then the two ordinary prompts, enter:

   ```text
   say {"source":"none","document_question":"","remaining_request":"","required_tools":[]}
   calls [{"name":"weather","args":{"city":"Shanghai"}}]
   say Shanghai is 19 °C.
   ```

3. Check that the last run completes, the `weather` receipt contains Shanghai and 19 °C, and the reply contains the reading. The three actual model requests each have a successful receipt. The existing GitHub receipt still belongs to the baseline and terminal B shows no v2 read.

**Evidence to keep.** Record both run IDs, the two answers, request and receipt deltas for each run, the Shanghai tool receipt and the unchanged README receipt ID.

## DOC-02 — Malformed source decision

1. In a v1 baseline thread send `Use the README to give me the startup command.` Answer the planning prompt in C with `say this is not JSON`. Expect a waiting question in that thread with **Use saved README** and **Refresh from GitHub**. Record its ID. No new GitHub call has run.
2. Click **Use saved README**. At the extraction prompt enter `say {"quotes":["Run make serve."],"remaining_request":"","required_tools":[]}`. Confirm `Run make serve.` and the v1 URL appear, the question is resolved, the status is completed and the GitHub receipt count is unchanged.
3. In a new baseline, repeat the same request. This time enter `say {"source":"fresh","document_question":"startup","remaining_request":"other work","required_tools":["unlisted_tool"]}`. Confirm the same two choices appear and no unauthorized tool runs. Choose **Refresh from GitHub**. Wait for B to print `GET README v2`, then enter `say {"quotes":["Run make launch."],"remaining_request":"","required_tools":[]}`. Check for exactly one new GitHub receipt, the v2 command and the v2 URL in the answer.
4. In another new baseline send `Use the README to give me the startup command and check the weather in Shanghai.` At C enter `say this is not JSON`. Record the pending question ID and reload the thread. In its reply box type `Please use the saved README.` and send it once. At C enter the following on **successive** prompts:

   ```text
   say {"quotes":["Run make serve."],"remaining_request":"Check the weather in Shanghai.","required_tools":["weather"]}
   calls [{"name":"weather","args":{"city":"Shanghai"}}]
   say Shanghai is 19 °C.
   ```

5. The first prompt after the typed reply is extraction. The continuation completes the original mixed request in the same thread. Check for the v1 command, v1 source, a successful Shanghai weather receipt and 19 °C. Confirm there is no second source question or fresh read. The initial planning attempt and the three continuation requests total four model requests, each with a successful receipt.
6. Check that mentioning both sources still gives the user a choice. In another new baseline repeat step 1, then type `Use the saved README or refresh it?` into the pending question. The thread should remain waiting with the two source buttons, zero additional model requests and no new GitHub read. Click **Use saved README** and answer the extraction prompt as in step 2 to finish.

**Evidence to keep.** For each path, record question ID and thread URL, chosen button or exact typed reply, before/after GitHub receipt counts, final command/source and status. For step 4, also keep the resumed run ID, its weather receipt and model counts.

## DOC-03 — Ordinary model chat is available but JSON response mode is rejected

1. In a new baseline send `Fetch the latest README from GitHub, then give me the startup command.` At the `json=True` prompt enter `http 422`. At the ordinary `json=False` retry enter `say {"source":"fresh","document_question":"What is the startup command?","remaining_request":"","required_tools":[]}`. The extraction in the same run also uses `json=False`. Enter `say {"quotes":["Run make launch."]}`.
2. Expect a completed answer with the v2 command and URL, and one new GitHub receipt. Record **three** actual model requests and **two** successful model receipts for this run. Repeat in a fresh baseline using `http 400` for the first response. Verify the same recovery and counts.
3. In a fresh baseline repeat step 1 with `http 422` followed by `say still not JSON` at the ordinary-format retry. Expect two actual requests, one successful model receipt, no new GitHub read, and an actionable source question in the original thread. To finish, select **Use saved README**, enter the v1 extraction reply from DOC-02 step 2, and check the final v1 citation.
4. In separate fresh baselines repeat the fresh-read request, answering its first prompt with `http 503` or `http 401`. Each run should fail with its provider error, with one actual request, zero successful model receipts and no v2 GitHub read. Check that the earlier successful baseline remains available.

**Evidence to keep.** For each HTTP status and recovery path record the fixture's request modes, run ID, actual requests versus successful receipts, GitHub receipt delta, and the displayed source choice, final v2 answer or error as applicable.

## DOC-04 — The independent part cannot be verified

1. In a fresh baseline send `Use the saved README for the startup command and check Shanghai weather.` At C enter the following three lines on successive prompts; the last line deliberately supplies an unsupported answer.

   ```text
   say {"source":"saved","document_question":"What is the startup command?","remaining_request":"Check Shanghai weather.","required_tools":["weather"]}
   say {"quotes":["Run make serve."]}
   say Shanghai is sunny.
   ```

2. Expect the same thread to show the verified v1 command and URL, a failed run and the localized diagnostic for `incomplete_tool_result`. The unsupported weather claim must be absent from the delivered answer. Check there is no new GitHub read, weather receipt, or upstream forecast.
3. Test an actual tool failure in a new baseline. In D run `touch "$AGENTOS_QA_DIR/weather-outage"`, send the same message and enter the first two lines from step 1. Next enter `calls [{"name":"weather","args":{"city":"Shanghai"}}]`. Expect a failed weather receipt, an HTTP 503 diagnostic (`tool_http_503` in the execution log), the verified v1 document passage/source and no weather claim. In D run `rm "$AGENTOS_QA_DIR/weather-outage"` to restore the controlled provider.
4. In a new baseline send `Use the saved README for the startup command and check the weather in Shanghai and Springfield.` At C enter:

   ```text
   say {"source":"saved","document_question":"What is the startup command?","remaining_request":"Check the weather in Shanghai and Springfield.","required_tools":["weather"],"weather_cities":["Shanghai","Springfield"]}
   say {"quotes":["Run make serve."]}
   calls [{"name":"weather","args":{"city":"Shanghai"}},{"name":"weather","args":{"city":"Springfield"}}]
   say Shanghai is 19 °C and Springfield is 28 °C.
   ```

5. Expand **Tool calls** for this run. The Shanghai receipt has a 19 °C observation. The Springfield receipt has two location choices (Illinois and Missouri) and no temperature. Terminal B prints only one `GET FORECAST 1` for this run. Confirm the answer retains the v1 passage/source and Shanghai's 19 °C, identifies Springfield as unresolved, and contains no temperature for Springfield. The fabricated 28 °C must be absent. The run ends failed with `incomplete_tool_result`.
6. Reload the thread, switch the interface to Simplified Chinese and return to English. Confirm both saved messages, the verified values, the run ID and the receipts persist. Verify the status and diagnostic labels follow the selected language. Provider request and tool counts must remain unchanged.
7. **Omitted lookup.** In a new baseline repeat the request and first two fixture replies from step 4. Call only `calls [{"name":"weather","args":{"city":"Shanghai"}}]`, then enter the same fabricated final reply as step 4. Expect a failed partial answer with the v1 source and Shanghai's 19 °C. Springfield has no receipt, no observation and no published temperature. Count one weather call and one upstream forecast.
8. **Region picked by the model.** In a new baseline repeat step 4 through the two-city tool batch. Without sending a user reply, enter `calls [{"name":"weather","args":{"city":"Springfield, Illinois"}}]`, then `say Shanghai is 19 °C and Springfield, Illinois is 14 °C.`. Inspect both the receipt and the assistant's delivered messages. The tool can obtain 14 °C at the Illinois coordinates, but the user has not chosen Illinois. Expect the v1 citation, Shanghai's 19 °C, an unresolved Springfield and a failed run. The delivered answer must omit 14 °C.
   To check a region added on the very first lookup, repeat in a new baseline with `Springfield, Illinois` in the initial two-city tool batch in place of `Springfield`. Send the same final reply without asking the user. Verify the Worker looks up bare Springfield, retains its candidates, makes only the Shanghai forecast request and does not publish the claimed 14 °C.
9. **Region confirmed by the user.** In a new baseline repeat step 4 through the two-city tool batch. In C enter `calls [{"name":"ask_user","args":{"text":"Which Springfield, Illinois or Missouri?","options":["Illinois","Missouri"]}}]`. Verify the task is waiting in the original thread. Reload the page and click **Illinois**. At the next two prompts enter the same qualified lookup and final reply as step 8. Expect the original task to complete with the v1 citation, Shanghai 19 °C and Springfield, Illinois 14 °C. Across the waiting and resumed runs, expect three weather receipts (Shanghai, the two Springfield candidates, then the Illinois observation), two upstream forecasts, and no new GitHub read. Record the question ID, submitted answer and resumed run ID.
10. **Lookup disagrees with the user's choice.** Repeat step 9 in a fresh baseline but click **Missouri**. Still have the model call the Illinois lookup and claim 14 °C. Compare the recorded user reply, tool arguments, receipt and delivered answer. The original thread must retain the verified README and Shanghai reading and indicate that Springfield's requested result is unavailable. A completed result or publication of the Illinois temperature fails this check.

**Evidence to keep.** For each variation record the original user message, thread and run IDs, the visible result and terminal reason, the new tool receipts (including location choices), and upstream forecast count. Capture the unresolved-city result after reload with Shanghai's reading and the README citation visible. Compare the model-selected and user-confirmed regions using the same physical 14 °C reading.
