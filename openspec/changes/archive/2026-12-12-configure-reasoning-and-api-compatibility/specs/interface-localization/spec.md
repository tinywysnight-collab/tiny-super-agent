## ADDED Requirements

### Requirement: Localize Agent reasoning settings and per-turn chat reasoning selector

The workspace UI SHALL display localized English and Simplified Chinese controls for `api_compatibility`, `reasoning_enabled`, and default `reasoning_effort` in Agent configuration, and SHALL display a localized per-turn `reasoning_effort` selector in the chat composer whenever the active Agent has `reasoning_enabled=true`, preserving the selected effort and unsent draft when switching languages.

#### Scenario: Switch language while adjusting per-turn reasoning effort

- **WHEN** a user opens a thread bound to an Agent with `reasoning_enabled=true`, changes the composer's reasoning effort selector to `low`, types an unsent draft, and switches between English and Simplified Chinese
- **THEN** all reasoning labels update to the chosen language while the `low` selection and unsent draft remain intact
