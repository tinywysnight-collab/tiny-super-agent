## ADDED Requirements

### Requirement: Apply Agent reasoning defaults and per-turn overrides during execution

When an Agent uses `api_compatibility="openai"` and `reasoning_enabled=true`, the Worker SHALL send `reasoning_effort` using the run override if supplied or else the Agent default, and SHALL strip `reasoning_effort` and retry if the provider rejects it with HTTP 400 or 422. When `reasoning_enabled=false`, the Worker SHALL omit `reasoning_effort`. When `api_compatibility="claude"`, the Worker SHALL fail the run with `claude_api_not_supported`.

#### Scenario: Per-turn reasoning effort overrides the Agent default

- **WHEN** an Agent is configured with `reasoning_enabled=true` and `reasoning_effort="medium"`, and a user submits a task or reply with `reasoning_effort="low"`
- **THEN** the outgoing OpenAI-compatible model request includes `"reasoning_effort": "low"` and the `model_request` trace records `"reasoning_effort": "low"`

#### Scenario: Provider rejecting reasoning_effort falls back cleanly

- **WHEN** an Agent has `reasoning_enabled=true` and the provider returns HTTP 400 mentioning an unsupported `reasoning_effort` parameter
- **THEN** the Worker retries the request without `reasoning_effort` and completes the run

#### Scenario: Claude compatibility reports an explicit unsupported error

- **WHEN** an Agent configured with `api_compatibility="claude"` executes a run
- **THEN** the Worker does not call the OpenAI endpoint and fails the run with `claude_api_not_supported`
