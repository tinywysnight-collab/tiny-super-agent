# Manual acceptance for workspace control refinement

Use an isolated API, Worker and database as described in `README.md`. Sign in as a workspace member with at least two configured Agents, one published Skill and one task with a partially reported usage receipt. Seed one run that stays in flight long enough to observe. In each case record the view, the viewport width and a screenshot. Test at 1440, 768 and 375 CSS pixels unless a step says otherwise.

## Controlled conditions

Configure two Agents with distinct names so their derived avatars can be compared, and give one of them an active run. Publish one Skill release so the Skills view has a preview action. Create one task whose usage is only partially priced and include another task with missing cache usage and one with a known zero. Keep the interface in English for the first pass and repeat the language-sensitive steps in Simplified Chinese.

## UI-01 — One primary action per view

Spec scenarios: *A view with several actions* and *Controls have distinct visual weight*.

1. Open the Agents view. Confirm the Create agent action has a plus icon and label, and count at most one filled action.
2. Open the Skills view, the plugin admin page and the Agent editor. Record the number of filled actions on each; it must be at most one.
3. Confirm secondary actions have a quiet outline and utility actions use an icon or a compact visibly bounded control. Preview skill pairs its icon with a visible verb.
4. Hover and focus each tier. Record the hover fill, border and text colour for each and confirm they stay inside the brand palette.
5. Confirm the destructive action uses red as tint and border and is never filled.

## UI-02 — Controls share one density scale

Spec scenarios: *Controls align on one row* and *Density on a phone*.

1. On the task list, place the status filter beside a text input and a button. Measure their heights, radii and border weights; they must match.
2. Confirm their labels align on one baseline and the gap between adjacent controls is the shared token value.
3. Resize to 375 CSS pixels. Measure every interactive control's touch target; each must be at least 44 CSS pixels.
4. Confirm no two adjacent controls overlap and no control is clipped at 375 pixels.
5. Record the computed control height above 640 pixels and confirm it is 32 CSS pixels.

## UI-03 — Icons beside labels, icons alone where conventional

Spec scenario: *An icon-only control is reachable*.

1. Inspect the ordinary action buttons that keep a text label. The inline conversation actions are covered in UI-18. Confirm a 16px icon sits beside it with the shared gap.
2. Identify the icon-only controls (refresh, close, back, send, upload, external link, menu). Confirm each is a 32px square with an accessible name.
3. Tab to each icon-only control with the keyboard. Confirm the accessible name is announced and a tooltip appears on focus.
4. Hover each icon-only control with the pointer and confirm the same tooltip.
5. Confirm no action whose glyph requires interpretation was made icon-only.

## UI-04 — The select matches the workspace

Spec scenarios: *Filter a task list* and *Keyboard selection*.

1. Open the task list status filter. Confirm it uses the workspace border, radius and height and shows the workspace chevron rather than the native arrow.
2. Open the option list and confirm the platform's own list appears.
3. Reach the select with the keyboard and change its value with the arrow keys. Confirm the existing filtering runs unchanged.
4. Switch to Simplified Chinese and confirm the option labels localize while the geometry is unchanged.

## UI-05 — One Agent identity across surfaces

Spec scenarios: *The same Agent across surfaces* and *Two Agents with similar hues*.

1. Open the Agents view and record each Agent's avatar.
2. Open the `@` picker and the thread byline for the same Agent. Confirm all three show the same avatar identity and the same name.
3. Confirm the avatar uses a solid tinted tile, carries the Agent's initial and that the name is always present as text.
4. Compare two Agents whose derived hues are similar. Confirm their initials and names still distinguish them.
5. Confirm no status, role or meaning is conveyed by the avatar hue alone.

## UI-06 — The Agent picker is a keyboard-operable menu

Spec scenarios: *Choose an Agent with the keyboard* and *Dismiss without choosing*.

1. Type `@` in the composer. Confirm a labelled menu opens whose rows show an avatar, the Agent name and its model.
2. Press Down twice. Confirm the second row is visibly selected with a subtle tint and a check mark before any choice is made.
3. Press Enter. Confirm the chosen Agent is inserted and focus returns to the composer.
4. Reopen the picker and press Escape. Confirm the menu closes, no Agent is inserted and the draft is unchanged.
5. Repeat with the pointer and confirm hover and click produce the same selection state.

## UI-07 — A running run is visible everywhere

Spec scenarios: *A run is visible from the task list* and *Reduced motion*.

1. Start a run that stays in flight. Without opening the thread, view the task list and confirm the row shows the activity indicator and a localized label.
2. View the Agents list and confirm the card for the running Agent shows the same indicator and label.
3. Open the thread and confirm the run line and the composer both show the indicator.
4. Enable reduced motion in the operating system. Confirm the animation stops and the localized label still states that the run is in flight.
5. Let the run finish and confirm the indicator disappears from all four surfaces. Repeat with a run waiting for member input and one ending in failure. Confirm the question or error is visible without animated dots.

## UI-08 — Usage figures carry semantic colour

Spec scenarios: *Read the cost of a run* and *Fully reported usage*.

1. Open the usage panel for the partially priced task. Read the emphasized estimated cost and the input, output and tool counts in their labelled rows. Compare them to the original receipts.
2. Confirm the partial subtotal is visible with no partial-report text or chip. In the list, thread and per-model table, compare the em dash for unknown usage and cost with a reported zero. Repeat in Chinese.
3. Confirm the estimated cost is emphasized and visually separable from the token counts, and that numeric columns use tabular figures.
4. Open a fully priced run and confirm no warning chip is shown.
5. At phone width confirm values wrap without obscuring the amount or filter.

## UI-09 — The account menu is provider-neutral

Spec scenarios: *A workspace with no GitHub connection*, *Manage interim polling from Connections* and *The menu tiers are distinct*.

1. Sign in to a workspace with no GitHub connection configured and open the account menu. Confirm no GitHub-specific action is shown.
2. Confirm the menu contains the language selector, one generic Connections entry and sign-out, each visually distinct with compact visible control boundaries and the shared gap.
3. Confirm none of the three is a filled block, and that the Connections entry carries an icon beside its label.
4. Activate Connections and confirm it opens the connections page rather than a provider-specific dialog.
5. Configure a GitHub connection, reopen the menu and confirm the menu contents are unchanged. Follow Connections, locate the interim polling credential separately from GitHub MCP execution access, and return. Repeat in Chinese.

## UI-10 — A dialog has one primary action

Spec scenarios: *Edit a connection* and *Close with the keyboard*.

1. Open a connection dialog for an already-connected server. Confirm the header shows an icon-only close control rather than a filled block.
2. Confirm the connection state appears as a labelled chip rather than plain text.
3. Confirm the footer shows exactly one filled save action beside a danger-tinted disconnect action, with visible space between them.
4. Press Escape and confirm the dialog closes and focus returns to the control that opened it.
5. Reopen the dialog, activate the close control with the keyboard and confirm the same focus return.

## UI-11 — Contrast and touch targets

Spec scenario: *Contrast of text and controls* in **Keep the restyled interface accessible**.

1. Measure every text and control pairing introduced or changed by this refinement against its background.
2. Confirm normal text meets 4.5:1 and large text, control boundaries and focus indicators meet 3:1.
3. Confirm the icon-only controls' boundaries meet 3:1 against their surface.
4. At 375 CSS pixels, confirm every interactive control meets the 44 CSS pixel touch floor.
5. Record any pairing that fails and the measured ratio.

## UI-12 — Behaviour and language are preserved

Spec scenarios: *Switch language with a draft on the restyled page* and *Existing browser regressions* in **Preserve workspace behaviour during the restyle**.

1. Write a draft in a thread, expand a panel, then switch between English and Simplified Chinese. Confirm the thread, draft and expanded panels are preserved and labels change in place.
2. Confirm navigation links open the original destinations. Check the Conductor name, the activity label and the generic Connections entry in both languages.
3. Run the existing browser regressions for login, Router, threads, invitations, delegation, reply options and plugin administration.
4. Confirm the phone navigation and panel interactions still behave as specified.
5. Record any regression and the view it appeared in.

## UI-13 — Compare model connections

1. As an administrator, open Models with two saved connections. Set one as the workspace default in the fixture.
2. Collapse both editors. Read each connection name and model ID; identify the default using its text label. Capture the view.
3. Expand the second connection and open its optional pricing section. Verify the values still match the fixture and the existing key is never displayed in plain text.
4. Repeat at 375px and in Chinese. Verify the default label, long identifier and disclosure control remain usable with keyboard focus.

## UI-14 — Main workspace conversation uses the Conductor name

1. Sign in in English, open the existing `#router` link and send a request containing the word Router. Confirm the sidebar, breadcrumb, hero, automated byline, conversation tree and composer prompt identify the Conductor.
2. Switch to Simplified Chinese. Confirm the translated Conductor name appears in the same locations. Keep the product wordmark and the member’s task title intact.
3. Open the task, read its assignment event and use its back link. Confirm both refer to the localized Conductor and the same URL opens the main session.

## UI-15 — Commands look actionable before hover

1. Open Sign in, then Agents as a member. Record the computed background and foreground of Sign in, New task and Create agent. Each primary uses bright blue (#0473ea) and white text.
2. Open Agent details. The start command is primary. Edit is a separate button-shaped link with a pencil icon. Tab to Edit, press Enter, and confirm the original Agent editor opens. Check Save.
3. Open Connections, then Add server. Inspect Cancel before hovering: its border and fill are visible. Tab to Cancel and press Enter to close the form. Open the Conductor and inspect the Send action.
4. Repeat at 375 pixels and in Chinese. Confirm an action still has a distinct surface without relying on hover and provides at least a 44px target on the phone. Primary button text must measure at least 4.5:1 against the fill.

## UI-16 — Web addresses in displayed text open as links

1. Sign in to an isolated workspace. Submit a task containing the literal text `Docs: (https://example.com/guide).` Open its thread and find the URL in the original message.
2. Tab to the link. Confirm its destination is `https://example.com/guide`, the bracket and period remain outside it, and activation opens the intended destination in a separate tab.
3. Use a fixture assistant to return an HTTP URL in a long answer. Expand the answer. Repeat with a delegated result, synchronized PR comment and connection endpoint. Confirm the links work on the appropriate surfaces and the original text is intact.
4. Include `javascript:alert(1)` and a literal HTML tag in a fixture message. Confirm they remain plain text and no script executes. Compare the linked task title or excerpt with its older thread navigation; the task can still be opened and no hyperlinks are nested.

## UI-17 — An ordinary reload uses matching styles and modules

1. Leave an Agents tab open on the older release. The earlier document used a numbered stylesheet URL. Open Developer Tools, enable the Network log and keep browser caching enabled.
2. Load the refined release at the same workspace URL and use the browser's normal Reload action. Record the CSS and main JavaScript URLs from the new document; each has a content fingerprint that changes when the corresponding bytes change.
3. Inspect a saved Agent. The avatar has a 42px tinted tile, the link has no underline and its chevron sits on the right. Check another saved Agent and open its editor with the keyboard.
4. Without clearing cache, reload again. Confirm the cards retain their layout and the Conductor label. A cached request or an HTTP 304 for the same fingerprint is valid.

## UI-18 — Read longer replies and jump to diagnostics with text controls

1. With a workspace member account, open a task thread containing a four-line assistant reply and an earlier delegated assignment with a long result. Set the viewport to desktop width.
2. Locate Show more or Show less underneath each result. Verify it has just the localized text, with no icon, colored button surface or border. Tab to it and use Enter or Space; the message expands and collapses with its accessible state updated and the focus outline still visible.
3. At the top of the thread, tab to Execution log. Confirm it is an inline text control. Press Enter. The diagnostics disclosure opens and receives focus. Press Space to collapse the native disclosure.
4. Repeat at phone width and in Simplified Chinese. Confirm the labels localize and the reading controls remain comfortably tappable. In Agent and connection management, check Edit and Cancel still have their visible button surfaces.

## UI-19 — Recognize your messages in a shared conversation

1. Sign in as the owner, send a task and invite a second workspace member to its thread. Open the same thread in a second browser profile as that member.
2. Send a reply as the invited member and wait for an Agent reply. Compare the same messages side by side. In each window the signed-in member's messages have a pale green background (#e8f6ed), the other member's have the existing pale blue (#edf5fd), and the Agent reply has a soft gray background (#f4f5f7) with its avatar and name.
3. Open the Conductor timeline in each profile and compare the original prompt. Return to the thread, switch language, and reload. Verify both members' names and timestamps remain visible and colors still reflect the viewer.
4. Answer a delegated question as the invited member. Compare the child reply in the two parent views. Open the child thread and verify the assignment written by the parent Agent uses the Agent surface.

## UI-20 — Change the model on an existing Agent

Scenario: Save a model against the deployed Agent definition API. Use a test workspace with an Agent editor account and at least one saved model connection.
1. Open Agents, select the test Agent and choose Edit. Record the current model, tools and selected skills.
2. Choose a different model connection and save. Expect the detail page to open. Reload, reopen Edit and verify the new model is selected and the other settings are preserved.
3. Select the workspace default and save again. Reopen Edit and verify the default remains selected.
4. For compatibility coverage run `uv run pytest tests/acceptance_ui.py -k test_model_connection_editor`. This serves definitions without advanced policy fields and rejects unsupported fields on update. Record the two successful saves and selected values.
