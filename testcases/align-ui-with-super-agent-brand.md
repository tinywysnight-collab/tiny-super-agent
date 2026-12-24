# Workspace branding acceptance

Use an isolated database and an owner account with plugin administrator access. Follow the setup in `testcases/README.md` and set `AGENTOS_PLUGIN_ADMIN=owner` in the QA API environment before starting it. For a waiting thread, use the controlled provider described there: ask the General Agent to propose two choices, respond in the fixture with `calls [{"name":"ask_user","args":{"text":"Which format?","options":["CSV","JSON"]}}]`, and leave the question open. Keep its URL. Record viewport, locale, screenshot, actual result and pass/fail for each case.

## BR-01 — Original product identity and pre-login access

1. In a private window open login. Look for the blue two-eyed conversation symbol with its green spark and the readable Super Agent name. Check the favicon and tab title. Switch to Simplified Chinese and repeat.
2. Open `/assets/images/super-agent.svg` before login and compare it to the source file. Expect HTTP 404 for /assets/images/missing.svg and HTTP 401 for `/api/me`. With images blocked, confirm the visible product name and complete sign-in.
3. Open Router and inspect the accessible name. The adjacent image is decorative and the text reads Super Agent once. Re-enable images and verify the mark on each page in BR-02.
4. Build with `uv build`, inspect the wheel and source archive and check that the only product logo is `super-agent.svg`. Record the local SHA-256 and confirm that the packaged SVG matches.

## BR-02 — Visual review, typography and same-origin assets

1. Enable Network recording with cache disabled and preserve log. Use 1440 × 900. Start on login, then sign in as the owner. Visit Router, Tasks, the waiting thread, Agents, the General Agent editor and Tool plugins. The logo and product name should be visible in every view. Check computed body font and the origin of every stylesheet, image and font request.
2. Repeat at 390 × 900, and repeat both viewport runs in Simplified Chinese. On login, Router and the thread, check that the page fits horizontally, branding stays above the input and panel headings, and the reply box is usable.
3. Capture each view, using locale, width and view in its filename. To reproduce the 28 images in isolated test sessions run `AGENTOS_BRAND_SCREENSHOTS=/tmp/agentos-brand-shots uv run pytest -q tests/acceptance_ui.py -k brand_views`. Expect seven distinct screenshots per locale and viewport.
4. Use the palette and type scale in `openspec/specs/workspace-branding/spec.md` as the reference. Inspect the computed heading and body font families and check the sizes at each viewport. Expect a light login surface with a blue-green accent and green sign-in button, blue send and link actions, a pale green-to-blue Router header and dark green text for selected navigation and completed tasks. Compare the seven views with the documented product colour roles and record any deviations.
5. Open the current login, Router and thread captures from step 3 in both languages at both widths. Verify readable product and control labels, a fully visible sign-in form, and a composer that fits the conversation without overlapping the navigation. Run the complete Chrome regression suite with `uv run pytest -q tests/acceptance_ui.py`. Record the twelve screenshot filenames and the test result for task 1.1.

## BR-03 — Keyboard focus, contrast and status labels

1. With a keyboard, Tab through username, password, sign-in and language. Submit an incorrect password once to expose the notice. Inspect text, notice, input boundary and focus colours against their actual backgrounds.
2. Sign in. Tab through Router navigation, a task card, the composer and panel summaries. Open the waiting thread, Tab to its suggested answers, reply box, member summary and invitation button. Open the dialog with Enter and Tab between its controls. Look for a visible outline at each stop. Close with Escape.
3. Measure normal text, muted text, links, primary and secondary actions, input text, errors and status labels at 4.5:1 or higher. Check large text, input boundaries and the focus ring at 3:1 or higher. Record selector and measured ratio for any failure.
4. Run `uv run pytest -q tests/acceptance_ui.py -k 'brand_status_labels or brand_contrast_and_keyboard'`. The fixture creates examples of queued, running, waiting, awaiting children, completed and failed tasks. Check the localized words independently on Router cards, task-list rows and thread headers in both locales. State must be distinguishable with colour disabled.

## BR-04 — Preserve the current conversation

1. Open the waiting thread. Expand Tool calls and type `Keep my draft` without sending. Record its URL and which panels are open.
2. Open the account menu and switch languages. Confirm the same URL, expanded Tool calls panel, unsent text and logo. Switch back, select a suggested answer and confirm the task continues in the same conversation.
3. Run `uv run pytest -q tests/acceptance_ui.py` from the repository root to exercise existing Router, thread, mobile, invite, plugin-admin and delegation workflows. Record the result alongside the brand-specific checks.

## BR-05 — Choose a wheel by dropping or browsing

1. Sign in as the plugin administrator in an isolated QA workspace and open Tool plugins. Expect a drop target and a disabled Upload wheel button. Tab to the target, press Enter to open the file picker and choose a wheel. Its filename should replace the prompt.
2. Drop two files together or choose a text file. Expect a local error requesting one .whl file, a disabled submit button and no new release.
3. Drag a single example wheel over the target. Expect visible highlighting. Drop it, record the filename and switch the interface language. Confirm the same selected filename and translated controls. No upload request or release should exist yet.
4. Click Upload wheel once. Confirm one POST with the selected filename, a new release on success, and a cleared selector. Use the Network panel to record the filename and HTTP response. Continue monitoring Worker installation in the existing release list.

## BR-06 — Navigate and inspect threads on a phone

1. As the owner, open a populated Router at 390 × 844 in English. Confirm the logo, Menu and Task threads controls fit in one row. The feed and composer should be visible with navigation, thread cards in the inspector and the conversation tree hidden.
2. Type `Phone draft` without sending. Tap Task threads. Check the filters and an existing card. Expand Conversation tree, collapse the index, then close and reopen Task threads. Check the tree is still expanded and the composer remains within the viewport.
3. Press Escape to close the panel. Activate Menu using the keyboard. Check New task, navigation, recent conversations and account controls. Press Escape and confirm focus returns to Menu and the draft is intact.
4. Open Menu, switch the account language to Simplified Chinese and check the translated header controls. Open a recent thread. Expect a closed menu and closed task panel. Tap the translated Task threads control and verify the owner is identified in the members list.
5. Resize to 850 pixels and reopen Router. Confirm the filters and both panel headings are visible immediately. Record the viewport, locale and screenshots of the phone with panels closed and open.

## BR-07 — Reply with the input focused

1. As a thread participant, open a waiting thread at 390 × 844 and focus the reply box. Type `Kuala Lumpur`, then use Shift+Enter and type a second line. The draft should stay in the box.
2. Inspect the lower edge of the focus outline. There should be visible space between the outline and the entire Send button, with both inside the viewport.
3. Activate Send. Confirm the multiline message appears once in the same thread. Repeat with a second waiting thread at a desktop width of 1280 pixels. Capture a focused screenshot at each width.

## BR-08 — Reach a conversation from the tree beside a long task list

1. As the owner of an isolated workspace, submit at least twelve distinct Router tasks, such as `Review the README for meeting 1` through `Review the README for meeting 12`. Return to Router and set the viewport to 375 × 667.
2. Tap Task threads in the top bar. Leave the task index expanded and tap Conversation tree. Without scrolling, verify the first linked conversation is fully readable. Confirm that the task index is still open and the composer remains on screen.
3. Scroll inside the tree to the last conversation. Its link and the tree heading should be visible. Tap the link and verify the URL and conversation title match the selected thread.
4. In that thread, open the top-bar Task threads control, leave Members expanded, and expand the task index followed by the tree. Repeat the first-link and last-link checks. Repeat on Router at 850 × 844 using the already visible panels. Record viewport, selected thread and the expanded panel screenshot.

## BR-09 — Scroll task cards under the task heading

1. Sign in to an isolated workspace containing at least four Router tasks. Set the viewport to 400 × 800 and open Task threads from the top bar.
2. Scroll inside the task index until a task card reaches the heading. Confirm its background and text disappear beneath the heading. The heading label, count and chevron should remain readable.
3. Tap the heading where the card passed. Confirm the index collapses and the Router stays open. Reopen the index, expand Conversation tree and repeat the scroll and tap. Record a screenshot of the heading while scrolled and the URL after tapping.

## BR-10 — Identify an empty task index or an empty filter

1. Sign in to a fresh workspace. Open Router at 390 × 844 and tap Task threads. Verify that a bordered panel below the filters shows a small decorative inbox icon and a short message explaining there are no tasks.
2. Submit one task and leave it queued in the isolated workspace. Open the index and select Waiting for your reply. Verify the message refers to tasks waiting for a reply and that the task count in the heading is still one.
3. Select Completed. Verify that the message now refers to completed tasks. Select All and confirm the card for the submitted task replaces the empty state.
4. Switch the interface language to Simplified Chinese and repeat the filter checks on desktop. Record a screenshot and the text shown for each empty filter.

## BR-11 — Choose an Agent from Router using the keyboard

1. In the isolated workspace, create three Agents named Travel One, Travel Two and Travel Three. Open Router and type `Ask @Travel`. Verify the menu shows the three matching Agents.
2. Press Down twice and then Up. Verify the first, second, then first option receives visible focus. Press Escape. Check the popup closes, the composer regains focus and the text is unchanged.
3. Delete and retype the last letter to reopen the menu. Press Up from the composer to focus the last candidate, then Down to wrap to the first. Press Enter. Check that the mention is inserted into the draft and no new task appears.
4. Type `about Shanghai` and press Enter again. Confirm a single new task appears, bound to the selected Agent. Record the composer text before dispatch and the Agent shown on the resulting task.

## BR-12 — Follow publication and last activity on the timeline

1. Sign in as the owner in two windows. Submit a task titled `First task`, let it finish, and then submit `Second task`. Let the second task finish before proceeding. In the first window, record the first card's publication time (hover for the full local timestamp). Find the same publication time in Tasks.
2. Open Router's Conversation tree; on a phone, first open Task threads in the top bar. Expect Second task above First task. Note both activity times. Open First task in the second window and send a follow-up after the clock advances by at least one minute.
3. Watch the first window. First task should move to the top with the newer activity time, while its publication time and original position in the Router feed remain unchanged. Opening the thread without sending anything should leave its activity time unchanged.
4. Refresh, reopen the tree and follow its first link. Verify the same thread and follow-up. Repeat the visual check in Simplified Chinese and at phone width. Record the two timestamps, tree order and thread URL.

## BR-13 — Read the time on each message

1. In a fresh QA workspace, request weather without specifying a city. Observe the publication and assignment times in Router. Open the thread and record the times next to the user's request and the Agent's question.
2. Wait until the next minute, reply with Shanghai and let the Agent finish. Check all four messages show a local time. Hover to see the full local date and time. Refresh and switch languages. Each message must still represent the same instant.
3. Repeat with a multi-Agent `@mention` consultation or a `task` subagent run; inspect the resulting messages and trace timestamps shown in the thread. Record the thread URLs and screenshots.
4. From the repository root run `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run pytest -q tests/test_shared_store.py` to exercise historical message timestamp preservation in a disposable schema. Verify surviving history retains its message order and labels estimated run times or the task publication time when an original send timestamp is unavailable.

## BR-14 — Identify a mention candidate by its initial and name

1. As `owner` (administrator), configure a Travel Agent with the **Web** and **Files read** capability groups enabled, and another Agent with a Chinese display name. Open Router at 390 pixels wide and type an at-sign.
2. Check that each row shows the first letter or Chinese character in an avatar before the Agent name. Verify that neither tool labels nor tool counts appear. Try a long name and check the menu stays within the viewport.
3. Use the arrow keys and Enter to choose an Agent. Confirm its full name is inserted and the draft stays editable. Repeat by clicking the Chinese-named Agent. Record the selected names and the phone screenshot.
