# Model connections and conversation turns

## Setup

Use a disposable workspace with separate API and Worker processes as described in `README.md`. Prepare an administrator and a regular Agent author. For deterministic endpoint checks, start two copies of `uv run python testcases/model_fixture.py` in separate terminals using `--port 5196` and `--port 5197`. Their base URLs are `http://127.0.0.1:5196/v1` and `http://127.0.0.1:5197/v1`. They print the requested model and wait for a terminal reply. Use the fixture for timing and endpoint checks. Use real Qwen and GLM endpoints for the live PR scenario, with a disposable fixture PR and its tool ledger to observe external operations. Collect model labels, usage and tool outcomes as evidence. Omit secrets from all evidence.

## TC-01 — Configure two services concurrently and enforce administration

1. Sign in as administrator. Open model connections. Add “Local Qwen” pointing to port 5196 with model ID `qa-qwen`. Add “Hosted GLM” pointing to port 5197 with model ID `qa-glm`. Set Local Qwen as the workspace default.
2. In another browser session, sign in as the regular author. Create “Reviewer” with instructions “Answer the member's request”, selecting Local Qwen explicitly. Reopen the Agent and confirm both choices appear and Local Qwen is selected. Switch the interface language and confirm the choices retain their names and selection.
3. As the administrator, save a disposable credential on Hosted GLM, reopen the editor and inspect the connection-list and detail responses. Check that the existing secret value is absent. Capture the administrator's connection update request shape using browser developer tools.
4. From the author's session, attempt the same mutation using that session's request headers and a harmless label change. Expect access denied. Reopen as administrator and check the original label and default remain. Record the response status and the two available choices.

## TC-02 — Continue a reviewed PR with another model and inspect receipts

1. In a fresh QA workspace, register real Qwen and GLM connections and create Reviewer on Qwen. Enable the read and merge tools of the disposable GitHub fixture. Connect a fixture user with the required execution grants. Use a fixture PR whose diff contains a distinctive change and whose merge ledger starts empty.
2. Start a thread with Reviewer: “Review this PR, mention one concrete change and wait for my next instruction.” Supply the fixture PR link. Wait for the review. Record the cited change, thread link, Qwen receipt and empty merge ledger.
3. In a second tab edit Reviewer to select GLM. Save. Return to the same thread and send “Repeat the change you found, then merge the PR we reviewed.”
4. Expect the earlier finding and the tool-confirmed merge result in the original thread. Check the fixture ledger for the same PR and authorized member. Refresh the thread. Verify Qwen receipts on the first turn and GLM receipts on the second. Compare the usage breakdown to the received tokens and the existing pricing coverage for each model.
5. Repeat on a fresh fixture PR and thread whose bound Agent version only grants PR reads. Add the merge grant when switching the Agent to GLM. Request the merge in that old thread. Expect GLM on the new turn with zero merge calls. Record the log and fixture ledger for both runs.

## TC-03 — Keep an accepted turn stable and switch on the next member answer

1. Use TC-01's two fixture endpoints. Set Reviewer to Local Qwen. Send “Ask me which file to review.” When terminal 5196 displays the request, leave it pending.
2. In another browser tab change Reviewer to Hosted GLM. In terminal 5196 answer with `calls [{"name":"ask_user","args":{"text":"Which file?"}}]`. Wait for the question card. The active turn still belongs to Qwen.
3. Answer “README” in that card. Expect the next model request at terminal 5197 for `qa-glm`. Enter `say I will review README.`. Check both the original question and answer appear in the same thread. Record the two terminal model lines and the execution log.
4. Repeat in a fresh QA thread with the Worker stopped before sending the message and Local Qwen selected. After the message is queued, change Reviewer to Hosted GLM and start a replacement Worker against the same DB. Confirm the queued request still reaches 5196. Complete it with `say First turn finished.`, send another message and confirm it reaches 5197. Record both receipts.

## TC-04 — Route and delegate using the effective model

1. Set Local Qwen as default. Create a parent Agent with the inherit-default option and a specialist explicitly set to Local Qwen. Authorize the specialist for the parent. Use two real QA connections for the routing and delegation checks.
2. Open conversations with both Agents and complete one short request each. Change the workspace default to Hosted GLM.
3. Follow up in both original threads. Check that the parent uses GLM and the specialist still uses Qwen.
4. With multiple eligible Agents, submit a new request through Router without a mention. Inspect the routing receipt for GLM. From the parent request a scoped assignment to the specialist. Inspect the child receipt for Qwen and the synthesis receipt for GLM. Record the parent, child and routing breakdowns.

## TC-05 — Upgrade an existing workspace

1. On the previous release, initialize a disposable workspace with an environment-provided endpoint and default model. Create one Agent inheriting the default and one with an explicit model ID served by that endpoint. Complete a turn for each. Save their thread links and the recorded model and usage values.
2. Stop the test Worker, queue an additional turn and stop the test API. Upgrade both processes against the same disposable database and credential source. Start the API and Worker.
3. Verify the queued turn uses its pre-upgrade effective model. Reopen both existing threads and compare the old receipts with the saved values. Submit a new message to each. Check both reach the original endpoint using their expected model IDs.
4. Add a second connection and switch the explicit Agent to it. Send a follow-up in its existing thread and check only that new turn's model changes. Record the before and after receipts.

## TC-06 — Verify Fernet storage and credential handling across Workers

1. Use only a disposable database and a test provider that rejects unauthenticated requests. Provision a freshly generated Fernet master key through `AGENTOS_CREDENTIAL_KEY` to the QA API and Worker. Configure the provider to accept a distinct, disposable test API key.
2. In the administrator's model connection editor, save the test provider key. Reopen the form and verify that it shows the configured status. Inspect save and read **responses**, API and Worker logs, and the thread's usage receipts after a successful call. Neither secret should appear. Repeat after replacing the test provider key and updating the fixture to expect the replacement.
3. Open the disposable database read-only. In a local check, pass the stored credential value to `Fernet(master_key).decrypt` and assert in memory that it equals the replacement test key. Search the database and its write-ahead log, if present, for the original and replacement plaintext values and the master key. Record only the pass/fail results.
4. Stop the QA Worker. Start a replacement using the same database and deployment master key. Send another message to the test Agent. Confirm the fixture accepted the expected credential and the thread received the reply. Record the successful request count without capturing its authorization header.
5. Restart only the QA API with the master key unset. Try replacing the stored key. Repeat with a malformed master key. Both attempts must fail with a credential configuration error. Restore the correct master key and repeat the provider call. Confirm that the last successful credential still works and neither rejected value was persisted. Record error categories and success counts.
