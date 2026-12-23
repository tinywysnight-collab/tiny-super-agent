## MODIFIED Requirements

### Requirement: Configure Agent API compatibility and default reasoning settings

An Agent definition SHALL allow workspace administrators (`admin`) to configure `api_compatibility` (`openai` or `claude`, defaulting to `openai`), `reasoning_enabled` (boolean, defaulting to `false`), and `reasoning_effort` (`low`, `medium`, `high`, or `max`, defaulting to `medium`). Updating any of these fields SHALL create a new immutable Agent version while preserving omitted fields on partial updates.

#### Scenario: Save and retrieve Agent reasoning and API compatibility settings

- **WHEN** a workspace administrator creates or updates an Agent with `api_compatibility="openai"`, `reasoning_enabled=true`, and `reasoning_effort="low"`, and an ordinary non-administrator member inspects `GET /api/agents` or submits a direct `POST /api/agents` or `PUT /api/agents/{id}` mutation
- **THEN** the administrator save persists a new Agent version, `GET /api/agents` returns those exact fields to both administrators and ordinary members, and the non-administrator mutation request is rejected with HTTP 403 (`access_denied`) without creating or modifying a version.

#### Scenario: Preserve existing reasoning settings when omitted from an Agent update

- **WHEN** an Agent has `reasoning_enabled=true` and `reasoning_effort="high"` and a subsequent administrator `PUT /api/agents/{id}` omits those fields
- **THEN** the saved Agent retains `reasoning_enabled=true`, `reasoning_effort="high"`, and its prior `api_compatibility`.

### Requirement: Configure optional run resource limits and fallback connection on an Agent

An Agent definition MAY allow workspace administrators (`admin`) to configure positive integer `harness_limits` fields `max_input_tokens` (default `2000000`), `max_model_calls` (default `80`), and `max_run_seconds` (default `1800`), plus an optional workspace `fallback_model_connection`. Updating any of these fields SHALL publish a new immutable Agent version while preserving omitted fields on partial updates.

#### Scenario: Save and preserve optional Agent run limits and fallback connection

- **WHEN** a workspace administrator creates or updates an Agent with `harness_limits={"max_input_tokens": 500000, "max_model_calls": 40, "max_run_seconds": 600}` and `fallback_model_connection` pointing to a workspace backup connection, and later updates only the Agent's instructions
- **THEN** the API persists a new Agent version on each administrator configuration change and returns those preserved `harness_limits` and `fallback_model_connection` values on `GET /api/agents`.
