# Workspace branding

## Purpose

Define the independent Super Agent identity, its accessible blue-green workspace and its locally served artwork.

## Visual reference

The workspace SHALL use these colours for the indicated roles in both locales.

| Role | Colour |
| --- | --- |
| Primary actions and send button / links and strong blue | `#0473EA` / `#0053B2` |
| Sign-in / new task | `#238500` / `#008738` |
| Selected navigation and success text / background | `#1B6600` / `#D6FFC7` |
| Primary, secondary and faint text | `#212121`, `#595959`, `#6D6D6D` |
| Canvas / cards and text on filled actions / alternate surface | `#F6F6F6` / `#FFFFFF` / `#EDF5FD` |
| Dividers / input borders / keyboard focus | `#DCE2E9` / `#757575` / `#3860BE` |
| Warning text and background | `#595959` on `#FFFFA9` |
| Error text and background | `#AD0000` on `#FFF2F2` |
| Information text and background | `#020B43` on `#EDF5FD` |

The login card SHALL use a 7px top stripe with a 119.35-degree linear gradient from blue (`#0080DB` at 45.11%) to green (`#00A647` at 91.08%). The Router header SHALL use a pale green-to-blue radial gradient (`#D6FFC7` to `#C8E2FF`) with an 8px dotted grid (`#81B9F45C`). The product mark uses `#0473EA` and `#0053B2` for the visor, white eyes and a `#00A647` spark.

Body text and headings SHALL use the locally available system stack in order: `-apple-system`, `BlinkMacSystemFont`, `Segoe UI`, `Roboto`, `Helvetica Neue`, `Arial`, `sans-serif`. The root size is 16px with a 1.5 line height. Level-one headings use a 1.15 line height and −0.04em letter spacing. The following sizes are in CSS pixels unless a responsive expression is shown.

| Element | Above 640px | At or below 640px |
| --- | --- | --- |
| Login heading | `clamp(26px, 4vw, 40px)` | Same |
| Signed-in workspace body | 16 | 14 |
| Workspace page heading | 32 | 21 |
| Conversation header title / subtitle | 28 / 14 | 18 / 12 |
| Section heading / Router welcome heading | 18 / 23 | 18 / 18 |
| Navigation wordmark / image height | 22 / 34 | 16 / 24 |
| Navigation links / top-bar menu control | 14 / hidden | 14 / 13 |
| Message timestamps / conversation tree timestamps | 12 / 11 | 12 / 11 |
| Metrics | `clamp(16px, 2vw, 28px)` | Same |

Phone text inputs, selects and textareas in the signed-in frame SHALL use 16px type.

## Requirements

### Requirement: Show the original Super Agent mark

The workspace SHALL use its original blue-and-green Super Agent symbol on login, in signed-in navigation and as the favicon. The visible product name and document title SHALL be "Super Agent" in both locales. Public source assets, review screenshots and release packages SHALL use the same Super Agent artwork.

#### Scenario: Product identity before and after login

- **WHEN** the user opens login or any signed-in workspace view in either locale
- **THEN** the local product mark appears beside readable product text and the browser tab uses the same name and symbol
- **AND** screen readers can read the product name once

#### Scenario: Narrow or image-blocked view

- **WHEN** the user opens login, Router or a thread on a narrow screen or with the mark blocked
- **THEN** the product name remains readable and the form, composer and panels remain usable

### Requirement: Serve brand assets from the workspace itself

The workspace SHALL serve the logo, any brand typeface and all stylesheets from its own origin. Loading any workspace page, including the login page before sign-in, SHALL NOT request brand assets, fonts or styles from another host.

#### Scenario: No third-party requests for branding

- **WHEN** a user loads the login page and then the Router, task list, a thread and the Agent editor
- **THEN** every request for images, fonts and stylesheets goes to the workspace's own origin

#### Scenario: Logo available before sign-in

- **WHEN** a visitor without a session opens the login page
- **THEN** the logo loads without a login, while workspace data and APIs remain protected as before

### Requirement: Apply the selected workspace palette and typography consistently

All workspace views SHALL use the colour roles, gradients, local system font stack and responsive type sizes in the workspace visual reference. Interactive controls SHALL additionally use the control roles specified below, with distinct primary, secondary and utility treatments.

#### Scenario: Consistent styling across views

- **WHEN** a reviewer compares the login page, Router, task list, thread view, Agent list, Agent editor and plugin admin page against the selected workspace values
- **THEN** each view uses the specified colour roles, system font stack and type sizes for that viewport
- **AND** the pilot uses bright blue for sign-in, new tasks, send and primary actions, green for selected navigation and success, and blue-green accents on the login card and Router header

#### Scenario: Preserve the workspace background

- **WHEN** a user opens login, Router or a task after the refinement
- **THEN** the existing canvas and blue-green background treatments remain in place

#### Scenario: Typeface unavailable

- **WHEN** the first font in the system stack is unavailable
- **THEN** pages render in a system sans-serif font with the same layout, and no text is hidden or clipped

#### Scenario: Controls have distinct visual weight

- **WHEN** a view shows a primary action beside secondary and tertiary actions
- **THEN** the primary uses bright blue, secondary actions use a tinted outline, and utility actions use a compact visible button surface

### Requirement: Keep the restyled interface accessible

Text and interactive controls SHALL meet WCAG 2.1 level AA contrast: at least 4.5:1 for normal text and 3:1 for large text, control boundaries and focus indicators. Task and run status SHALL be shown with a text label, not by colour alone.

#### Scenario: Contrast of text and controls

- **WHEN** the main text, secondary text, links, buttons, inputs, status labels and error messages are measured against their backgrounds
- **THEN** each pair meets the WCAG 2.1 AA ratio for its size and role

#### Scenario: Status without relying on colour

- **WHEN** a task is queued, running, waiting, awaiting children, completed or failed
- **THEN** its card, table row and thread header show a localized text label for that status in addition to any brand colour

### Requirement: Show visible keyboard focus

Every interactive control in the workspace SHALL show a clearly visible focus indicator when reached with the keyboard, using a workspace colour that meets the contrast requirement.

#### Scenario: Navigate with the keyboard

- **WHEN** a user tabs through the login form, navigation, task cards, panel headings, the reply box, question options and dialog buttons
- **THEN** each control shows a visible focus indicator, and the focus order is unchanged from before the restyle

### Requirement: Preserve workspace behaviour during the restyle

Applying the brand SHALL NOT change the workspace's navigation structure, wording, language switching, panel state within the current view or the preservation of the current thread and unsent drafts.

#### Scenario: Switch language with a draft on the restyled page

- **WHEN** a user writes a draft in a thread on the restyled page and switches between English and Simplified Chinese
- **THEN** labels change language in place, the logo and product name stay in place, and the thread, draft and expanded panels are preserved

#### Scenario: Existing browser regressions

- **WHEN** the existing browser regressions for login, Router, threads, invitations, delegation, reply options and plugin administration run against the restyled workspace
- **THEN** they pass with the phone navigation and panel interactions specified below

### Requirement: Select wheel packages by drag and drop

The plugin administrator SHALL be able to select a single Python wheel using a drop area or a keyboard-accessible file picker and submit it using the existing upload action.

#### Scenario: Select and upload a wheel

- **WHEN** the administrator drops a wheel on the target or uses the picker
- **THEN** its filename is visible before upload and remains selected when switching languages
- **AND** clicking Upload sends the selected file once and clears the selection after success

#### Scenario: Unsupported selection

- **WHEN** a drop contains multiple files or the selected file does not have the wheel extension
- **THEN** a localized message asks for one wheel and the upload action is disabled until a valid file is selected

### Requirement: Compact phone navigation

At widths of 640 CSS pixels or less, the signed-in workspace SHALL present compact typography and a single top bar with a localized hamburger menu and the product identity. Router and task threads SHALL also provide a Task threads button. Both disclosures SHALL start closed on entry to a new view.

#### Scenario: Navigate without losing the draft

- **WHEN** a phone user opens and dismisses the menu or conversation panels
- **THEN** the user can reach existing navigation, recent conversations and account controls through Menu, operate one disclosure at a time, and return to the same draft
- **AND** Escape dismisses the open disclosure and returns focus to its button

### Requirement: Keep the thread reply controls separated

The thread composer SHALL give the reply field and its send toolbar separate rows with visible space between the focused field outline and the send button.

#### Scenario: Compose a multiline reply

- **WHEN** a user focuses the thread reply field and types multiple lines on a phone or desktop
- **THEN** the focus indicator and the visible send button remain separated, and activating Send posts the reply to the same thread

### Requirement: Use a three-tier control hierarchy

Each view SHALL have at most one bright blue (#0473ea) primary command. Secondary, utility and action links SHALL have visible surfaces at rest. Labelled buttons SHALL include a 16px icon. Icon-only controls SHALL have accessible names. Conversation disclosures and the inline Execution log shortcut SHALL use text alone.

#### Scenario: A view with several actions

- **WHEN** a page offers create, refresh, preview and delete
- **THEN** one uses the saturated primary fill, the others use clearly bounded outline or tinted controls, and each shows an icon with its label or an accessible name when icon-only

#### Scenario: Recognize Edit and Cancel as commands

- **WHEN** a member opens Agent details or the MCP registration form
- **THEN** Edit and Cancel each have a visible button shape before hover or keyboard focus, keyboard activation works, and the Edit link retains its destination

#### Scenario: Read the full reply and inspect its execution log

- **WHEN** a user views a long reply in a thread or delegated card
- **THEN** Show more and Show less look like plain text without an icon, fill or border. They keep keyboard focus and their accessible expanded state.
- **AND** the inline Execution log shortcut uses text alone, opens the existing diagnostics panel and moves keyboard focus to its disclosure. Other action buttons retain their visible surfaces.

#### Scenario: An icon-only control is reachable

- **WHEN** a keyboard or screen-reader user reaches an icon-only control
- **THEN** its accessible name is announced and a tooltip describes the action on hover and focus

### Requirement: Size controls from one density scale

Buttons, inputs, selects and menu rows SHALL take their height, radius, padding and gap from shared control tokens rather than per-view rules. At widths of 640 CSS pixels or less every interactive control SHALL keep a minimum touch target of 44 CSS pixels.

#### Scenario: Controls align on one row

- **WHEN** a button, a select and a text input sit on the same row
- **THEN** they share the same height, radius and border weight, and their labels align on one baseline

#### Scenario: Density on a phone

- **WHEN** the workspace is viewed at 375 CSS pixels wide
- **THEN** every interactive control measures at least 44 CSS pixels in its touch target and no two adjacent controls overlap

### Requirement: Style selection controls to match the workspace

A `select` SHALL use the workspace border, radius and height and SHALL replace the native arrow with the workspace chevron. The native element SHALL remain, so keyboard behaviour, form submission and localization are unchanged.

#### Scenario: Filter a task list

- **WHEN** a user opens the status filter beside the task table
- **THEN** the control matches the neighbouring input geometry, shows the workspace chevron, and opens the platform's own option list

#### Scenario: Keyboard selection

- **WHEN** a user reaches the select with the keyboard and changes its value with the arrow keys
- **THEN** the value changes and the existing filtering behaviour runs unchanged

### Requirement: Identify Agents with a deterministic avatar

Each Agent SHALL have an avatar derived from its identity, shown on the Agent card, in the Agent picker and in the message byline. The avatar SHALL carry the Agent's initial and SHALL always be accompanied by the Agent's name as text. The card SHALL group a solid tinted initial tile with name, version and model, and separate live activity from identity.

#### Scenario: The same Agent across surfaces

- **WHEN** a user sees an Agent on its card, in the picker and in a thread byline
- **THEN** all three show the same avatar identity and the same name

#### Scenario: Two Agents with similar hues

- **WHEN** two Agents derive similar avatar hues
- **THEN** their initials and names still distinguish them, and no information is conveyed by hue alone

### Requirement: Present the Agent picker as a labelled menu

The `@` Agent picker SHALL present a labelled menu whose rows show an avatar, the Agent name and its model. The active row SHALL have a visible check and subtle tint. Up, Down, Enter and Escape SHALL operate the menu, and focus SHALL return to the composer on dismissal.

#### Scenario: Choose an Agent with the keyboard

- **WHEN** a user types `@`, presses Down twice and presses Enter
- **THEN** the second row is visibly selected before Enter, the chosen Agent is inserted, and focus returns to the composer

#### Scenario: Dismiss without choosing

- **WHEN** a user presses Escape with the picker open
- **THEN** the menu closes, no Agent is inserted, and the draft is unchanged

### Requirement: Show live activity wherever a run is in flight

While a run is in flight, the thread run line, the task row, the Agent card and the composer SHALL show an animated activity indicator with a localized text label. When reduced motion is requested the animation SHALL stop and the label SHALL remain.

#### Scenario: A run is visible from the task list

- **WHEN** a run is in flight and the user views the task list or the Agent list
- **THEN** the corresponding row and card show the activity indicator and a localized label without opening the thread

#### Scenario: The run leaves its active state

- **WHEN** the run finishes, fails or waits for member input
- **THEN** the live dots stop on the conversation, composer, Agent card and task row, and the appropriate outcome or question is visible

#### Scenario: Reduced motion

- **WHEN** the user requests reduced motion
- **THEN** the indicator stops animating and the localized label still states that the run is in flight

### Requirement: Keep the account menu provider-neutral

The account menu SHALL NOT contain an action bound to one provider. Personal preferences and personal credential management SHALL be reached through a generic Personal Settings entry (`#settings`) alongside the language selector and sign-out action, presented as distinct tiers with the shared control gap.

#### Scenario: A workspace with no GitHub connection

- **WHEN** a user opens the account menu in a workspace that has no GitHub connection configured
- **THEN** no GitHub-specific action is shown, and activating Personal Settings opens `#settings`

#### Scenario: Manage interim polling from Connections

- **WHEN** a member opens Personal Settings (`#settings`) and Platform Channels (`#channels`)
- **THEN** personal-level MCP execution connections (`bearer` and `oauth`) are managed in Personal Settings without retired personal GitHub Sync controls, while repository event polling is managed separately under Platform Channels
- **AND** the account menu remains provider-neutral

#### Scenario: The menu tiers are distinct

- **WHEN** a user opens the account menu
- **THEN** the language selector, Personal Settings, and sign-out are visually distinct, separated by the shared gap, and each action has a visible control boundary

### Requirement: Present a dialog with one primary action

A dialog SHALL use an icon-only close control in its header, show its connection or run state as a labelled chip, and place at most one filled primary action in its footer. A destructive alternative SHALL use the danger tint tier and SHALL be separated from the primary by the shared control gap.

#### Scenario: Edit a connection

- **WHEN** a user opens a connection dialog that is already connected
- **THEN** the header shows an icon-only close control, the state appears as a chip, and the footer shows one filled save action beside a danger-tinted disconnect action with visible space between them

#### Scenario: Close with the keyboard

- **WHEN** a user presses Escape or activates the close control
- **THEN** the dialog closes and focus returns to the control that opened it

### Requirement: Give usage figures semantic colour

The usage panel SHALL emphasize estimated cost, align the other labelled measures in rows and show the available portion of a figure directly without a partial-report label or chip. The panel SHALL retain the available counts and cost precision. Numeric columns SHALL use tabular figures.

#### Scenario: Read the cost of a run

- **WHEN** a user opens the usage panel for a task with cached and fresh input
- **THEN** the token counts and the estimated cost are distinguishable by tone, each figure has an explicit label, and unknown amounts are represented by an em dash while a reported zero is presented as zero

#### Scenario: Fully reported usage

- **WHEN** every receipt for a run is priced
- **THEN** no warning chip is shown and the figures are presented as complete

### Requirement: Make model connections scannable

The Models page SHALL group the connection name and model identifier, show the workspace default with a labelled accent and disclose the existing settings on demand. The label SHALL remain readable independently of colour.

#### Scenario: Compare configured connections

- **WHEN** an administrator views two model connections, one of them the workspace default
- **THEN** both identifiers and the labelled default are visible with the settings collapsed
- **AND** expanding a connection exposes the existing editable fields and optional pricing while a stored key remains masked

### Requirement: Name the main workspace conversation Conductor

The workspace SHALL use Conductor as the English coordinator name and the localized coordinator name in Simplified Chinese across navigation, conversation UI and assignment event labels. The product name, user content, internal routing identifiers and existing deep links SHALL retain their meaning.

#### Scenario: Open an existing main conversation bookmark

- **WHEN** a user opens the existing router hash and switches between English and Simplified Chinese
- **THEN** the heading, navigation, automated author, return link and tree root identify the localized Conductor, and the user's text remains intact

### Requirement: Keep the workspace document and its assets compatible
A normal browser reload on an existing deployment SHALL load the styles and modules for the same release. Each referenced stylesheet or module whose content changes SHALL have a fresh URL.

#### Scenario: Reload after a workspace control update

- **GIVEN** a browser that has cached the previous stylesheet and scripts
- **WHEN** the member normally reloads the Agents view after the control update
- **THEN** the correct stylesheet and modules apply together, showing tinted initial avatars and aligned actions without manual cache clearing

### Requirement: Distinguish conversation authors for the current viewer

The workspace SHALL display the current viewer's own messages in pale green, other members' messages in pale blue, and Agent messages on soft gray (#f4f5f7) with an Agent identity. Visible names and timestamps SHALL accompany these cues.

#### Scenario: Two invited members read the same thread

- **WHEN** two signed-in members read their shared conversation
- **THEN** each sees their own messages in green and their teammate's in blue, including the Conductor prompt and accepted replies in delegated task cards
- **AND** a parent Agent's assignment retains its Agent appearance in the child thread.

### Requirement: Save Agent model selections across editor revisions

The Agent editor SHALL submit only supported definition fields when an administrator changes the model.

#### Scenario: Save a model against the deployed Agent definition API

- **WHEN** an administrator switches an existing Agent to another model connection or restores the workspace default while the API exposes the supported Agent definition fields
- **THEN** saving succeeds, reopening the editor shows the selected model, and unrelated settings are preserved.

### Requirement: Group sidebar navigation into Workspace, Platform, and Personal sections

The signed-in sidebar SHALL organize navigation links into three localized sections visible to all authenticated members: **Workspace** (Conductor, Tasks, Agents), **Platform** (Observability, Channels, Models, MCP Servers, Skills, Plugins), and **Personal** (Personal Settings). The Personal Settings page (`#settings`) SHALL provide interface language selection, personal-level MCP credential management, and account identity with sign-out.

#### Scenario: Navigate grouped sections as an ordinary member or administrator

- **WHEN** an ordinary member or an administrator signs in and views the sidebar in English or Simplified Chinese
- **THEN** both accounts see the localized **Workspace**, **Platform** (including **Observability** at `#observability` and **Channels** at `#channels`), and **Personal** navigation groups in the same order, can open every Platform page (read-only for ordinary members, with Channels and Observability Channel rows filtered to their YAML-authorized repositories; editable for workspace administrators on Channels, Agents, Models, MCP Servers, and Skills, and editable for `plugin_admin` on Plugins), and can open **Personal Settings** to change language or manage their own personal MCP connections while preserving current thread, trace drawer expansion, and unsent drafts.
