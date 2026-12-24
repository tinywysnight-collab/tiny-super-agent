# Spec Delta

## ADDED Requirements

### Requirement: Configure Agent default reasoning settings

Administrators (`admin`) SHALL configure `reasoning_enabled` (default `false`) and `reasoning_effort` (`low`, `medium`, `high`, or `max`, default `medium`) on immutable Agent versions, preserving omitted fields on partial updates. Wire protocol selection lives on Model Connections (`protocol`). The Agent UI and API responses SHALL omit `api_compatibility`, while `POST /api/agents` and `PUT /api/agents/{id}` ignore legacy `api_compatibility` without spurious version bumps.

#### Scenario: Save and retrieve Agent default reasoning settings and ignore legacy api_compatibility

- **WHEN** a workspace administrator creates or updates an Agent with `reasoning_enabled=true` and `reasoning_effort="low"` (with or without a legacy `api_compatibility="claude"` field), renames or resaves an unchanged historical `'claude'` Agent version, and an ordinary non-administrator member inspects `GET /api/agents` or submits a direct `POST /api/agents` or `PUT /api/agents/{id}` mutation
- **THEN** changing reasoning fields creates a new Agent version, `GET /api/agents` and mutation responses omit `api_compatibility`, renaming or resaving an unchanged historical `'claude'` Agent preserves its existing execution `version` number without incrementing it, and the non-administrator mutation request is rejected with HTTP 403 (`access_denied`).

#### Scenario: Preserve existing reasoning settings when omitted from an Agent update

- **WHEN** an Agent has `reasoning_enabled=true` and `reasoning_effort="high"` and a subsequent administrator `PUT /api/agents/{id}` updates instructions while omitting `reasoning_enabled` and `reasoning_effort`
- **THEN** the new Agent version retains `reasoning_enabled=true` and `reasoning_effort="high"` and omits `api_compatibility` from its response.

## REMOVED Requirements

### Requirement: Configure Agent API compatibility and default reasoning settings

**Reason**: Wire protocol is an endpoint property rather than an Agent reasoning policy and prevented cross-protocol primary/fallback bindings while leaving `claude` unimplemented. Protocol configuration now resides on `model_connection_revisions.protocol` (`openai`, `anthropic`, `gemini`).
**Migration**: Configure `protocol` on each workspace Model Connection and configure `reasoning_enabled` and `reasoning_effort` on Agents under `Configure Agent default reasoning settings`; legacy `api_compatibility` request fields are ignored without bumping unchanged versions, and existing `"claude"` Agent versions execute normally under their bound connection's `protocol`.
