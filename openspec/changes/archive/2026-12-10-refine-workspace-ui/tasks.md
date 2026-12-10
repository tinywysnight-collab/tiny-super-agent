# Tasks

Use the [manual casebook](testcases.md) for acceptance. The brand blue stays the primary action colour; this change redesigns the control geometry, hierarchy and identity, not the palette.

## 1. Control foundation

- [x] 1.1 Add the shared control density tokens and the three button tiers (filled primary, tinted outline secondary, visibly bounded compact utility, danger as tint). Remove the per-view button overrides so every control inherits the scale. Exercise UI-01, UI-02 and UI-15.
- [x] 1.2 Put a 16px icon beside every text action and convert conventional actions to icon-only 32px controls with an accessible name and tooltip. Exercise UI-03.

## 2. Selection and identity

- [x] 2.1 Style `select` with the workspace border, radius, height and chevron while keeping the native element. Exercise UI-04.
- [x] 2.2 Derive a deterministic solid tinted initial avatar per Agent and reuse it on the Agent card, the picker and the message byline, always with the name as text. Exercise UI-05.
- [x] 2.3 Rebuild the `@` Agent picker as a labelled menu with avatar, name and model per row, a visible selected row and Up/Down/Enter/Escape handling. Exercise UI-06.

## 3. Account menu and dialogs

- [x] 3.1 Remove the provider-bound sync action from the account menu and replace it with one generic Connections entry; give the language selector, Connections and sign-out distinct tiers and the shared gap. Keep interim polling settings separate from GitHub MCP access in Connections. Exercise UI-09.
- [x] 3.2 Restyle dialogs: icon-only close in the header, state as a labelled chip, one filled primary in the footer and a danger-tinted destructive alternative separated by the shared gap. Exercise UI-10.

## 4. Activity and usage

- [x] 4.1 Show the animated activity indicator with a localized label on the thread run line, the task row, the Agent card and the composer, and stop the animation under reduced motion while keeping the label. Exercise UI-07.
- [x] 4.2 Give the usage figures a clear hierarchy, tabular numerals, known amounts and an em dash for missing values, arranging metrics as a labelled ledger with estimated cost emphasized. Exercise UI-08.

- [x] 4.3 Group connection names and model identifiers in compact summaries; mark the workspace default and preserve the expandable editor. Exercise UI-13.

- [x] 4.4 Localize the coordinator display name as Conductor across navigation, the main session and execution labels. Exercise UI-14.

## 5. Verify

- [x] 5.1 Measure contrast for every text and control pairing and confirm the 44px touch floor at 375 CSS pixels. Exercise UI-11.
- [x] 5.2 Confirm language switching preserves the thread, draft and panel state, and that the existing browser regressions still pass. Exercise UI-12.
- [x] 5.3 Run the project checks, replay UI-01 through UI-18 and record the observed results and any external blockers before publishing the casebook.

- [x] 5.4 Refresh public asset URLs when their bytes change so an ordinary reload picks up the matching stylesheet and modules. Exercise UI-17.

- [x] 5.5 Render HTTP and HTTPS addresses safely in displayed conversation text and connection endpoints. Exercise UI-16.

- [x] 5.6 Restore the text-only conversation disclosures and Execution log shortcut in threads and delegated cards. Exercise UI-18.

- [x] 5.7 Distinguish personal, teammate and Agent messages for each signed-in viewer. Exercise UI-19.

- [x] 5.8 Save a model change against the existing Agent definition API and reopen the saved selection. Exercise UI-20.
