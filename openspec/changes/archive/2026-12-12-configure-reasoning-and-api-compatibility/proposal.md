# Proposal: Configure reasoning and API compatibility

## Why

Different tasks and models have different reasoning needs. Some models run with reasoning disabled by default, while others default to maximum reasoning effort unless configured otherwise. Users need a clear way to configure per-Agent API compatibility (`openai` implemented now; `claude` reserved for future support), whether reasoning is enabled, and the default reasoning effort (`low`, `medium`, `high`, `max`), and to override reasoning effort per turn in the chat composer when reasoning is enabled on the active Agent.

## What Changes

- Add additive SQLite tables (`version_reasoning_policy` and `run_reasoning_overrides`) storing per-Agent-version `api_compatibility` (`openai` | `claude`, default `openai`), `reasoning_enabled` (boolean, default `false`), `reasoning_effort` (`low` | `medium` | `high` | `max`, default `medium`), and optional per-run `reasoning_effort` overrides.
- Raise the default `history_budget_fraction` from `0.5` to `0.8` across backend defaults and Agent UI so collection and synthesis retain broader context consistently without breaking KV-cache prefix reuse.
- Extend `POST/PUT /api/agents` and `GET /api/agents` to validate, persist, and return `api_compatibility`, `reasoning_enabled`, and `reasoning_effort`, creating a new immutable Agent version when any of those fields change.
- Extend `POST /api/tasks` and `POST /api/threads/{thread}/messages` to accept an optional per-turn `reasoning_effort` (`low` | `medium` | `high` | `max`) override and persist it for that run.
- Update `MeteredChatModel` in the Worker to enforce `api_compatibility` (`openai` executes via the OpenAI-compatible client; `claude` fails cleanly with `claude_api_not_supported` until Claude transport is added), send `reasoning_effort` when reasoning is enabled (using the run override or Agent default), record the active effort in `model_request` traces, and automatically strip `reasoning_effort` and retry if an OpenAI-compatible gateway rejects the parameter with HTTP 400/422.
- Update the bilingual workspace UI (`models.js`, `workspace.js`, `strings.js`) to configure `api_compatibility`, `reasoning_enabled`, and default `reasoning_effort` in the Agent editor, and to show a per-turn reasoning effort selector in the chat composer whenever the active Agent has reasoning enabled (preserving selection and draft across language switches).

## Impact

- Additive schema only (`CREATE TABLE IF NOT EXISTS`); existing workspaces and threads remain fully compatible with default `api_compatibility="openai"`, `reasoning_enabled=false`, and `reasoning_effort="medium"`.
- No provider-specific hardcoding; gateways that reject `reasoning_effort` degrade gracefully without failing the run.
