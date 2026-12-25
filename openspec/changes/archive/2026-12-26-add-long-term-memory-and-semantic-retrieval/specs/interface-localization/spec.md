# Spec Delta

## ADDED Requirements

### Requirement: Localize embedding model controls and the workspace memory governance view

The `#models` view SHALL localize `kind="embedding"` labels, protocol options (`OpenAI` and `Gemini`), auto-reuse status hints, and workspace embedding-default badges in English and Simplified Chinese, and the `#memory` workspace view SHALL localize scope tabs (`My Memory`, `Agent Memory`, `Workspace Memory`), active retrieval mode badges, file editors, hybrid search controls, and delete/clear confirmations while preserving unsaved drafts and search inputs across language switches.

#### Scenario: Switch languages while configuring an embedding connection and editing memory files

- **WHEN** an administrator selects `kind="embedding"` in `#models` with unsaved fields, then opens `#memory`, types an unsaved Markdown edit in `/memory/user/AGENTS.md` and a hybrid search query, and switches the interface between English and Simplified Chinese
- **THEN** `#models` embedding labels/badges and `#memory` scope tabs, retrieval mode indicators, editor actions, and search headers update immediately in place while preserving unsaved form inputs, the unsaved Markdown memory draft, and the search query text.
