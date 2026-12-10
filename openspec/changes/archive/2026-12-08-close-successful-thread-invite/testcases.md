# Invitation dialog feedback

Use a new thread for each language pass. The two submissions in INVITE-01 belong to the same dialog. Closing it between the failed attempt and the correction would skip part of the test.

## INVITE-01 — Correct a username and continue the original thread

**Set up.** Follow `testcases/README.md` with a running QA API and Worker. Sign in as `owner` in browser A and as `teammate` in a separate profile B. Confirm B can sign in with that exact username. Use a fresh QA workspace in which `qa-no-such-member` has never been provisioned. Begin with the English interface.

1. In A, open **Router**, select **General Agent** from the `@` menu, and send `Invite check: ask me for the city and wait for my answer.` Open the task card and copy its `/#thread/…` URL. Wait for the city question. Under **Thread members** confirm `owner` is the creator and `teammate` is absent.
2. Click **Invite a teammate**. The dialog displays **Workspace username** and focuses its input. Enter `qa-no-such-member` and click the **Invite** button inside the dialog. Expect **No workspace member has that username.** The dialog stays open at the same thread URL. The entire submitted name remains in the editable field.
3. Without dismissing the dialog, select all text in that field, type `teammate`, then press Enter. Once the server confirms, the dialog closes by itself. Expect **teammate can now open and reply to this thread.** in the thread and one `teammate` entry under **Thread members**. Check that the URL still matches step 1.
4. Before navigating away, switch A's interface language to Simplified Chinese. The confirmation should now say in Chinese that `teammate` can open and reply to this thread. Click the same thread's reply field and send `Shanghai`. The answer appears once under `owner` and the original thread continues.
5. In B, open **Tasks** and enter the newly shared task. Check the URL and both earlier messages from A. Send `I can see the original conversation.` and confirm A receives a single message with B's username.
6. For the localized error path, start a fresh thread as A with Simplified Chinese selected. Repeat steps 2–3. Confirm the error explains the missing workspace username in Chinese, the input survives the error, the final confirmation includes the exact username and the dialog closes automatically. Switch the interface back to English when done.

**Evidence.** Save the thread URL, the failed dialog showing the typed name and error, the success message at the same URL with the dialog closed, and B's attributed reply. Record the English and Simplified Chinese runs separately.

| Archived scenario | Case |
| --- | --- |
| Continue the original conversation after a successful invitation | INVITE-01 |
| Correct the username after a failed invitation | INVITE-01 |
