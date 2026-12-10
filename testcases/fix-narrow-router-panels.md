# Narrow Router panels

Use the English workspace from `testcases/README.md` and sign in as `owner`. From Router create six separately identifiable tasks, for example by selecting **General Agent** and sending `Panel QA 1: reply READY.` through `Panel QA 6: reply READY.` For at least one, ask the Agent to wait for a city instead. When it shows **Waiting for your reply**, keep its thread URL for the return path and filter check. In Chrome DevTools enable the device toolbar, set zoom to 100%, and enter the sizes below in CSS pixels.

## PANEL-01 — Check both ways of opening Router at both narrow widths

Run all four rows. Use a fresh tab in the signed-in profile for **each** row. Apply the viewport before navigating. Capture the initial state before touching either heading.

| Viewport | Entry | First navigation |
| --- | --- | --- |
| 390 × 844 | Direct | Open `http://127.0.0.1:5194/#router`. |
| 390 × 844 | Return from thread | Paste the waiting thread URL, confirm **Thread members** is visible, then click **Router**. |
| 850 × 844 | Direct | Open `http://127.0.0.1:5194/#router`. |
| 850 × 844 | Return from thread | Open the waiting thread first, then click **Router**. |

1. In Router find **Task threads** and **Conversation tree**. Both headings must be legible and fully visible. Initially **Task threads** shows filters and existing cards, and **Conversation tree** is collapsed. Confirm the composer is visible and focusable.
2. Tab to **Conversation tree** and press Enter. Task links appear below it. **Task threads** is still expanded with its filters and cards. Confirm the headings and composer remain accessible with both panels open.
3. Click **Task threads**. Its cards and filters disappear while the tree links remain. Click **Conversation tree** to collapse it too. Both heading controls remain visible and individually focusable.
4. Focus **Task threads** and press Space. Only the filters and task cards return. Select the waiting-status filter and locate the waiting task from setup. Select **All** to restore the other cards.
5. Type `Narrow layout draft` in the Router composer and leave it unsent. Switch to Simplified Chinese in the account language control. The same Router view, draft and panel states persist, and both headings and the filter text use the chosen language. Switch back to English. Follow the waiting task card and check the saved thread URL. Return to Router and focus each heading again.

**Evidence.** For each matrix row record the viewport, entry route, both initial states, visibility of the two headings with both panels open, keyboard actions, filter result and draft. Include a full-viewport screenshot when a heading or the composer is clipped.

## PANEL-02 — Check child-thread defaults, redraw and the desktop boundary

1. As owner, open the waiting thread in a fresh **390 × 844** tab. Before toggling anything, verify **Thread members** alone is expanded. Collapse it. All three headings, including **Task threads** and **Conversation tree**, remain available. Open just the tree with the keyboard. Inspect its links and verify the other two panels remain collapsed.
2. In a second owner tab open the same thread and reply `Shanghai`. Keep the first tab in place until the new message arrives. Its tree remains expanded, and the other panels stay collapsed. Change its language and check the same choices again. Reopening **Thread members** shows the current roster.
3. In a fresh tab set the viewport to **851 × 844**. Open Router directly, expand its tree and collapse its task list. The controls remain in the desktop sidebar and each still acts independently. Open the saved thread and confirm its own members, task and tree headings are available.

**Evidence.** Record the narrow thread's three initial states, their states after the remote message and language switch, and one desktop screenshot at 851 CSS pixels. The matching four automated Router entry combinations are in `tests/acceptance_ui.py` under `test_narrow_router_panels`.

| Archived scenario | Case |
| --- | --- |
| Open Router or a task thread for the first time | PANEL-01, PANEL-02 |
| Toggle panels independently | PANEL-01, PANEL-02 |
| Preserve panel choices when the conversation redraws | PANEL-01, PANEL-02 |
| Open Router panels on a narrow screen | PANEL-01 |
