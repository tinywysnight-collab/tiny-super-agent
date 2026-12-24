# Spec Delta

## ADDED Requirements

### Requirement: Manage sandbox projects from the conversation sidebar

A thread with sandbox controls MUST show one localized Sandbox projects section after Thread members and before Task threads in the right sidebar. It SHALL start collapsed, toggle independently by keyboard or pointer and keep its expanded state on same-view redraws. The section and its actions MUST remain within the panel area. Visibility changes SHALL preserve the draft, assignments, files and access rules.

#### Scenario: Hide and reopen project controls without changing the sandbox
- **WHEN** a participant opens a thread with sandbox controls, expands Sandbox projects, inspects files, then collapses and reopens it
- **THEN** the controls are accessible in the sidebar without covering messages. Toggling the heading preserves project state, the unsent draft and permissions. Owner-only actions remain restricted and history recovery remains available.

#### Scenario: Use the project section on a phone
- **WHEN** a participant opens Task threads on a phone, toggles Sandbox projects and switches interface language
- **THEN** the same localized section fits the available width. It retains its current state on redraw. Dismissing the panel area returns to the conversation without a floating card.
