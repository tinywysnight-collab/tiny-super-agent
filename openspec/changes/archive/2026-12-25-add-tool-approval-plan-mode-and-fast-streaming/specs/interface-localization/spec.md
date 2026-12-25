# Spec Delta

## MODIFIED Requirements

### Requirement: Localize Agent reasoning settings and per-turn chat reasoning selector

The workspace UI SHALL display localized English and Simplified Chinese controls for Model Connection `protocol`, Agent `reasoning_enabled`, default `reasoning_effort`, and `approval_policy`, inline tool-approval review cards (`Approve`, `Edit arguments`, `Reject`), live tool pills, and composer `Plan / Act` mode plus **Approve & Execute Plan**, preserving selections, edited JSON drafts, and unsent messages across language switches.

#### Scenario: Switch language while adjusting per-turn reasoning effort

- **WHEN** a user opens a thread bound to an Agent with `reasoning_enabled=true`, switches the composer between `Act` and `Plan`, changes the composer's reasoning effort selector to `low`, reviews a pending tool-approval card, types an unsent draft, and switches between English and Simplified Chinese
- **THEN** all reasoning, `Plan / Act`, and tool-approval labels update immediately to the chosen language while the `low` effort selection, `Plan / Act` mode, tool-approval argument edits, and unsent composer draft remain intact.

#### Scenario: Localize model connection protocol choices without an Agent API compatibility control

- **WHEN** an administrator selects `Anthropic` or `Gemini` in the Model Connections editor with unsaved edits and opens the Agent editor (including `approval_policy` options), and an ordinary member views Model Connections and Agent details while switching between English and Simplified Chinese
- **THEN** protocol labels, `approval_policy` descriptions, endpoint hints, and protocol errors translate in place while preserving selected values and unsaved form fields, and no `api_compatibility` control appears on Agent views in either language.
