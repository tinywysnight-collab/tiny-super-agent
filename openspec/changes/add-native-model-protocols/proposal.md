# Proposal: Native OpenAI, Anthropic, and Gemini Model Protocols

## Why

Workspace model connections and the Worker execution layer currently assume OpenAI Chat Completions (`/chat/completions`) exclusively via `AgentOSChatOpenAI`. Meanwhile, the Agent-level `api_compatibility` field (`openai` or `claude`) places transport protocol ownership on the Agent rather than the endpoint connection and fails immediately at runtime with `claude_api_not_supported` when set to `claude`. Administrators cannot connect native Anthropic Messages API or Google Gemini `generateContent` endpoints without external translation proxies, cannot mix providers between an Agent's primary connection and `fallback_model_connection`, and lose native provider capabilities such as signed thinking blocks, Gemini thought signatures, native PDF delivery formats, and accurate prompt-cache accounting.

## What Changes

- **Move protocol ownership to workspace model connections with strict credential isolation**:
  - Add immutable `protocol` (`openai`, `anthropic`, or `gemini`, defaulting to `openai`) to `model_connection_revisions` (registered in `Store.initialize_schema()` `required_columns` for idempotent schema upgrades) so existing and environment-inherited connections remain compatible while new or edited connections pin their wire protocol per revision.
  - Keep `model_connections.binding()` strictly non-sensitive (`protocol`, `model`, `revision`, `context_window`, `input_media`, connection ID/name) while keeping secret decryption exclusively inside server-side `model_connections.provider()`.
  - Authenticate per protocol via HTTP headers only (`Authorization: Bearer` for OpenAI, `x-api-key` plus `anthropic-version` for Anthropic, and `x-goog-api-key` without URL query secrets for Gemini), block HTTP redirects (`follow_redirects=False`), prevent SDK fallback to Worker process environment variables (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_API_KEY`), and clear stored secrets to `NULL` (`configured=false`) whenever `protocol` or `base_url` changes without a new `api_key`.
- **Retire the placeholder Agent `api_compatibility` control without spurious version bumps**:
  - Remove the `api_compatibility` selector from Agent creation, edit, and read-only detail views and omit `api_compatibility` from public Agent API responses.
  - Accept and ignore legacy `api_compatibility` request fields on `POST /api/agents` and `PUT /api/agents/{id}`, exclude `api_compatibility` from Agent version-equality checks so display-name-only or no-op saves on historical `'claude'` rows do not increment `version`, and execute historical `'claude'` versions under their bound connection's `protocol`.
- **Reuse DeepAgents' official LangChain provider integrations behind unified AgentOS safeguards**:
  - Declare `langchain-anthropic` and `langchain-google-genai` explicitly in `pyproject.toml` alongside `langchain-openai` and instantiate the protocol-matching chat model per attempt (`AgentOSChatOpenAI`, `AgentOSChatAnthropic`, `AgentOSChatGemini`) inside `ScopeModel` across main Agents, `general-purpose` subagents, Router structured decisions (`route` and `stage_plan`), automatic/manual compaction, and `/verify` rubric grading.
  - Separate clean visible `AIMessage.content` strings from isolated per-protocol replay metadata (`_agentos_protocol_replay`) so multi-block Anthropic/Gemini responses never lose text or leak raw signatures across protocols, suppress Anthropic `thinking` when forced `tool_choice` (`ToolStrategy`) is active, and unify transport/stream error handling, single-pass raw-receipt usage normalization (`NULL` vs `0` cache semantics), quota cooldowns, and lookahead secret redaction (`sk-ant-*`, `AIza*`, `x-api-key`, `x-goog-api-key`).

## Capabilities

### New Capabilities

- None.

### Modified Capabilities

- `model-connections`: Add per-connection `protocol` (`openai`, `anthropic`, `gemini`), strict SDK environment-key isolation and header-only Fernet credential transport, separated quota-cooldown skip vs transient overload/timeout retry failover, and target-protocol native media formatting.
- `agent-configuration`: Replace `Configure Agent API compatibility and default reasoning settings` with `Configure Agent default reasoning settings`, removing the Agent-level `api_compatibility` UI/response field without bumping unchanged historical `'claude'` Agent versions.
- `task-conversations`: Replace `Apply Agent reasoning defaults and per-turn overrides during execution` with deterministic protocol-aware reasoning mapping, isolated multi-turn signature replay, cross-protocol Router/compaction/subagent/grader support, and single-source raw token/cache normalization.
- `postgresql-storage`: Upgrade existing schemas idempotently with `model_connection_revisions.protocol` while preserving pinned in-flight `run_model_bindings`.
- `interface-localization`: Localize Model Connection `protocol` controls and protocol-specific errors in English and Simplified Chinese while removing the retired Agent `api_compatibility` selector.
- `observability`: Record active `gen_ai.system` protocol metadata and reasoning streams across OpenAI, Anthropic, and Gemini turns while extending streaming lookahead credential redaction to Anthropic and Google API keys and headers.

## Impact

- **Database & Configuration**: Additive `protocol` column on `model_connection_revisions` in `src/agentos/schema.sql` and `src/agentos/store_bootstrap.py`, connection CRUD/binding/provider contracts in `src/agentos/model_connections.py` and `src/agentos/runtime.py`, and Agent save/projection handling in `src/agentos/api.py`, `src/agentos/store_auth_agents.py`, `src/agentos/store_execution.py`, and `src/agentos/store_types.py`.
- **Worker Model Runtime**: Multi-protocol adapters, isolated replay projection, structured output and grader compatibility, media block encoders, single-source usage normalization, error classification, and redaction across `src/agentos/deep_model.py`, `src/agentos/model_stream.py`, `src/agentos/model_recovery.py`, and `src/agentos/redaction.py`.
- **Web UI, Dependencies & Verification**: `src/agentos/static/models.js`, `src/agentos/static/workspace.js`, `src/agentos/static/strings.js`, `pyproject.toml`, `uv.lock`, `docs/DATABASE.md`, `README.md`, `tests/test_reasoning_policy.py`, `tests/test_deep_runtime.py`, and manual acceptance cases.
