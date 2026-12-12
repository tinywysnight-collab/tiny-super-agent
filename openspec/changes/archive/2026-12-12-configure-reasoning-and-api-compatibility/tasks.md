# Tasks: Configure reasoning and API compatibility

Manual end-to-end cases are in [testcases.md](testcases.md) (`REA-01` through `REA-05`).

## 1. Schema, Store, and API

- [x] 1.1 Add additive tables `version_reasoning_policy` and `run_reasoning_overrides` to `src/agentos/schema.sql`.
- [x] 1.2 Extend `Store.agents`, `Store.save_agent`, `Store.thread`, and `Store.enqueue` in `src/agentos/store.py` to persist and return `api_compatibility`, `reasoning_enabled`, `reasoning_effort`, and per-run `reasoning_effort` overrides (REA-01, REA-02).
- [x] 1.3 Extend `Definition`, `TaskInput`, and `Reply` in `src/agentos/api.py` to validate and pass through `api_compatibility`, `reasoning_enabled`, and `reasoning_effort` (REA-01, REA-02).

## 2. Worker Model Transport

- [x] 2.1 Update `MeteredChatModel.call_policy` and `_complete_turn` in `src/agentos/deep_model.py` to enforce `api_compatibility` (`claude_api_not_supported` for `claude`), attach `reasoning_effort` when `reasoning_enabled=true` (preferring run override over Agent default), trace `reasoning_effort` in `model_request`, and strip+retry on HTTP 400/422 `reasoning` rejection (REA-02, REA-03, REA-04).

## 3. Workspace UI and Localization

- [x] 3.1 Add `api_compatibility`, `reasoning_enabled`, and default `reasoning_effort` controls to Agent Model Policy in `src/agentos/static/models.js` and wire save/dirty-check in `src/agentos/static/workspace.js` (REA-01, REA-05).
- [x] 3.2 Add a per-turn `reasoning_effort` selector to the chat composer in `src/agentos/static/workspace.js` when the active Agent has `reasoning_enabled=true`, sending `reasoning_effort` on task/reply submission and preserving selection across language switches (REA-02, REA-05).
- [x] 3.3 Add English and Simplified Chinese strings in `src/agentos/static/strings.js` and compact styling in `src/agentos/static/workspace.css` (REA-05).

## 4. Automated Verification

- [x] 4.1 Add automated backend tests covering Agent reasoning persistence/versioning, per-turn override precedence, 400/422 fallback, and `claude_api_not_supported` in `tests/test_reasoning_policy.py` (REA-01 through REA-04).
- [x] 4.2 Run `ruff`, strict `mypy`, strict `openspec validate`, `uv build`, and full `pytest --cov` (REA-01 through REA-05).
- [x] 4.3 Add `max` to `reasoning_effort` (`low` | `medium` | `high` | `max`) across API, Worker, and bilingual UI, and raise default `history_budget_fraction` from `0.5` to `0.8` (REA-01, REA-02, REA-05).
