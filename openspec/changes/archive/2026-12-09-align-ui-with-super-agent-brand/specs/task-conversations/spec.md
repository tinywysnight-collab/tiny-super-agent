## MODIFIED Requirements

### Requirement: Expand and collapse conversation panels independently

The workspace MUST allow users to expand or collapse the members, task threads and conversation tree panels independently in the current view. On phones the Task threads button reveals the panels. Within the visible panel area, section headings remain accessible while collapsed, support keyboard operation and expose their expanded state to assistive technology.

#### Scenario: Open Router or a task thread for the first time

- **WHEN** the user first opens Router or a thread in this window and has not changed the panel state
- **THEN** Within the panel area, Router expands only Task threads, and the thread expands only its members panel. Collapsing Task threads hides its filters and task cards together.

#### Scenario: Toggle panels independently

- **WHEN** the user clicks a panel heading or activates its heading control with the keyboard
- **THEN** that panel toggles while the other panels retain their states. On a narrow thread view with all three panels collapsed, their three compact heading controls remain visible inside the open panel area and the user can reopen each panel individually.

#### Scenario: Preserve panel choices when the conversation redraws

- **WHEN** the user adjusts a panel and the open conversation redraws because of a new message, a membership update or a change of interface language
- **THEN** each panel retains its expanded or collapsed state. Reopening it shows its latest content.

#### Scenario: Open Router panels on a narrow screen

- **WHEN** the user opens Router directly in a narrow window or returns to Router from a task thread
- **THEN** at phone widths the panel area starts hidden until the user activates Task threads. Above 640 CSS pixels the panel area is visible immediately. Inside it the localized Task threads and Conversation tree headings are both visible. Task threads starts expanded with its filters and existing cards. Conversation tree starts collapsed. Each heading toggles only its own panel and remains available to reopen it.

#### Scenario: Read the conversation tree beside a long task list

- **WHEN** a user expands the conversation tree while the task index is open on a narrow Router or thread with multiple tasks
- **THEN** the first linked conversation is fully visible on expansion and the user can scroll within the tree to select later links while the index stays expanded and the composer remains in view

#### Scenario: Scroll cards beneath the task heading

- **WHEN** the user scrolls the narrow task index with the conversation tree open or closed
- **THEN** cards pass beneath the readable task heading, and tapping the heading toggles the index while keeping the current conversation open

#### Scenario: View an empty task index or status filter

- **WHEN** the expanded task index has no tasks to display
- **THEN** it shows a compact bordered message with a decorative icon and localized text distinguishing an empty task list from an empty waiting or completed filter
- **AND** returning to a filter with matching tasks replaces the message with their task cards

## ADDED Requirements

### Requirement: Choose a Router mention with the keyboard

The Router composer SHALL support keyboard navigation of the visible, filtered Agent suggestions.

#### Scenario: Select or dismiss a mention without dispatching

- **WHEN** a user types an Agent mention and presses Down or Up
- **THEN** focus moves to the first or last matching Agent respectively, and subsequent arrow keys move through the matches, wrapping at either end
- **AND** Enter on a focused candidate inserts that Agent into the draft while Escape dismisses suggestions without changing the draft. Both return focus to the composer. Sending the completed draft dispatches it to the selected Agent.

#### Scenario: Identify Agents in the candidate list

- **WHEN** the user opens mention suggestions
- **THEN** each row shows a decorative initial before the Agent name, omits tool names, and exposes the full Agent name for selection even when the visible name is truncated

### Requirement: Show task publication and thread activity on a timeline

Task cards and the task list SHALL display an immutable local publication time. The conversation tree SHALL list visible top-level threads in descending order of their latest persisted activity, including delegated work shown in that thread. A thread without dated events uses its publication time.

#### Scenario: Activity moves an older thread to the top

- **WHEN** a user publishes two tasks and later sends a follow-up in the older thread, or a Worker records progress in it
- **THEN** the tree updates its activity time and moves the thread above less recently active conversations without changing publication times or the Router feed order
- **AND** reloading preserves the ordering, and opening a conversation without a new event leaves its activity time unchanged

#### Scenario: Read timestamps on individual conversation turns

- **WHEN** a user reads a Router exchange, a thread message, or a delegated conversation
- **THEN** each turn displays its local date and time. Newly stored user and Agent messages retain their individual server timestamps across refreshes, language changes, and repeat submissions.
- **AND** historical messages with a reconstructed run time carry an estimate label. If only the task publication time is known, the interface identifies it as the task publication time.
