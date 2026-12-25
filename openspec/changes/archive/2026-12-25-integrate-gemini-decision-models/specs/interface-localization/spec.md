# Spec Delta

## ADDED Requirements

### Requirement: Localize decision model connection controls and badges

The `#models` governance view SHALL localize `kind="decision"` labels, Gemini protocol lock guidance, and workspace decision-default badges in English and Simplified Chinese, preserving unsaved form inputs across in-place language switches.

#### Scenario: Switch languages while editing a decision model connection

- **WHEN** an administrator selects the `decision` connection kind in `#models`, enters a name and `gemini-decision-2` model identifier, and toggles the workspace language between English and Simplified Chinese
- **THEN** the connection kind badge, Gemini protocol lock notice, and workspace decision-default checkbox re-render in the chosen language while keeping the unsaved draft values intact and hiding inapplicable media and context-window fields.
