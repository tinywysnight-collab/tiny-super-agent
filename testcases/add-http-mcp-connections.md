# Manual end-to-end cases for HTTP MCP connections

## Shared setup

Run these cases in a disposable workspace. Use the loopback fixture and credential setup in `README.md`.

1. From the repository root, follow `testcases/README.md` to initialize a disposable PostgreSQL schema inside `agentos_test`, provision `owner`, `teammate` and `outsider`, and configure a model. Set `AGENTOS_PLUGIN_ADMIN=owner` in the API environment. Give the API and both Worker terminals the same `AGENTOS_DB` PostgreSQL DSN and `AGENTOS_CREDENTIAL_KEY`.
2. Start the API with `uv run agentos serve --port 5184`. Start Worker A with `uv run agentos worker`. Keep a second terminal ready for Worker B using the same command. In the handoff case only one Worker should run at a time.
3. Start the test service with `uv run python tests/mcp_fixture.py --port 5190 --clock-file /tmp/super-agent-pr-clock`. Open its local control page at `http://127.0.0.1:5190/`. Reset the fixture before each independent case, then configure its required grants again. It supplies anonymous, bearer and OAuth MCP URLs, public client details, test consent identities, disposable token inputs and controls to expire or revoke a grant. Under **Platform → MCP Servers** (`#connections`), select **Use GitHub settings**, then replace the URL with the fixture OAuth address, set the client ID to `workspace-test` and use the API origin for the callback.
4. For an automated process handoff using a fresh disposable schema in `agentos_test`, two Worker processes and a local model, run `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python tests/acceptance_mcp_skills.py`. Its authenticated read uses the local fixture.
5. The fixture seeds PR 17, titled “Fix checkout totals”, in the fixture's private repository `demo/billing`. Identity Alice can read it. Identity Bob can connect but lacks repository access. Open separate browser profiles for `owner` (Alice), `teammate` (Bob) and `outsider`. Members manage personal bearer and OAuth credentials under **Personal → Personal Settings** (`#settings`) or from thread connection prompts. Save redacted screenshots, task links and provider call counts. Exclude credentials, callback URLs with codes, and authorization headers from evidence.

### MCP-01 — Discover a catalog while a Worker is running

**Scenarios** — Discover tools without deploying a Worker package. Discover a protected server.

1. As `owner` open **Platform → MCP Servers** (`#connections`), register the fixture's anonymous URL as “Demo Catalog” and refresh discovery. The fixture returns one tool per page.
2. Inspect the complete listing. Expect both `read_pr` and `read_diff`, including the second page. Register a second endpoint exposing `read_pr` and confirm the two server groups remain distinct.
3. Register “GitHub Demo” with the fixture's protected OAuth URL, configured client and callback. Connect as Alice for discovery and refresh. As `teammate` open **Agents** read-only before connecting a personal GitHub account and inspect the saved tool descriptions.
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

**Scenarios** — Replace the Worker during consent. Read a delegated reply in the parent thread. Inspect an authorized remote call.

1. Configure “Project Assistant” with the **Collaboration** capability group (`task` enabled for the built-in `general-purpose` helper) and the GitHub Demo `read_pr` tool. As `owner` start a thread and invite `teammate`.
2. Connect Alice as `owner` and Bob as `teammate`. As `teammate` ask “Use your built-in helper via `task` to perform a fresh read of demo/billing PR 17.” Inspect the helper's `SubAgent` span/receipt and the fixture's identity log.
3. Expect a denial for Bob in the delegated helper call and a corresponding outcome in the thread. As `owner` request the same delegated read (or consult a separate peer Agent via `@mention` / `mention_agent` in a multi-Agent thread). Expect success for Alice using the initiating member's credential without leaking Alice's token to Bob's turns. Record both delegated receipts and identity logs.

### MCP-08 — Confirm interoperability with GitHub's hosted service

**Scenarios** — Discover a protected server. Use a personal token for a private read. Return to the thread after authorization or reconnect.

1. Use a disposable private GitHub repository with an open PR. Record its URL and title. Prepare a read-only fine-grained PAT and a registered OAuth client for the deployed callback. Use a test account authorized for that repository. Keep all credentials in private inputs.
2. As administrator register the GitHub preset with the official endpoint `https://api.githubcopilot.com/mcp/` and OAuth. Connect for discovery, find the provider's actual pull-request read tool and grant it to a new Agent. As a fresh connected-workspace member with repository access, open a task, choose “Connect GitHub”, consent and ask for the current title of the test PR.
3. Compare the reply with the PR on GitHub. Inspect the receipt and verify it identifies the GitHub connection and the original task. Disconnect, register the same endpoint as a separate bearer connection and repeat the read using the PAT and an Agent bound to that server.
4. Record the two connection modes, PR URL or redacted identifier, observed title and receipt references. Report any missing client registration, repository grant or provider access as an unexecuted live step. Keep fixture outcomes separate from these live results.

### MCP-09 — Identify Channel senders, expand long replies, and inspect live run activity

> Inbound GitHub PR and Issue polling moved from personal PR Sync (`MCP-09`..`MCP-12` in the historical archive) to workspace-level **Platform → Channels** (`#channels`); see [add-github-polling-channel.md](add-github-polling-channel.md) and [sync-github-task-status.md](sync-github-task-status.md) for Channel polling and status synchronization.

1. In an inbound GitHub Channel PR thread (configured per [add-github-polling-channel.md](add-github-polling-channel.md)), add an ordinary GitHub comment from a mapped account, wait for a poll, and ask the Agent to list five findings on separate lines. Before sending another message, confirm the five findings are fully visible by default. Ask for a second five-line reply, then a one-line acknowledgement.
2. Open the thread in English. Check that your message shows your workspace username, the ordinary comment shows the GitHub login and source, and a PR state update shows its own update label with a timestamp and source link.
3. Verify the earlier long Agent response collapses to three rendered lines with **Show more**, while the short acknowledgement has no disclosure. Activate **Show more** with the keyboard, read the last finding, and verify other collapsed replies stay collapsed.
4. Keep the long reply expanded while another message arrives. Switch to Simplified Chinese, collapse the same reply, then expand it again. Verify its content and question options remain accessible. Repeat at a 390px viewport. Record both locales, a collapsed and an expanded view, and the thread link.
5. Start a task while the Worker is stopped in the test workspace. Open the thread and check the queued indicator above the composer. Start the Worker, wait for a model request, and check the Agent name, three dots and advancing timer. Reload during the wait and switch languages. Verify the stage and elapsed time survive. During a tool call, check the tool label. After a question, completion or failure, verify the indicator disappears and the event history remains available. With reduced motion enabled the three dots stay still.
