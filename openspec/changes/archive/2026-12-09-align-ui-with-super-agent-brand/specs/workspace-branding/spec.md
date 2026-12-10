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

## ADDED Requirements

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

All workspace views SHALL use the colour roles, gradients, local system font stack and responsive type sizes in the [visual reference](#visual-reference).

#### Scenario: Consistent styling across views

- **WHEN** a reviewer compares the login page, Router, task list, thread view, Agent list, Agent editor and plugin admin page against the selected workspace values
- **THEN** each view uses the specified colour roles, system font stack and type sizes for that viewport
- **AND** the pilot uses green for sign-in, new tasks, selected navigation and success, blue for send and links, and blue-green accents on the login card and Router header

#### Scenario: Typeface unavailable

- **WHEN** the first font in the system stack is unavailable
- **THEN** pages render in a system sans-serif font with the same layout, and no text is hidden or clipped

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
