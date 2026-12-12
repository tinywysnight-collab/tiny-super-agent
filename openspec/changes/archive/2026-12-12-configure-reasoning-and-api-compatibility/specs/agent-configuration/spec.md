## ADDED Requirements

### Requirement: Configure Agent API compatibility and default reasoning settings

An Agent definition SHALL allow configuring `api_compatibility` (`openai` or `claude`, defaulting to `openai`), `reasoning_enabled` (boolean, defaulting to `false`), `reasoning_effort` (`low`, `medium`, `high`, or `max`, defaulting to `medium`), and `history_budget_fraction` (defaulting to `0.8`). Updating any of these fields SHALL create a new immutable Agent version while preserving omitted fields on partial updates.

#### Scenario: Save and retrieve Agent reasoning and API compatibility settings

- **WHEN** a member creates or updates an Agent with `api_compatibility="openai"`, `reasoning_enabled=true`, and `reasoning_effort="low"`
- **THEN** the API persists a new Agent version and returns those exact fields on `GET /api/agents`

#### Scenario: Preserve existing reasoning settings when omitted from an Agent update

- **WHEN** an Agent has `reasoning_enabled=true` and `reasoning_effort="high"` and a subsequent `PUT /api/agents/{id}` omits those fields
- **THEN** the saved Agent retains `reasoning_enabled=true`, `reasoning_effort="high"`, and its prior `api_compatibility`
