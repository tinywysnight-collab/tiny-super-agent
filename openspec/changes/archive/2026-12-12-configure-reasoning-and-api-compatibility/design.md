# Design: Configure reasoning and API compatibility

## Schema and Versioning

1. Add `version_reasoning_policy(agent, version, reasoning_enabled, reasoning_effort, api_compatibility)` keyed on `(agent, version)` referencing `versions`. Defaults when absent: `reasoning_enabled = 0`, `reasoning_effort = 'medium'`, `api_compatibility = 'openai'`.
2. Add `run_reasoning_overrides(run, reasoning_effort)` keyed on `run` referencing `runs(id) ON DELETE CASCADE`.
3. Changing `api_compatibility`, `reasoning_enabled`, or `reasoning_effort` on an existing Agent creates a new Agent version, preserving historical runs' bound policy.

## API and Validation

1. `Definition` in `src/agentos/api.py` accepts:
   - `api_compatibility: Literal["openai", "claude"] = "openai"`
   - `reasoning_enabled: bool = False`
   - `reasoning_effort: Literal["low", "medium", "high", "max"] = "medium"`
   - `history_budget_fraction: float = Field(default=0.8, gt=0, le=1)`
   `PUT /api/agents/{agent}` preserves omitted fields from the current Agent version.
2. `TaskInput` and `Reply` accept optional `reasoning_effort: Literal["low", "medium", "high", "max"] | None = None`. `Store.enqueue()` persists a non-null override into `run_reasoning_overrides` and includes the thread's bound Agent reasoning settings (`reasoning_enabled`, `reasoning_effort`, `api_compatibility`) in `Store.thread()` so the chat UI knows whether to display the per-turn effort selector.

## Worker Execution

1. `MeteredChatModel.call_policy()` reads `(reasoning_enabled, reasoning_effort, api_compatibility)` from `version_reasoning_policy` for the run's bound `(agent, version)` plus any override from `run_reasoning_overrides`.
2. Before sending a request, if `api_compatibility == "claude"`, raise `BusinessToolError("claude_api_not_supported")` without calling the OpenAI endpoint.
3. For `api_compatibility == "openai"`, if `reasoning_enabled` is true and `self._reasoning_supported` is true, include `"reasoning_effort": effective_effort` in the outgoing JSON payload and trace `reasoning_effort` in `model_request`.
4. If the gateway returns HTTP `400` or `422` mentioning `reasoning`, set `self._reasoning_supported = False` and retry the turn without `reasoning_effort` (mirroring the existing `stream` compatibility fallback).

## Workspace UI

1. In `src/agentos/static/models.js` (`modelPolicy`), render:
   - `api_compatibility` select (`openai` / `claude` labeled "Claude (coming soon)")
   - `reasoning_enabled` checkbox
   - `reasoning_effort` select (`low` / `medium` / `high` / `max`, disabled when `reasoning_enabled` is unchecked)
   - `history_budget_fraction` defaulting to `0.8`
2. In `src/agentos/static/workspace.js`:
   - Include `api_compatibility`, `reasoning_enabled`, `reasoning_effort` in Agent save/dirty detection.
   - In the chat composer (both new-task router view when the target Agent has `reasoning_enabled` and thread view when the thread's bound Agent has `reasoning_enabled`), render a compact `reasoning_effort` selector initialized to the Agent's default effort and remembered per route across language switches.
   - Send `reasoning_effort` in `POST /api/tasks` and `POST /api/threads/{thread}/messages` when the selector is visible.
3. Localize all new labels and error codes in `src/agentos/static/strings.js` for English and Simplified Chinese.
