# Spec Delta

## MODIFIED Requirements

### Requirement: Localize Agent reasoning settings and per-turn chat reasoning selector

The workspace UI SHALL display localized English and Simplified Chinese controls for Model Connection `protocol` (`OpenAI-compatible`, `Anthropic`, `Gemini`), Agent `reasoning_enabled` and default `reasoning_effort` (without an Agent-level `api_compatibility` control), and a localized per-turn `reasoning_effort` selector in the chat composer whenever the active Agent has `reasoning_enabled=true`, preserving selections and unsent drafts when switching languages.

#### Scenario: Switch language while adjusting per-turn reasoning effort

- **WHEN** a user opens a thread bound to an Agent with `reasoning_enabled=true`, changes the composer's reasoning effort selector to `low`, types an unsent draft, and switches between English and Simplified Chinese
- **THEN** all reasoning labels update to the chosen language while the `low` selection and unsent draft remain intact.

#### Scenario: Localize model connection protocol choices without an Agent API compatibility control

- **WHEN** an administrator selects `Anthropic` or `Gemini` in the Model Connections editor with unsaved edits and opens the Agent editor, and an ordinary member views Model Connections and Agent details while switching between English and Simplified Chinese
- **THEN** protocol labels, endpoint hints, and protocol errors translate in place while preserving the selected `protocol` and unsaved form fields, and no `api_compatibility` control appears on Agent creation, edit, or detail views in either language.
