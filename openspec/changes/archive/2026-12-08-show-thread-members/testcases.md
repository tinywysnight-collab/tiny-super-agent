# Thread creator, members and collapsible panels

Follow `testcases/README.md` to prepare a QA workspace. Open three separate browser profiles as `owner`, `teammate` and `outsider`. Use English initially. In the creator profile, set a desktop viewport wider than 850 CSS pixels. From **Router**, select **General Agent** and send `Roster M: ask me for the meeting date and wait.` Open the task, wait for the question, and copy its URL as **M**. Use this thread for both cases.

## MEMBERS-01 — Verify creator, silent members and invitation rights

1. Open M as `owner`. Find **Thread members** below the top navigation, above **Task threads** on the right. Its roster starts with one username, `owner`, labeled **Creator**. The **Invite a teammate** control has an icon before its text.
2. In the `outsider` profile paste M. Expect **This item could not be found.** Verify that the roster and message composer for M are unavailable. Leave this account uninvited until step 5.
3. In the creator's member panel click **Invite a teammate**, enter `teammate`, and click **Invite**. In the teammate profile open M from **Router**. Keep both profiles open. Before the teammate posts anything, both rosters should contain exactly `owner` and `teammate`. Only the owner has the **Creator** marker and invite control.
4. Invite `teammate` again from the owner's panel. Count both visible rosters. The member count stays at two and neither roster contains duplicate names.
5. From the owner profile invite `outsider`. Watch the already-open teammate window **without refreshing**. The roster must grow to three before the third person posts. Now revisit M in the outsider profile. It opens with the same three people and still only one creator.

**Evidence.** Capture the owner and teammate views with the same thread URL, their member counts and their different controls. Save the outsider denial before invitation and the third member appearing in the teammate window without refresh.

## MEMBERS-02 — Operate each panel on desktop and mobile

**Set up.** Use M and at least the owner and teammate from MEMBERS-01. Open new tabs for first-entry checks. Changing route or window before observing a redraw can hide a panel-state defect.

1. In a fresh owner tab open Router directly. Only **Task threads** should initially be expanded. Open M in another fresh tab. Only **Thread members** should initially be expanded there. Confirm its list is readable and **Task threads** and **Conversation tree** show only their headings.
2. In M, use Tab to focus the **Thread members** heading and press Enter to collapse it. Focus **Conversation tree** and press Space to expand it. Click **Task threads** to show filters and task cards. The roster stays collapsed, the tree links and cards are visible together. Toggle the task heading once more. Both its filters and cards disappear together while the tree remains open.
3. Keep that state in the owner tab. In the teammate profile send `Roster redraw check` to M. When it appears in the owner tab, check that the roster and task cards remain collapsed and the tree open. Switch the owner's interface to Simplified Chinese and repeat the state check. Reopen the member panel and verify it contains the current usernames.
4. To exercise a membership redraw independently, create a fresh private thread as owner. Invite `teammate`. In the teammate window open that thread, collapse its roster and expand the tree. From the owner window invite `outsider`. Without navigating or refreshing the teammate page, confirm its panel choices persist. Expanding the roster reveals the newly invited member.
5. Switch the owner back to English. In a fresh tab set the viewport to **390 × 844 CSS pixels**, then open M directly. Collapse all three panels. All three heading controls must remain visible and reachable. Use Enter or Space on each in turn to show its contents. In the browser's Accessibility pane inspect the disclosure control before and after toggling: its accessible name matches the visible heading and its expanded state changes.
6. On this narrow page open **Thread members**, confirm each username and the creator marker are readable, and use **Invite a teammate**. Press Escape to dismiss the dialog. Focus the thread composer and type `Roster draft`; confirm the draft is in M. Repeat the narrow roster view as teammate to check the creator-only control.

**Evidence.** Record the initial states by view, the three states after the message, membership and language updates, and one screenshot of all three narrow headings. Record which control had focus for the Enter and Space checks.

| Archived scenario | Case |
| --- | --- |
| View members and the creator on desktop | MEMBERS-01 |
| Update the member list after an invitation | MEMBERS-01, MEMBERS-02 |
| View members on a narrow screen | MEMBERS-02 |
| Open Router or a task thread for the first time | MEMBERS-02 |
| Toggle panels independently | MEMBERS-02 |
| Preserve panel choices when the conversation redraws | MEMBERS-02 |
