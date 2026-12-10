# Manual end-to-end cases for HTTP MCP connections

## Shared setup

Run these cases in a disposable workspace. Use the loopback fixture and credential setup in `README.md`.

1. From the repository root, follow `README.md` to initialize a fresh database, provision owner, teammate and outsider, and configure a model. Set `AGENTOS_PLUGIN_ADMIN=owner` in the API environment. Give the API and both Worker terminals the same database, credential encryption key and checkpoint location.
2. Start the API with `uv run agentos serve --port 5184`. Start Worker A with `uv run agentos worker`. Keep a second terminal ready for Worker B using the same command. In the handoff case only one Worker should run at a time.
3. Start the test service with `uv run python tests/mcp_fixture.py --port 5190 --clock-file /tmp/super-agent-pr-clock`. Open its local control page at `http://127.0.0.1:5190/`. Reset the fixture before each independent case, then configure its required grants again. It supplies anonymous, bearer and OAuth MCP URLs, public client details, test consent identities, disposable token inputs and controls to expire or revoke a grant. Select Use GitHub settings, then replace the URL with the fixture OAuth address, set the client ID to workspace-test and use the API origin for the callback.
4. For an automated process handoff using a fresh database, two Worker processes and a local model, run `uv run python tests/acceptance_mcp_skills.py`. Its authenticated read uses the local fixture.
5. The fixture seeds PR 17, titled “Fix checkout totals”, in the fixture's private repository `demo/billing`. Identity Alice can read it. Identity Bob can connect but lacks repository access. Open separate browser profiles for owner (Alice), teammate (Bob) and outsider. For MCP-01 through MCP-08 the thread connection controls refer to Execution. Save redacted screenshots, task links and provider call counts. Exclude credentials, callback URLs with codes, and authorization headers from evidence.

### MCP-01 — Discover a catalog while a Worker is running

**Scenarios** — Discover tools without deploying a Worker package. Discover a protected server.

1. As owner open Connections, register the fixture's anonymous URL as “Demo Catalog” and refresh discovery. The fixture returns one tool per page.
2. Inspect the complete listing. Expect both `read_pr` and `read_diff`, including the second page. Register a second endpoint exposing `read_pr` and confirm the two server groups remain distinct.
3. Register “GitHub Demo” with the fixture's protected OAuth URL, configured client and callback. Connect as Alice for discovery and refresh. As teammate open the Agent creation form before connecting a personal GitHub account. Expect to see the tool descriptions.
4. As teammate open the management route and attempt the same registration using the management request from step 1 under the teammate session. Expect access denied and an unchanged catalog. Record both catalog groups, the denied status and Worker A's uninterrupted uptime.

### MCP-02 — Bind tools on create and edit

**Scenarios** — Create and edit a remote tool selection. Inspect an authorized remote call.

1. As owner create “PR Reader” with only Demo Catalog's `read_pr` selected. Start thread T1 and ask “Read demo/billing PR 17.” Open Tool calls and record the server, tool and run.
2. Edit PR Reader, also enable `read_diff`, save and start T2. Ask for the diff in T1 and in T2. Only T2 should produce a diff receipt and an increment to the fixture's diff-call counter.
3. In both threads request “Post the comment Approved on PR 17.” Leave `post_comment` unchecked. Confirm zero comment invocations. Add another fixture tool, refresh the catalog and reopen the editor. The new option should be unchecked.
4. Using the same Agent save request in the disposable workspace, substitute an unknown tool ID. Expect rejection and an unchanged version. Record both version identifiers, the receipts and external counts.

### MCP-03 — Access a private PR with two bearer credentials

**Scenario** — Use a personal token for a private read.

1. As owner register the fixture's bearer endpoint, discover with Alice's disposable credential, and grant its read tool to “Private Reader”. Start a thread, connect with Alice's token and ask “Fetch a fresh copy of demo/billing PR 17.”
2. Invite teammate, who connects with Bob's token. As teammate explicitly ask for a fresh read of PR 17 in that thread. Compare the calls in the fixture by account and run.
3. Expect Alice's success and Bob's denial. Bob can still see the previously published title. Inspect Tool calls, Execution log and client-readable connection details. Record the two outcomes and confirm that these surfaces omit the credentials.

### MCP-04 — Follow shared work without GitHub

**Scenario** — Follow a shared conversation without a GitHub account.

1. Start a thread bound to GitHub Demo, publish a PR summary as owner and invite teammate. Start with teammate disconnected. Open the invitation in the teammate profile and sign in to the workspace.
2. On first entry select “View conversation only”. Read the owner's summary. Have owner post “Review complete” and watch it arrive. Post “Thanks” as teammate and reopen the thread. Expect no repeated entry prompt and a visible connection action.
3. Switch the interface to Simplified Chinese, then back to English. Verify localized connection controls and the same thread history. Open a second, new GitHub-enabled thread as the same invited member and confirm the first-entry choice is specific to the thread.
4. Open the original link as outsider. Expect access denied. Record the member's view, live update, persisted choice and the denied view. The fixture should show no protected read from simply viewing history.

### MCP-05 — Connect, reuse, disconnect and reconnect

**Scenarios** — Reuse and disconnect a personal connection. Return to the thread after authorization or reconnect. Decline a pending connection.

1. As teammate open a GitHub Demo thread, select “Connect GitHub”, authorize Bob and record the thread URL before and after consent. Expect the same thread and Bob's connected identity. Open another thread using GitHub Demo. It should reuse Bob's connection.
2. Disconnect in the first thread. Check the second thread as teammate and the original thread as owner. Only teammate should need to reconnect. Both profiles can still read history. A thread with only the built-in weather tool should open without a GitHub entry prompt.
3. As teammate request a fresh protected read, choose to continue viewing at the authorization prompt, then connect from the thread header. Confirm the declined operation ended and the provider count for that operation stayed zero after reconnection.
4. Wait 121 seconds for the fixture access token to expire with a valid refresh grant, then request an authorized public read. Expect success without a prompt. Revoke the grant, request another read and choose “Reconnect GitHub”. Reauthorize Bob and confirm return to the original thread. Record visible states and redacted provider outcomes.

### MCP-06 — Hand off a waiting request from A to B

**Scenario** — Replace the Worker during consent.

1. Disconnect owner from GitHub Demo, enter an owner thread in viewing mode and submit “Fetch demo/billing PR 17 now.” Leave consent pending. Record thread URL and task ID. Run an unrelated anonymous task to confirm Worker A is free.
2. Stop Worker A with Ctrl+C. While all Workers are stopped, complete the pending request's OAuth flow as Alice. Return to the thread. Start Worker B with `uv run agentos worker`.
3. Wait for the task to complete. Check that the result is “Fix checkout totals” in the original thread and the provider shows exactly one PR read. Revisit the consumed callback in the original browser. Expect no extra read or duplicate reply.
4. Record the task, run receipts, Worker process change and provider counter. Omit the callback URL from the report.

### MCP-07 — Delegate using the initiating member's identity

**Scenarios** — Replace the Worker during consent. Inspect an authorized remote call.

1. Configure a child Agent with the GitHub Demo read tool. Configure a parent “Project Assistant” with that child selected and no direct GitHub tools. As owner start a parent thread and invite teammate.
2. Connect Alice as owner and Bob as teammate. As teammate ask “Delegate a fresh read of demo/billing PR 17 to the configured reader.” Inspect child evidence and the fixture's identity log.
3. Expect a denial for Bob in the child and a corresponding outcome in the parent thread. As owner request the same delegated read. Expect success for Alice under the child run. Record both child receipts and check that the parent has no direct read receipt.

### MCP-08 — Confirm interoperability with GitHub's hosted service

**Scenarios** — Discover a protected server. Use a personal token for a private read. Return to the thread after authorization or reconnect.

1. Use a disposable private GitHub repository with an open PR. Record its URL and title. Prepare a read-only fine-grained PAT and a registered OAuth client for the deployed callback. Use a test account authorized for that repository. Keep all credentials in private inputs.
2. As administrator register the GitHub preset with the official endpoint `https://api.githubcopilot.com/mcp/` and OAuth. Connect for discovery, find the provider's actual pull-request read tool and grant it to a new Agent. As a fresh connected-workspace member with repository access, open a task, choose “Connect GitHub”, consent and ask for the current title of the test PR.
3. Compare the reply with the PR on GitHub. Inspect the receipt and verify it identifies the GitHub connection and the original task. Disconnect, register the same endpoint as a separate bearer connection and repeat the read using the PAT and an Agent bound to that server.
4. Record the two connection modes, PR URL or redacted identifier, observed title and receipt references. Report any missing client registration, repository grant or provider access as an unexecuted live step. Keep fixture outcomes separate from these live results.

## PR tracking setup

Set the loopback API and clock variables from README on both processes. Use the control page’s operation, PR, identity and seconds fields and select Apply. Sync tokens are alice-sync and bob-sync. Use alice-sync-refresh for renewable Sync. Execution tokens are alice-read, bob-read or bob-write after granting write access. Use the shared workspace above. For MCP-09 through MCP-12 the fixture provides two PRs (17 and 18), independent credential labels, per-PR permissions, a controllable clock and a redacted request ledger. Create the PR Reader Agent with read and diff tools. Enable its comment tool only for the external publication test. Use separate signed-in profiles for each member. Start each case with fresh grants and empty tracking state.

### MCP-09 — Use separate tokens for one member

**Scenario** — One member supplies two tokens.

1. As owner open Connections and configure Alice's read-only token under Sync. Configure a second token under Execution for the same GitHub provider. Inspect the two independent statuses.
2. Track PR 17 and request a fresh diff in its thread. Check the fixture ledger for the Sync label on the poll and the Execution label on the requested diff.
3. Disconnect Execution. Advance the fixture clock one minute and request the diff again. Polling should continue and the diff request should ask owner to connect Execution. Restore Execution, revoke only Sync and confirm an execution read still works.
4. Record both statuses, the redacted credential labels and the evidence for each request. Confirm neither secret appears in messages, cards or receipts.

### MCP-10 — Start and edit tracking from a general Agent

**Scenario** — Manage a tracking interval from the original conversation.

1. With owner connected for Sync, publish “Track https://github.com/demo/billing/pull/17” in Router. Publish a second tracking task for PR 18 through the task form. Confirm both reads occur immediately and the form offers no interval setting.
2. Track PR 17 again in the original Router session. Expect the same thread and no extra recurring job. Add a commit and an ordinary comment to PR 17. Add a separate comment to PR 18.
3. With the fixture clock held at 59 seconds after publication, check that neither task has polled again. Advance one second. Verify both poll, both PR 17 updates appear in its thread and the PR 18 comment appears only in its own thread. Restart Worker A as B.
4. In the PR 17 thread ask “Poll every ten minutes”, then “Keep tracking”. Inspect the saved interval in the tool response. After one minute Worker B should poll only PR 18. After ten minutes verify the next PR 17 poll. Record times, source links and model usage for idle polls. Expect no additional conversation message or model call. For live acceptance use a disposable GitHub PR, post an ordinary comment and check it appears once after a scheduled sync. Record the observed delay separately.

5. In the provider test harness, give a normal comment and an inline review comment different update timestamps. Poll once, replace the Worker, and inspect the two next requests: each feed should request its own timestamp minus one second. Update just the normal comment and fail the inline feed temporarily. Verify the thread and both stored positions remain unchanged after the failed poll. Restore the inline feed, poll twice and confirm the edit appears once and the inline cursor has not moved. For a track upgraded from the old schema, the first requests use the previous successful poll time minus one second. The deterministic transport regression covers these inputs in `tests/test_pr_tracking.py`.

### MCP-11 — Take over a paused PR without changing other tasks

**Scenario** — Resume from the last successful sync.

1. Track PRs 17 and 18 as owner. Invite teammate and a second eligible test member to PR 17. First expire a renewable Sync access token while keeping its refresh grant valid. Advance one minute and verify polling continues with the same owner.
2. Remove Alice's read access to PR 17 only. Advance one minute and check a single recovery card with reason and last successful time. PR 18 should continue. Add a PR 17 comment while it is paused.
3. As teammate try “Resume sync with my account” with a Sync token lacking access. Expect the card to remain open. Grant teammate and the other invited member read access. Submit the recovery action from both profiles. Try opening the thread link from an uninvited account as well.
4. Verify one winner, one catch-up copy of the comment, the resumed original schedule and unchanged task authorship. The uninvited account should have no access. PR 18 and both users' Execution connections should retain their previous settings. Record the cards, source event ID, active sync owner and both task histories.

### MCP-12 — Approve a review or external publication

**Scenarios** — Approve or ignore the proposed action. A teammate clarifies an approved review.

1. Track PR 17 with Alice's Sync connection. Invite teammate and grant Bob repository read access for Execution. Have a fixture identity without a Super Agent account comment “The API changed” and then “@Agent review the latest diff”. Poll once. Expect two source entries and a pending review card for the mention. Expect no review run yet.
2. Select “Request agent review” on the ordinary comment and choose Ignore on its card. Check no run is enqueued. On the review card inspect the target PR and thread-only result destination. Confirm the outsider cannot open the thread, then approve as teammate with Execution initially disconnected. Connect Bob's Execution credential when prompted.
3. Verify a single review appears in the thread. Inspect the actor and credential label in the fixture and the task receipt. Expect Bob's Execution connection for the diff and zero external comments. Alice remains the sync owner.
4. Submit a new external request explicitly asking for a PR comment. The card must name the external destination. Approve with a read-only Execution grant and confirm no comment was published. Grant write access, submit a fresh request and approve from two eligible profiles concurrently. Confirm a single winning approver, one run and one external comment using the winner's Execution credential. Record proposed destinations, approval identities, provider counts and the final PR link.

5. In the isolated workspace, create a reviewer with the fixture's read_diff tool and instructions to ask which file to inspect before each review. Grant Alice and Bob separate Execution connections with read access. Invite both to a tracked PR thread and have Bob approve a new review for the thread only. When the reviewer asks which file, have Alice reply “Review the README.” Verify the thread attributes the answer to Alice. In the fixture ledger, verify the diff call belongs to Bob and that no PR comment was published.
6. Repeat with a new approval from Bob. While the Agent awaits the file name, disconnect Bob’s Execution connection and leave Alice connected. Answer as Alice. Verify there is no fresh diff read and that only Bob sees the pending authorization for this request. Reconnect as Bob and resume. Verify one successful diff read as Bob, the original thread destination, and Alice's original message attribution. Record the account names, thread status and provider call count.

### MCP-13 — Identify senders and expand long replies

1. In a PR tracking thread from MCP-10, add an ordinary GitHub comment from a named account, wait for a sync, and ask the Agent to list five findings on separate lines. Before sending another message, confirm the five findings are fully visible by default. Ask for a second five-line reply, then a one-line acknowledgement.
2. Open the thread in English. Check that your message shows your workspace username, the ordinary comment shows the GitHub login and source, and the PR update shows its own update label. Check that the comment body keeps the original wording and each sender row carries a timestamp. The PR update uses a compact sync row and abbreviates the commit. Open its source link and the comment’s source link to verify they point to the PR and the specific comment respectively. Request agent review on an ordinary comment, confirm both approval destinations are labeled, then use Ignore and verify no review starts.
3. Verify the long Agent response shows three rendered lines with Show more. The short acknowledgement has no disclosure. Activate Show more with the keyboard, read the last finding, and verify another reply stays collapsed.
4. Keep the long reply expanded while another message arrives. Switch to Simplified Chinese, collapse the same reply, then expand it again. Verify its content, question options and comment review actions remain accessible. Repeat at a 390px viewport. Record both locales, a collapsed and an expanded view, and the thread link.
5. In a parent thread with two delegated assignments, have one child ask a question spanning four lines. Confirm the newest question starts expanded. Collapse it and answer it in the parent card. Confirm the member name and timestamp appear with the answer.
6. Have that child return a five-line result. Confirm it opens automatically with the child Agent name, avatar and timestamp. Without touching its disclosure, have the other child return a one-line result. The earlier result should now show three lines and the new result should be fully visible. Expand and collapse the long result by keyboard, then open its child-thread link. Repeat on a phone and desktop.

7. With an existing browser profile that visited the previous UI release, reload a tracked thread containing both a PR update without an approval action and a GitHub comment. Verify the sync event, attributed comment and available review controls appear after an ordinary reload, with no error alert or cache reset.

8. Start a review while the Worker is stopped in a test workspace. Open the thread and check the queued indicator above the composer. Start the Worker, wait for a model request, and check the Agent name, three dots and advancing timer. Reload during the wait and switch languages. Verify the stage and elapsed time survive. During a tool call, check the tool label. After a question, completion or failure, verify the indicator disappears and the event history remains available. With reduced motion enabled the three dots stay still.
