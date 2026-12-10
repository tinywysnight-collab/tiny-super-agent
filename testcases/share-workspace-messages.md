# Invitation-only sharing across accounts and windows

Follow `testcases/README.md` to provision the disposable workspace on port 5194. Use two tabs in the same owner profile (**A1**, **A2**), a separate profile for `teammate` (**B**) and a third for `outsider` (**C**). Use English to begin. In each account's **Tasks** record its initial row count and usage. Keep all four windows identifiable. An account can create its own tasks as well as accept invitations.

## SHARE-01 — Publish privately, invite a teammate and reply in three windows

1. In B try an incorrect password once. Expect sign-in to remain visible. Sign in with the provisioned teammate password. In A1 sign in as `owner`; open **Agents**, confirm **General Agent** is present and that **Create agent** opens the editor. Return to **Router** in A1, A2 and B.
2. In A1 select **General Agent** with `@` and send `Sharing check S: check the venue weather. First ask which city and wait for my answer.` Before refreshing anything, A2 must show one new task card, B none. Open S in A1 and A2. Wait for **Waiting for your reply**. Record S's URL. In B paste the URL: expect **This item could not be found.** and no task messages, member list or reply box. Return B to Router.
3. From A1 Router create a second task **P** with `Private control P: reply READY.`. Save P's URL and leave P unshared. Return A1 to S. In A2's composer type `Private unsent owner draft` and leave it there.
4. In S, A1 opens **Thread members → Invite a teammate**, enters `teammate` and clicks **Invite**. Watch B's Router without refreshing. It gains one card for S. B can enter S there and from **Tasks**. The creator's original message and the Agent's earlier question are both visible. The URL for S is identical across A1, A2 and B. P remains inaccessible by URL and absent from B's list.
5. B answers the pending question once with `Shanghai`. Wait for Worker delivery in the original thread. In all three windows compare the sequence and author names: owner assignment, Agent question, teammate's city and Agent result. There should be exactly one user message with B's city. Expand **Tool calls** and compare the accepted weather receipt and observed value. A2's unsent draft is still in the input and absent from the published timeline.
6. In A2 replace the draft with `Owner follow-up: acknowledge the result.` and send. A1 and B receive a single owner-attributed message. Refresh B, check the same order and submitter labels, then verify S still appears once in **Tasks**. A1 invites `teammate` a second time. The roster, task count and visible usage stay the same after the task settles. B can post, and the creator alone sees the invite action.

**Evidence.** Record S and P, all three S histories, the retained draft before sending, the distinct senders, receipt ID and B's list before and after invitation. For real-model acceptance record the actual model shown in **Usage by model**.

## SHARE-02 — Catch up after a disconnect; reverse the invitation and sign out

**Set up.** Keep A1 and B signed in to S from SHARE-01. Use separate profiles so only B loses its connection.

1. In B DevTools select **Network → Offline**. Confirm that B's event connection to `/api/events` has disconnected. In online A1 send `Offline delivery check: the venue is in Pudong. Reply ACK.` Wait for it to appear and for the Worker to reply in A1. B must not have received those messages while disconnected.
2. Change B back to **No throttling**. Wait for the event connection and inspect S before refreshing. Then reload B once. Compare the message order, status, authors and counts with A1. Both the owner message and the Worker result are present once. If the browser never disconnected its WebSocket, repeat using two browser profiles with independent network controls, or record reopening after closing B as a separate history-recovery check. The reconnect observation requires a confirmed disconnect.
3. B starts a private task **R**, `Reverse share: ask which language to use and wait.` Before invitation A1 cannot open R. B invites `owner` from R. A1 opens R from its own Router and answers `English`. B sees `owner` as the author of the reply. The roster still identifies `teammate` as creator.
4. In B, open a second tab in the same profile on S. Sign out in the first B tab. Try to reopen S and use the second B tab after A1 posts `After logout check`. A signed-out window must require sign-in for protected data and stop delivering new events. Opening `http://127.0.0.1:5194/api/threads/<thread-id>` in B, substituting the S identifier after `#thread/`, returns HTTP 401. A1 keeps access and can continue working. Sign B back in and reopen S to recover the latest history.

**Evidence.** Save connection close/reconnect times, counts before/after reload, R's creator and reply author, and the post-logout response status. Keep the sign-out result separate from the reconnect result.

## SHARE-03 — Reconcile visible usage and task diagnostics for each account

**Set up.** Keep A1 and B signed in, and C uninvited. Use the fixture and seeded examples in `testcases/build-agent-workspace-mvp.md`, cases MVP-04, MVP-06, MVP-07 and MVP-10. Those cases give commands to create controlled receipts, a partially reported retry and a historical task in the disposable QA database. Capture the actual thread IDs so each comparison uses the same sample.

1. As A1 run the missing-receipt/retry and historical pricing fixtures. Open each sample in **Tasks** and record its model requests, distinct receipts, reported tokens, priced receipts and estimated USD cost. For the timeout then successful retry with 11 input and 2 output tokens expect two recorded requests, one receipt and 13 known tokens, flagged partially reported. For pre-logging history expect a coverage notice. For mixed prices compare known cache discounts and standard-rate inputs with the fixture figures; unknown-rate receipts stay outside the priced subtotal.
2. Leave C's **Tasks** open. Note settled totals for A1 and B. Have A1 invite B to just the retry sample. B's totals gain only that task's contribution, A1's totals stay steady, and C receives neither a new task nor a usage increase. Refresh twice and check that the same receipts count once. Open the task in A1 and B and compare **Usage by model**. Switch B to Simplified Chinese, verify the numbers stay the same under translated labels, then switch back.
3. In A1 use MVP-06 to generate the valid two-city batch for Shanghai and New York and then the separate invalid batch. Share both threads with B. In each account open the valid thread: its one model tool-request turn produced two accepted weather calls with distinct call IDs and the answer contains both results. In the invalid thread inspect **Execution log** for each requested name, ID, known argument and the reason the batch failed before execution. There must be no successful weather receipt for that batch.
4. As A1 invite B to a historical sample from step 1. In B open it and send a follow-up, then wait for its new run to finish. Expand **Execution log**: the old and new runs have separate entries, the old run identifies evidence coverage and retains its terminal state, and a refresh preserves both. In a new tab on the same thread, **Tool calls** and **Execution log** initially follow usage and are collapsed. Use the heading log control and then a tool result entry to open its receipt. Leave it open while A1 posts another message. The open state persists and the thread heading and matching expanded **Task threads** card show the same updated status.
5. In B's DevTools Network panel clear previous entries. Visit **Router**, open a thread, then go to **Tasks**, clearing the list between views. Only **Tasks** requests workspace totals at `GET /api/usage`. Return to a long shared thread. In its composer use Shift+Enter for a new line and Enter to send it. With an input method active, confirming a candidate must leave the composed text in the field until explicitly sent. Try the send icon once as well. Check that each deliberate send appears exactly once in A1.
6. On desktop and at 390 × 844 CSS pixels, scroll the shared history and expanded diagnostics. The composer stays visible. Leave `Draft in S` unsent, click **+ New task**, type into the focused new composer, and submit a distinct request using automatic dispatch or an `@` selection. The new task opens in its own thread. Return to S and recover its draft. Confirm the new private thread is absent from the other account's Router and conversation tree.

**Evidence.** Save before/after per-account totals, the valid and invalid batch call IDs, status and log screenshots for a shared thread, the filtered Network request list and one retained private draft. Note the amount of the priced subtotal and which receipts the estimate covers.

## SHARE-04 — Verify account boundaries and upgrade an old private thread

1. In C stay signed in as the uninvited `outsider`. While A1 and B post in S, inspect C's **Router** and **Tasks**: S and P stay absent and usage stays at baseline. Opening S by its exact URL gives no thread or composer. In A1 use **Invite a teammate** with `qa-no-such-member`. Expect **No workspace member has that username.** The roster does not change.
2. For the distinct cross-workspace check, prepare a foreign account in this disposable database. In a spare terminal set the same `AGENTOS_QA_DIR` and `AGENTOS_DB` as terminal A. Run the following fixture once. It creates a non-login directory entry in another workspace so that the creator can test the invitation using a real username.

   ```sh
   uv run python - <<'PY'
   import os
   import sqlite3
   from pathlib import Path
   qa = Path(os.environ["AGENTOS_QA_DIR"]).resolve()
   db = Path(os.environ["AGENTOS_DB"]).resolve()
   assert qa.name.startswith("agentos-manual.") and db == qa / "workspace.sqlite3" and db.is_file()
   with sqlite3.connect(db) as conn:
       conn.execute("INSERT OR IGNORE INTO workspaces(id) VALUES ('qa-other')")
       conn.execute(
           "INSERT OR IGNORE INTO users(id, ws, username, password) VALUES (?, ?, ?, ?)",
           ("qa-foreign-user", "qa-other", "qa-foreign-user", "unused"),
       )
       assert conn.execute("SELECT ws FROM users WHERE username = 'qa-foreign-user'").fetchone() == ("qa-other",)
   PY
   ```

3. In the still-open owner dialog correct the username to `qa-foreign-user` and submit. Expect the same missing-workspace-member message. Inspect S's roster to confirm the foreign name was not added. As B, open S and verify the creator-only invitation action remains unavailable to the invited member.
4. To reproduce the historical migration without an old personal database, in a spare terminal run the following from the repository root. The named regression constructs the single-user layout, inserts original messages/receipts, applies the real migration, and provisions two fixture users. Open a separate QA API on free port 5195 against its migrated data.

   ```zsh
   migrated_case_dir="$(mktemp -d "${TMPDIR:-/tmp}/agentos-share-legacy.XXXXXX")"
   uv run pytest -q tests/test_shared_store.py::test_upgrade_preserves_private_history_and_submission_ids --basetemp="$migrated_case_dir/pytest"
   migrated_case_db="$(find "$migrated_case_dir/pytest" -type f -name old.db -print -quit)"
   test -f "$migrated_case_db" && AGENTOS_DB="$migrated_case_db" AGENTOS_HOST=127.0.0.1 AGENTOS_HTTPS=0 uv run agentos serve --port 5195
   ```

5. In fresh separate browser profiles sign in to `http://127.0.0.1:5195/` as fixture creator `alice` with password `pw`, and member `bob` with password `pwd`. Open `/#thread/thread` there. Alice should see the user message `original`, the Agent reply `done` and the known 6 tokens. Bob's **Tasks** starts empty and direct access fails. In Alice's member panel invite `bob`. Bob can now enter the same thread and see the original history. Stop the API on port 5195 after the check.

**Evidence.** Save the uninvited account's empty view, the failed foreign-name invitation with unchanged membership, and screenshots of the historical thread before and after the invitation. Record both the fixture outcome and the browser observations.

| Archived scenario | Case |
| --- | --- |
| Two accounts take turns posting | SHARE-01, SHARE-02 |
| Two windows for the same account | SHARE-01 |
| Restore history after a disconnect | SHARE-02 |
| Model timeout, retry and historical metering | SHARE-03 |
| Only some requests report usage after a retry in the same thread | SHARE-03 |
| Historical receipts and cache discounts | SHARE-03 |
| Look up weather for multiple cities in one message | SHARE-03 |
| Check costs from the task list | SHARE-03 |
| Task status changes while the user remains in a thread | SHARE-03 |
| Inspect a failed multi-tool request | SHARE-03 |
| Historical tasks and multiple runs | SHARE-03 |
| Task diagnostics are collapsed by default | SHARE-03 |
| Reply by keyboard in the task thread | SHARE-03 |
| Scroll the task thread and open the new-task page | SHARE-03 |
| Enter the workspace with the provisioned account | SHARE-01 |
| Invalid credentials and a signed-out session | SHARE-01, SHARE-02 |
| Provision a second independent account | SHARE-01, SHARE-02, SHARE-04 |
| Invite a colleague to an existing task | SHARE-01 |
| Private tasks and invitation permissions | SHARE-01, SHARE-04 |
