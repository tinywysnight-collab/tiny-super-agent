# Workspace branding

## MODIFIED Requirements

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

## ADDED Requirements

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

The account menu SHALL NOT contain an action bound to one provider. Connection management SHALL be reached through a single generic Connections entry that opens the connections page. The menu SHALL present the language selector, the Connections entry and sign-out as distinct tiers with the shared control gap.

#### Scenario: A workspace with no GitHub connection

- **WHEN** a user opens the account menu in a workspace that has no GitHub connection configured
- **THEN** no GitHub-specific action is shown, and the Connections entry still opens the connections page

#### Scenario: Manage interim polling from Connections

- **WHEN** a member opens Connections to manage GitHub tracking
- **THEN** the existing polling credential remains reachable separately from GitHub MCP execution access
- **AND** the account menu remains provider-neutral throughout the transition to webhook event delivery

#### Scenario: The menu tiers are distinct

- **WHEN** a user opens the account menu
- **THEN** the language selector, Connections and sign-out are visually distinct, separated by the shared gap, and each action has a visible control boundary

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

The Agent editor SHALL submit only supported definition fields when a member changes the model.

#### Scenario: Save a model against the deployed Agent definition API

- **WHEN** a member switches an existing Agent to another model connection or restores the workspace default while the API exposes the original Agent definition fields
- **THEN** saving succeeds, reopening the editor shows the selected model, and unrelated settings are preserved.
