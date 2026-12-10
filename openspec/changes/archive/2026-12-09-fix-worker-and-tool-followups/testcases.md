# Manual acceptance for Worker isolation and tool follow-ups

Run the nine cases against the disposable workspace in `testcases/README.md`. They cover three Worker scenarios (W1–W3) and six tool scenarios (T1–T6). Use the web UI as `owner`. Keep the API on port 5194 and the interactive model on port 5196 in separate terminals. Stop the ordinary QA Worker before starting a helper; only one Worker should consume this queue. Start with an empty queue. Each independent case creates a fresh task unless it explicitly continues a previous run in the same thread.

In **Agents → Create agent**, save **QA Reader** with **GitHub README** and **Current weather**, no subagents, and the instruction `Use the authorized tools and cite the README source when reporting startup instructions.` From **Router**, type `@` and choose this saved Agent (or **General Agent** where specified), then send the indicated message. Save the thread URL and bound Agent version. Open **Tool calls** and **Execution log** below the thread usage. To inspect exact IDs, arguments and terminal reasons, use the authenticated `GET /api/threads/<thread-id>` response in the browser Network tab. Record counts per run; the baseline read belongs to an earlier run.

## Controlled README and weather providers

Generate this helper in the shared QA directory from the repository root. It runs the normal Worker graph, uses the interactive model and replaces external HTTP data with two known document versions and two fixed forecast locations. The terminal logs make an accidental second download or forecast visible. Keep terminal B for this Worker, C for model responses, and a spare terminal D for switching document versions. Export the same QA directory and database in B and D.

```sh
cat > "$AGENTOS_QA_DIR/tool-worker.py" <<'PY'
import asyncio
import base64
import os
from pathlib import Path

import httpx
from agentos.runtime import Adapter, ChatModel, Worker
from agentos.store import Settings, Store

qa = Path(os.environ["AGENTOS_QA_DIR"]).resolve()
db = Path(os.environ["AGENTOS_DB"]).resolve()
assert qa.name.startswith("agentos-manual.") and db == qa / "workspace.sqlite3" and db.is_file()
assert os.environ["AGENTOS_MODEL_URL"] == "http://127.0.0.1:5196/v1"

def provider(request):
    url = request.url
    if url.host == "api.github.com" and url.path == "/repos/qa/manual/readme":
        version = (qa / "source").read_text().strip()
        print("GET README", version, flush=True)
        if version == "fail":
            return httpx.Response(503)
        command = {"v1": "make serve", "v2": "make launch"}[version]
        raw = f"Run {command}.".encode()
        return httpx.Response(200, json={
            "size": len(raw), "content": base64.b64encode(raw).decode(),
            "html_url": f"https://github.com/qa/manual/blob/{version}/README.md",
        })
    if url.host == "geocoding-api.open-meteo.com":
        query = url.params["name"]
        places = {
            "Shanghai": (1, "Shanghai", "China", "CN"),
            "\u4e0a\u6d77": (1, "Shanghai", "China", "CN"),
            "Singapore": (2, "Singapore", "Singapore", "SG"),
        }
        place, city, country, code = places[query]
        return httpx.Response(200, json={"results": [{
            "id": place, "name": city, "country": country, "country_code": code,
            "population": 10000, "latitude": place, "longitude": 100,
        }]})
    if url.host == "api.open-meteo.com":
        place = int(url.params["latitude"])
        print("GET FORECAST", place, flush=True)
        return httpx.Response(200, json={
            "timezone": {1: "Asia/Shanghai", 2: "Asia/Singapore"}[place],
            "current_units": {"temperature_2m": "°C"},
            "current": {"time": "2026-12-09T10:00", "temperature_2m": {1: 19, 2: 27}[place],
                        "weather_code": 0},
        })
    raise RuntimeError(f"Unexpected QA provider route: {url.host}{url.path}")

async def main():
    async with (httpx.AsyncClient(trust_env=False, timeout=300) as local,
                httpx.AsyncClient(transport=httpx.MockTransport(provider)) as data):
        adapter = Adapter(data)
        async def wrapped_call(name, args):
            return await adapter.call(name, args)
        async def wrapped_weather(query, observations):
            return await adapter.weather(query, observations)
        worker = Worker(Store(Settings(db)), ChatModel(local), wrapped_call,
                        weather_lookup=wrapped_weather)
        print("QA tool Worker PID", os.getpid(), flush=True)
        while True:
            if not await worker.once():
                await asyncio.sleep(0.25)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
PY
export AGENTOS_MODEL_URL=http://127.0.0.1:5196/v1 AGENTOS_MODEL_KEY=manual-test
echo v1 > "$AGENTOS_QA_DIR/source"
uv run python "$AGENTOS_QA_DIR/tool-worker.py"
```

**Baseline for W3 and T1, T3–T5.** In D run `echo v1 > "$AGENTOS_QA_DIR/source"`. In Router select QA Reader and send `Read the README of https://github.com/qa/manual.` At C submit `calls [{"name":"github_readme","args":{"repo":"qa/manual"}}]`; on the next model prompt enter `say Read the v1 README.` In the new thread confirm one completed README receipt containing `Run make serve.` and source `https://github.com/qa/manual/blob/v1/README.md`. Save its ID. To change the next upstream response, run `echo v2 > "$AGENTOS_QA_DIR/source"` or `echo fail > "$AGENTOS_QA_DIR/source"` in D. When restarting B later, run only `uv run python "$AGENTOS_QA_DIR/tool-worker.py"` so the chosen mode stays in effect.

For fixture responses below, enter one complete line at **each successive prompt** in C. If comparing model requests with receipts, the interactive fixture reports 10 input and 3 output tokens per successful request. The fixed weather readings and README URLs are controlled test evidence.

## W1 — Isolate an unexpected exception on one Worker

1. Stop B. Generate `recovery-worker.py` using **Fault-injection helper** in `testcases/recover-worker-runs.md`. In Router explicitly select General Agent and send `QA-FIRST`. Return to Router and send `QA-SECOND` as a separate General Agent task. Save both URLs; both tasks should be queued.
2. Run `uv run python "$AGENTOS_QA_DIR/recovery-worker.py" exception` in B. Record the process ID and the two run IDs as they are claimed. The helper raises an ordinary exception containing `QA_PRIVATE_DIAGNOSTIC` for the first request. The second task should complete from the same process with `QA delivered QA-SECOND`.
3. Open each thread and inspect its history and execution log. The first run has one failure with public reason `run_failed`; search its user-visible message and event data for `QA_PRIVATE_DIAGNOSTIC` and verify it is absent. The second task has its own completed run. Refresh both threads and check their terminal results and run counts. Stop B with Ctrl+C.

**Evidence.** Save both thread URLs and run IDs, their states after refresh, the first public reason, the second reply and the same PID on both claims.

## W2 — Reject a reply aimed at a different pending question

1. Keep the API and C running. Use the **Fault-injection helper** and R3 in `testcases/recover-worker-runs.md`. With the ordinary product Worker pointed at C, create a thread that writes `PILOT-42` into `/qa-note.txt` and then asks for the city. Record the original question ID and accepted file receipt. Stop this Worker only once the question is waiting.
2. In the same browser thread answer `Shanghai`. While that answer is still queued, use the R3 `mismatch <thread-id>` command for this thread, then restart the product Worker with the interactive model. This changes only the queued answer's target in the disposable database.
3. Reopen the same thread. The mismatched run fails with `checkpoint_answer_missing`, with zero model requests and zero new business receipts for that run. The earlier file receipt and original question remain visible. No Agent reply treats the queued city or an unrelated supplement as the missing answer.
4. To exercise the supplement-only input variation, run `uv run pytest -v tests/test_deep_worker.py -k checkpoint` and inspect the missing-answer parameter cases alongside the UI observation. Stop the product Worker before the next case.

**Evidence.** Record the pending question and run IDs, the unchanged earlier receipt, and the failed run's public reason and empty provider/tool counts. Distinguish the injected browser path from the automated input variation.

## W3 — Reclaim a cancelled run without reading the README twice

1. Start the tool Worker and create a fresh v1 baseline. In D switch to v2. In that thread send `First refresh the README from GitHub, then tell me the startup command.` At C enter the fresh-source decision below. Wait for B to print `GET README v2` and for C to ask for the next response.
2. Before answering that extraction prompt, confirm the v2 tool receipt through the thread detail (reload it if necessary), then press Ctrl+C in B. The tool result is already saved and the terminal answer has not been committed. At C enter the following quote response to release the abandoned connection; a broken-pipe message for that old connection is possible.

   ```text
   say {"source":"fresh","document_question":"What is the startup command?","remaining_request":"","required_tools":[]}
   say {"quotes":["Run make launch."]}
   ```

3. Copy this run ID from **Execution log** or the authenticated detail. In D run `uv run python "$AGENTOS_QA_DIR/recovery-worker.py" expire RUN_ID` after replacing `RUN_ID`. Alternatively wait for the 120-second lease expiry. Restart B using the same database and v2 source. Record the new PID. If the source planner asks again, enter the same fresh decision; give the same quote on the extraction prompt.
4. Check the final answer contains `Run make launch.` and the v2 source URL. Across both Worker processes count exactly one `GET README v2` and one successful v2 receipt for that run. The same run is reclaimed and has only one completed delivery in the original thread.

**Evidence.** Save both PIDs, the run ID, its v2 receipt, the count of v2 provider requests and the final answer with source.

## T1 — Honor an explicit refresh even when restricted to README evidence

1. Create a fresh v1 baseline, switch to v2 and send in the same thread `Only use the README, but first get a fresh copy from GitHub. What is the startup command?` At C enter the fresh-source decision and the v2 quote from W3. Expect one new read, one v2 receipt and a completed answer with the exact v2 command and its v2 link.
2. Repeat in a new v1 baseline thread using a Simplified Chinese paraphrase of that same request: require README-only evidence, explicitly request the latest GitHub copy first, and ask for the startup command. Switch back to v2 before sending it. Return the same two model responses. Check the new receipt, grounded command and source just as in step 1.
3. Switch to `fail` in D. In the same thread submit the refresh request again and have C return the fresh-source decision. Expect one failed README read and a failed run. The existing successful receipt remains available as history. The current run must show that the refresh failed and must not report an outdated command as newly obtained.

**Evidence.** Retain the v1 baseline receipt, one v2 receipt and source for each language, and the failed refresh's distinct run ID, business receipt and terminal reason.

## T2 — Refresh the same repository after its first read failed

1. Set source to `fail`. Create a **new** QA Reader task with `Read the README of https://github.com/qa/manual.` At C enter `calls [{"name":"github_readme","args":{"repo":"qa/manual"}}]`. Look for the failed read and terminal failure. Verify this thread contains no successful README receipt.
2. Switch D to v2. Continue that original thread with `Get a fresh copy of the same repository's README and give me the startup command.` Omit the repository name in this follow-up. At C enter the fresh decision and v2 quote from W3.
3. Expect one successful v2 read of `qa/manual` and an answer with `Run make launch.` and its v2 source. The failed earlier run remains visible and the user is not asked to restate the repository.

**Evidence.** Record both run IDs and receipt statuses, the follow-up message without a repository name, and the final source URL.

## T3 — Combine the saved v1 passage with current Shanghai weather

1. Create a fresh v1 baseline. Switch the upstream to v2 so an accidental refresh would be observable. Send `Use the saved README to tell me how to start it, and check the weather in Shanghai.`
2. Enter these responses in C in order, waiting for each request. The first selects the saved source. The second quotes it. The last two run the weather tool and finalize its result.

   ```text
   say {"source":"saved","document_question":"What is the startup command?","remaining_request":"Look up Shanghai weather.","required_tools":["weather"]}
   say {"quotes":["Run make serve."]}
   calls [{"name":"weather","args":{"city":"Shanghai"}}]
   say Shanghai 19 °C.
   ```

3. Reopen the thread and check one final answer contains `Run make serve.`, the v1 source URL and Shanghai at 19 °C. The follow-up run has one weather receipt, zero new GitHub reads, and four model requests with four receipts. Its business calls are distinct from the earlier baseline.

**Evidence.** Save the final answer, v1 receipt, follow-up weather receipt and per-run request/receipt counts.

## T4 — Resume the weather part after the README passage was verified

1. Create a fresh v1 baseline. Send `Use the saved README to give me the startup command. Also check the venue weather. Ask me for the city.` At C enter the three responses below.

   ```text
   say {"source":"saved","document_question":"What is the startup command?","remaining_request":"Get venue weather and ask for its city.","required_tools":["weather"]}
   say {"quotes":["Run make serve."]}
   calls [{"name":"ask_user","args":{"text":"Which city is the venue in?"}}]
   ```

2. At **Waiting for your reply**, record the question ID and original thread URL. Refresh. To exercise process replacement at the question boundary, stop B when it is idle and restart the same tool Worker. In the original thread answer `Shanghai` once. At C enter `calls [{"name":"weather","args":{"city":"Shanghai"}}]`, followed on the next prompt by `say Shanghai 19 °C.`.
3. Confirm the wait and resumption are two runs of the same thread. The final answer contains `Run make serve.`, the v1 URL and Shanghai at 19 °C. Across the wait and resumed run there is one weather receipt and no further GitHub read.

**Evidence.** Save the two run IDs, question ID, thread URL, weather receipt and complete final answer across refresh.

## T5 — Combine a fresh v2 read with an independent weather lookup

1. Start from a fresh v1 baseline and switch to v2. Send `First refresh the README and tell me how to start it. Check Shanghai weather too.` In C enter these four responses.

   ```text
   say {"source":"fresh","document_question":"What is the startup command?","remaining_request":"Look up Shanghai weather.","required_tools":["weather"]}
   say {"quotes":["Run make launch."]}
   calls [{"name":"weather","args":{"city":"Shanghai"}}]
   say Shanghai 19 °C.
   ```

2. Inspect the follow-up run's two successful business receipts. One reads `qa/manual` at v2 and the other reports Shanghai at 19 °C. Count one upstream v2 read and one forecast. Compare the actual v2 text, source and temperature with the single completed reply.
3. Refresh the thread and compare counts, run ID and final message. The v1 baseline is still visible separately. The new answer cites only the selected v2 source for its startup claim.

**Evidence.** Record both follow-up receipt IDs, their model turn/run associations, four model requests/receipts and the final sourced result.

## T6 — Reuse a forecast only within the same run and resolved location

1. Start a fresh QA Reader task with `Look up Shanghai, confirm it using its Simplified Chinese name, then check Singapore.` Use this controlled Worker with both callable wrappers from setup. In C enter one line per request. The JSON escape in the second call decodes to the Simplified Chinese name for Shanghai.

   ```text
   calls [{"name":"weather","args":{"city":"Shanghai"}}]
   calls [{"name":"weather","args":{"city":"\u4e0a\u6d77"}}]
   calls [{"name":"weather","args":{"city":"Singapore"}}]
   say Shanghai 19 °C. Singapore 27 °C.
   ```

2. Both Shanghai queries resolve to location 1. Singapore resolves to location 2. Count only two upstream forecast lines (`GET FORECAST 1` and `GET FORECAST 2`) in B and two weather receipts in the thread. Inspect the execution log for the reused receipt reference. The second model tool result must correspond to the first Shanghai observation.
3. In the same thread send `Refresh Shanghai weather now.` In C enter `calls [{"name":"weather","args":{"city":"Shanghai"}}]` and then `say Shanghai 19 °C.` Expect one additional `GET FORECAST 1` and one new receipt in this new run, even when the temperature is unchanged.

**Evidence.** Record both run IDs, location IDs, the two sets of forecast counts, the reused receipt reference and the new receipts. Stop B and C after the last case.

## Scenario coverage

| Spec scenario | Case |
| --- | --- |
| The next task completes after an unexpected execution failure | W1 |
| A resumed checkpoint has no answer for its pending question | W2 |
| Worker shutdown during an in-flight run | W3 |
| Refresh takes precedence over a restriction to README sources | T1 |
| Refresh a known repository after a failed read | T2 |
| Reuse a saved README and look up weather together | T3 |
| Weather needs a clarification before the complete answer | T4 |
| A refresh accompanies another tool request | T5 |
| Equivalent city names use one forecast | T6 |

For the engineering and live acceptance task, run the locked dependency, lint, strict type, coverage and package checks from `AGENTS.md`. Run `uv run pytest tests/acceptance_ui.py` for the browser regressions and `uv run python tests/acceptance_tool_wheels.py --builtins-only` for the separate fresh-workspace GLM-5.4, GitHub and Open-Meteo run with a Worker replacement. Record these outputs alongside the W/T cases. Use the live receipts for provider acceptance and the fixed samples above for reproducible failure and scope checks.
