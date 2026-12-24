# Manual acceptance: upload, publish and use a Python tool wheel

Test the VM/local-process deployment on one machine. The main flow runs one API and two independent Workers. A plugin administrator uploads the wheel, an ordinary author sees it become selectable, and a third Worker executes a task using a new installation. Record each case as passed, failed or unexecuted. Keep the case ID, package digest, Worker and instance IDs, observations and any task/receipt IDs.

## Prepare an isolated installation

Use a new **zsh** terminal at the repository root, a free port 5195, Python 3.12+, uv, PostgreSQL (`agentos_test`), and two independent browser profiles. For live model cases configure server-side GLM-5.4 and outbound weather access as described in `testcases/README.md`. Use the same terminal throughout this setup so that its QA paths and process IDs are available. Start with a new disposable schema in `agentos_test` each time a case asks for a fresh installation.

```zsh
uv sync --locked
export AGENTOS_WHEEL_QA="$(mktemp -d "${TMPDIR:-/tmp}/agentos-wheel.XXXXXX")"
export AGENTOS_WHEEL_SCHEMA="qa_wheel_$(date +%s)"
export AGENTOS_DB="postgresql:///agentos_test?options=-csearch_path%3D${AGENTOS_WHEEL_SCHEMA}"
export AGENTOS_CREDENTIAL_KEY="$(uv run python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
export AGENTOS_API_URL=http://127.0.0.1:5195
export AGENTOS_HOST=127.0.0.1 AGENTOS_HTTPS=0 AGENTOS_USER=owner
read -rs 'AGENTOS_PASSWORD?Choose the QA owner password: '
export AGENTOS_PASSWORD
uv run agentos init
uv run agentos add-member teammate
uv build --wheel --out-dir "$AGENTOS_WHEEL_QA/dist" examples/timezone_tool
QA_WHEEL="$AGENTOS_WHEEL_QA/dist/agentos_timezone-1.0.0-py3-none-any.whl"
QA_DIGEST="$(.venv/bin/python -c 'import hashlib,sys; print(hashlib.file_digest(open(sys.argv[1],"rb"),"sha256").hexdigest())' "$QA_WHEEL")"
QA_TOKEN_A="$(.venv/bin/python -c 'import secrets; print(secrets.token_hex())')"
QA_TOKEN_B="$(.venv/bin/python -c 'import secrets; print(secrets.token_hex())')"
QA_TOKEN_C="$(.venv/bin/python -c 'import secrets; print(secrets.token_hex())')"
AGENTOS_PLUGIN_ADMIN=owner AGENTOS_WORKER_TOKENS="{\"qa-a\":\"$QA_TOKEN_A\",\"qa-b\":\"$QA_TOKEN_B\",\"qa-c\":\"$QA_TOKEN_C\"}" \
  .venv/bin/agentos serve --port 5195 >"$AGENTOS_WHEEL_QA/api.log" 2>&1 &
QA_API_PID=$!

start_qa_worker() {
  local worker_id="$1" worker_token="$2"
  AGENTOS_WORKER_ID="$worker_id" AGENTOS_WORKER_TOKEN="$worker_token" \
    AGENTOS_PLUGIN_DIR="$AGENTOS_WHEEL_QA/$worker_id" \
    .venv/bin/agentos worker >"$AGENTOS_WHEEL_QA/$worker_id.log" 2>&1 &
  QA_LAST_WORKER_PID=$!
}
```

Open `http://127.0.0.1:5195/`. Sign in as `owner` (workspace & plugin administrator) in the first profile and as `teammate` (member) in the second profile. Inspect processes and installs read-only in PostgreSQL as needed:

```zsh
psql "$AGENTOS_DB" -c 'SELECT worker_id, instance, phase FROM plugin_workers ORDER BY worker_id'
psql "$AGENTOS_DB" -c 'SELECT worker_id, instance, target, status, attempt FROM plugin_installs ORDER BY digest, worker_id, attempt'
```

## WHEEL-01: Upload once and check authorization at partial readiness

**Prerequisites.** Fresh setup above. Two Worker IDs are configured but neither process is running. The only wheel is the unmodified tool built from `examples/timezone_tool/`.

1. Force a reproducible first-install failure **only on B**. Start both Workers with separate directories:

   ```zsh
   mkdir -p "$AGENTOS_WHEEL_QA/qa-b/$QA_DIGEST"
   touch "$AGENTOS_WHEEL_QA/qa-b/$QA_DIGEST/venv"
   start_qa_worker qa-a "$QA_TOKEN_A"
   QA_A_PID=$QA_LAST_WORKER_PID
   start_qa_worker qa-b "$QA_TOKEN_B"
   QA_B_PID=$QA_LAST_WORKER_PID
   ```

   Repeat the first read-only query until both Workers show `active`. Record their distinct IDs and instances.
2. As **owner**, create **QA Clock** with instructions `Ask for a city before looking up weather. Use convert_timezone only when enabled.` Keep the **Web** and **Conversation** capability groups enabled, leave external tools unchecked, save and note v1. As **teammate**, start a conversation and send `What is the current weather at the venue? Ask me for the city.` Keep the **Waiting for your reply** thread URL and question ID. In two **owner** editor tabs, open **Edit** in one tab and **Create agent** in another. Enter an unsaved instruction suffix on Edit and a name and instructions on Create. Keep a capability group checked and a text field focused. Record the model field in each form.
3. As **owner**, open **Platform → Plugins**. Use **Python wheel (.whl)** to select the file at `$QA_WHEEL` (use `printf '%s\n' "$QA_WHEEL"` in the terminal to see the path). Click **Upload wheel** once. The release is `agentos-timezone`, v1.0.0. It lists both original targets. Wait for **1/2 Workers ready**, A **Ready** and B **Failed**. The failure mentions environment creation. Compare the digest in the release response to `$QA_DIGEST`.
4. Check the two already-open **owner** editor forms. **Time zone converter** is absent and the **Web** capability group is still selected. From a separate **owner** tab use browser DevTools to check the save API (while also confirming `teammate` receives HTTP 403 on `POST /api/agents`):

   ```js
   const requestHeaders = {"Content-Type": "application/json", "X-Workspace-Request": "1"}
   const early = await fetch("/api/agents", {method: "POST", headers: requestHeaders,
     body: JSON.stringify({name: "QA Early Access", instructions: "Convert a time.",
       model: "", tools: ["convert_timezone"]})})
   console.log(early.status, (await (await fetch("/api/tools")).json()).tools)
   ```

   Expect 422, no plugin ID in the catalog and no **QA Early Access** in the Agent list.
5. As **teammate**, check that navigation omits **Tool plugins**. In the same DevTools tab, try the management routes below. Use the actual release digest in the retry URL. Expect 403 for all three. In a signed-out window a GET to `/api/plugins` should return 401. In the owner window confirm there is still one release, B has the same failed attempt, and the catalog has not changed.

   ```js
   const releaseDigest = "REPLACE_WITH_QA_DIGEST"
   console.log((await fetch("/api/plugins")).status)
   console.log((await fetch("/api/plugins?filename=agentos_timezone-1.0.0-py3-none-any.whl", {
     method: "POST", headers: {"X-Workspace-Request":"1"}, body: new Uint8Array()
   })).status)
   console.log((await fetch("/api/plugins/" + releaseDigest + "/retry/qa-b", {
     method: "POST", headers: {"X-Workspace-Request":"1"}
   })).status)
   ```

6. In the administrator window switch to Simplified Chinese and back to English. Locate the **same release and B instance** without creating a new attempt. Compare B's localized platform reason and unchanged exit code. For an installation with third-party diagnostic text, run `uv run pytest -v tests/acceptance_ui.py::test_worker_diagnostics_follow_the_selected_language` and compare the external message across both languages. The additional isolated checks `uv run pytest -v tests/test_plugin_api.py::test_admin_permission_and_wheel_delivery tests/test_plugin_api.py::test_unconfigured_admin` verify authenticated byte-for-byte downloads, conflicting/invalid uploads, and disabled management when no administrator is configured.

**Evidence.** Keep the package digest, both instance IDs, screenshots at 1/2 in both languages, unchanged draft values, failed save and management statuses. Leave the failed B install in place for WHEEL-02.

## WHEEL-02: Retry B and publish into open author forms

**Prerequisites.** Complete WHEEL-01. Leave the author forms open. B's failed attempt and A's successful attempt are visible to owner.

1. Record the attempt numbers from the read-only install query. To check reconnection with the other form still online, put only the Create tab offline using its DevTools Network controls. Keep Edit online with its caret in the changed instructions. In the terminal move the marker out of B's intended virtual environment:

   ```zsh
   mv "$AGENTOS_WHEEL_QA/qa-b/$QA_DIGEST/venv" "$AGENTOS_WHEEL_QA/b-first-attempt-marker"
   ```

2. As **owner** click **Retry** on **qa-b**. Wait for B's new attempt to reach **Ready**. Expect **Published** and **2/2 Workers ready**. Run the install query: B's attempt increased by one and A's attempt stayed the same.
3. Without reloading Edit, check that **Time zone converter** appears unchecked. Continue typing in the focused instructions field; your new text appends to the draft. Restore the Create tab to Online. The open Create form must acquire the same unchecked option after reconnecting. Check its draft name, instructions, model and earlier tool selections. Open the Agent list separately. Nothing created the draft Agent or a new version of **QA Clock**.
4. As **teammate** open `/api/tools` and inspect the response. `convert_timezone` appears once. Its definition has `time`, `source_zone` and `target_zone` parameters. In **Tool plugins**, upload the identical wheel again as **owner**. Check the digest and that there is still a single release.
5. In the **owner** Edit form check **Time zone converter** alongside the existing **Web** and **Conversation** capability groups and save. **QA Clock** advances from v1 to v2. Record the newly authorized tool list.

**Evidence.** Save the attempt numbers before/after, one release at 2/2, both preserved drafts, the catalog entry and the saved Agent version. For comparison of two simultaneously online forms, repeat WHEEL-01/02 in a fresh installation, leaving both tabs Online at step 1.

## WHEEL-03: Run the installed tool on v2 and resume a weather-only v1 thread

**Prerequisites.** WHEEL-02 succeeded. Use the author profile, GLM-5.4 and the waiting v1 thread from WHEEL-01.

1. Open **QA Clock** v2, click **Start conversation**, and submit `Use convert_timezone once. Convert 2026-01-12 09:00 from Asia/Shanghai to America/New_York. Report the resulting local date and time. If the tool is unavailable, report that and finish.`
2. When the task completes, open **Tool calls** and **Execution log**. Find one successful business receipt named `convert_timezone`. Compare its arguments and returned data. Expect the three values from the prompt, `local_time` equal to `2026-01-11 20:00`, and `timezone` equal to `America/New_York`. Verify the result in the same thread, one conversion call and model usage attributable to that run.
3. In the **original v1 thread**, answer its pending question with the same conversion request. The task still belongs to v1. Inspect the resumed model request's offered business tools and all receipts. Weather is still authorized. The new tool is absent and the thread has zero accepted conversion receipts, even if the model can infer a time. Refresh and compare both threads' counts.
4. For an automated browser E2E check of wheel publication and built-in tools against an isolated `agentos_test` schema, run `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python tests/acceptance_tool_wheels.py --builtins-only` with Chrome, the configured model and outbound network.

**Evidence.** Retain both thread URLs, Agent versions, original question ID, resumed run ID, plugin parameters, result and per-thread tool counts. Mark a network/provider error separately from a successful plugin conversion.

## WHEEL-04: Dispatch to a new Worker and then a replacement

**Prerequisites.** WHEEL-03 completed, A and B are idle. Owner can view release progress and teammate can submit tasks.

1. Gracefully stop the two QA Workers. Keep the API running.

   ```zsh
   kill -TERM "$QA_A_PID" "$QA_B_PID"
   wait "$QA_A_PID"
   wait "$QA_B_PID"
   ```

2. In a new **QA Clock** v2 conversation submit the WHEEL-03 conversion. Expect **Queued**. Before starting C, create a temporary install failure in C's brand-new directory:

   ```zsh
   mkdir -p "$AGENTOS_WHEEL_QA/qa-c/$QA_DIGEST"
   touch "$AGENTOS_WHEEL_QA/qa-c/$QA_DIGEST/venv"
   start_qa_worker qa-c "$QA_TOKEN_C"
   QA_C_PID=$QA_LAST_WORKER_PID
   ```

3. Wait for C's failed load. Use the read-only queries to check C is `starting` and its attempt failed. The previously published tool is still visible to authors. Refresh the queued thread and check it has no execution claim or conversion receipt. Move C's marker to `$AGENTOS_WHEEL_QA/c-first-attempt-marker` using the same `mv` pattern as WHEEL-02, and click **Retry** on C's failed row.
4. After the successful load C becomes active, the queued run completes, and the thread shows the same real conversion result. The original rollout target counts remain distinguishable from C's catch-up installation.
5. Record C's instance ID. Stop only C with `kill -TERM "$QA_C_PID"` and `wait "$QA_C_PID"`. Submit another v2 conversion while no Worker is running. Start C again using the same `start_qa_worker qa-c "$QA_TOKEN_C"` and assign `QA_C_PID=$QA_LAST_WORKER_PID`. Its new instance must confirm its tools and then complete the task. Compare the two C instance IDs and the two distinct task receipts.
6. Stop C with `kill -TERM "$QA_C_PID"` and `wait "$QA_C_PID"`. Then stop the API with `kill -TERM "$QA_API_PID"` and `wait "$QA_API_PID"`. Keep the temporary database and files for inspection.

**Evidence.** Save the queued task before C is ready, C's failed/ready rows, the new instance ID on restart, both thread IDs and receipts, and the original rollout count.

## WHEEL-05: Compare zero Workers, offline Workers and a joining Worker

**Prerequisites.** Each numbered branch uses a separate fresh installation, with the same trusted sample wheel. Stop the preceding QA processes before reusing port 5195. Define the shell function and credentials again through the setup. Use the owner and author profiles for that installation.

1. **No Workers at upload.** Start only the API, sign in as owner and upload the wheel. Expect **Waiting for Workers** and 0/0. As teammate observe the absent tool. Start A with `start_qa_worker qa-a "$QA_TOKEN_A"` and record its PID. After loading, the release becomes **Published** at 1/1 and the tool becomes selectable. Stop that Worker and API before the next branch.
2. **Offline before upload.** Start only A and wait for `active`. Pause this specific process using `kill -STOP "$QA_A_PID"` after assigning its PID from the helper. Wait at least 35 seconds (heartbeat expiry is 30 seconds), then upload. Expect 0/0 with A outside the original target count. Start B. Wait for 1/1 and publication. Run `kill -CONT "$QA_A_PID"` and check A catches up on the same digest. For the claim timing run `uv run pytest -v tests/test_rollouts.py::test_worker_offline_before_upload_does_not_block_first_online_worker`; its fixture checks eligibility before and after A's matching report. Stop A, B and the API.
3. **Offline after upload.** Start A and B, wait for both to be active, then use `kill -STOP "$QA_B_PID"` just before uploading. Upload immediately, within 30 seconds of B's last heartbeat. Wait for A to load and B to become offline. Expect **1/2**, with B retained as a target. In the author window the tool is absent. If the initial denominator was 1, repeat in a fresh installation with B's recent heartbeat confirmed.
4. **New Worker during that rollout.** Still at 1/2, create the blocked C directory shown in WHEEL-04 step 2 and start C. Inspect its phase and attempt: it remains `starting`, outside the original two targets. Move its marker aside and retry C. Let C finish loading, then send `kill -CONT "$QA_B_PID"`. B loads, the **original** rollout shows 2/2 and each published tool appears once. For an exact check of C's blocked claim while unprepared, run `uv run pytest -v tests/test_rollouts.py::test_rollout_publishes_only_after_last_load_and_keeps_receipts`.
5. **Graceful drain and no eligible Workers.** Run `uv run pytest -v tests/test_rollouts.py::test_explicit_drain_releases_gate_but_all_offline_cannot_publish tests/test_rollouts.py::test_retiring_last_eligible_worker_and_new_worker_loading`. These timed fixtures give B a claimed run, let A load, expire the heartbeat and drain B. Check the first case verifies that publication stays pending while A is offline, B cannot take another run but can finish the one it already owns, and A's next heartbeat publishes. The second case checks that draining both initial Workers retains the pending release until a new, loaded C becomes eligible.

**Evidence.** Record the distinct initial denominators 0 and 2, the stale and recovered instances, C's phase and inclusion in progress, plus individual fixture outcomes. Resume any paused QA processes with `kill -CONT` before gracefully stopping them and the API.

## WHEEL-06: Reject a competing wheel and an invalid entry point

**Prerequisites.** Fresh installation. Prepare A, B and the blocked file for B as in WHEEL-01. The trusted test-wheel builder is in `tests/test_worker_plugins.py`. Run this from the repository root to create three local inputs. Each fixture remains in the QA directory.

```zsh
.venv/bin/python - <<'PY'
import os
from pathlib import Path
from runpy import run_path

build = run_path("tests/test_worker_plugins.py")["wheel"]
root = Path(os.environ["AGENTOS_WHEEL_QA"]) / "variants"
root.mkdir()
(root / "other_clock-1.0.0-py3-none-any.whl").write_bytes(build(
    name="other-clock", extra='\nasync def other(args): return "other"\ntool["call"] = other\n'))
(root / "invalid_clock-1.0.0-py3-none-any.whl").write_bytes(build(
    name="invalid-clock", entry="invalid_clock = agentos_timezone:tool",
    extra='\nasync def wrong(): return "wrong"\ntool["call"] = wrong\n'))
(root / "agentos_timezone-1.0.0-py3-none-any.whl").write_bytes(build(
    extra="\n# Same distribution and version, different artifact bytes.\n"))
PY
```

1. Upload the original `$QA_WHEEL` and wait for A ready / B failed at 1/2. Upload the **variant** with the original distribution and version. Capture the upload status in Network (409). The original release, digest, target list and attempts persist.
2. Upload `other_clock-1.0.0-py3-none-any.whl`. It is a different package claiming the original `convert_timezone` ID. A already loaded the original. On B the competing wheel can load locally but the server rejects the tool conflict. Inspect its failure, then remove the original B marker and retry **B on the original release**, not the competing release. The original becomes **Published**, 2/2.
3. Verify B can execute the original implementation: drain and wait for A, enable the published tool for a new Agent and run WHEEL-03's conversion on B. Its result is the structured New York local time, not the competing package's text. The conflicting release remains unpublished.
4. Upload `invalid_clock-1.0.0-py3-none-any.whl`. Its async callable accepts zero positional arguments. Wait for the Worker failure identifying the tool and inspect `/api/tools` as teammate. `invalid_clock` is absent and the valid original tool remains available. Switch languages. Record the displayed reason and unchanged tool ID.
5. For the reserved built-ins and a Worker that loses a report response, run `uv run pytest -v tests/test_rollouts.py::test_definition_mismatch_and_reserved_id_keep_existing_registry tests/test_worker_plugins.py::test_lost_report_response_reconciles_same_attempt`. Inspect the outcomes for both accepted and rejected reports. Leave all primary QA evidence in its temporary directory.

**Evidence.** Save the 409 response, package IDs, per-worker failures, successful B retry of the original digest, actual receipt from B, and the catalog after the invalid-signature attempt.

## WHEEL-07: Fence old reports after retry and preserve attempts on upgrade

**Prerequisites.** Use a repository-root terminal with the synced QA dependencies. These controlled API cases use disposable schemas inside PostgreSQL `agentos_test` (`AGENTOS_TEST_DB_URL=postgresql:///agentos_test`) and an in-process Worker service identity so the tester can submit old and new reports in an exact order. No live Worker should point at these disposable schemas.

1. Start the retry case in the Python debugger with `uv run pytest -qs --trace tests/test_plugin_api.py::test_retry_fences_previous_reports_and_replays_current_ack`. At the first debugger prompt type `list`. Use `list <line>` with a source line from `rg -n 'original =|retry =|success =|release,|assert.*published' tests/test_plugin_api.py` to locate the assertion after the retry and the final release assertion. Set a breakpoint with `b <line>` on the line beginning `success =` and another on the final assertion checking that the release is published. Type `c`.
2. At the first breakpoint inspect `p original["attempt"], retry["attempt"]` and `p worker("heartbeat")["releases"]`. The new attempt is larger and still pending. The fixture has already replayed a late success, a late failure and a legacy failure. None ended the current attempt. Type `p client.get("/api/tools").json()["tools"]`: the test tool `clock` is absent.
3. Type `c` to reach the second breakpoint after the current success has been acknowledged twice. Inspect `p release["state"], release["ready"], release["total"]` (published, 1, 1) and `p client.get("/api/tools").json()["tools"].count("clock")` (1). Type `c` and record the pytest result.
4. Run `uv run pytest -v tests/test_plugin_api.py::test_migrate_worker_attempt_preserves_existing_install`. This fixture removes the historical attempt field only in its own temporary database, initializes again, checks the original failure, retries and initializes once more. Expect its assertion for retained attempt number 2 to pass. To repeat the full independent real wheel rollout after these controlled tests, run `uv run python tests/acceptance_tool_wheels.py` with the live credentials, accessible dependencies and Chrome.

**Evidence.** Save old/current attempt numbers, intermediate pending assignment, final release/count and the separate migration result. Record the GLM run only if it was actually executed.

## Archived scenario coverage

| Archived spec scenario | Manual case |
| --- | --- |
| Upload once and see the deployment targets | WHEEL-01 |
| An ordinary account requests administrative operations directly | WHEEL-01 |
| The final Worker loads the wheel successfully | WHEEL-01, WHEEL-02 |
| A target Worker fails installation or goes offline | WHEEL-01, WHEEL-02, WHEEL-05 |
| A Worker goes offline before upload | WHEEL-05 |
| Retry an installation and handle a late report | WHEEL-07 |
| Different wheels declare the same tool ID | WHEEL-06 |
| The entry point cannot accept the argument dictionary | WHEEL-06 |
| Switch the display language of an installation error | WHEEL-01, WHEEL-06 |
| A Worker leaving service finishes its current task | WHEEL-05 |
| Installation has completed and no Worker can claim tasks | WHEEL-05 |
| No Worker is serving at upload time | WHEEL-05 |
| Scale up or recover after publication | WHEEL-04 |
| A new Worker comes online during a rollout | WHEEL-05 |
| A partially ready tool cannot be authorized | WHEEL-01 |
| An open configuration page receives a catalog update | WHEEL-02 |
| The new version executes the time-zone tool | WHEEL-03, WHEEL-04 |
| Resume an existing thread | WHEEL-03 |

The archived specs and original verification record are under `openspec/changes/archive/2026-12-09-distribute-tool-wheels/`.
