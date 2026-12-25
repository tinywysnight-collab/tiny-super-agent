# Proposal

## Why

Mid-conversation lazy MCP tool discovery currently mutates `request.tools` (or overwrites inline disclosure messages in `OperationDiscovery.awrap_model_call`), invalidating the provider KV prefix cache across `tools`, `system`, and all prior turns; OpenAI requests also omit `prompt_cache_key`, causing multi-turn shard cache misses, while context compaction summarizes at 85% window capacity without offloading stale oversized tool outputs early or anchoring working-state facts (`DM-4`) and bound skill hints (`DM-8`). Raising Context Engineering & Cache Optimization from `7.4` to `9.2` cuts multi-turn latency and input-token cost without altering existing tool permissions.

## What Changes

- Enable native inline mid-conversation tool disclosure (`mid_conversation_tools=True`, `mid_conversation_system_messages=True` via `deepagents` `ToolDisclosure`) for Anthropic connections while preserving inline disclosure messages in `OperationDiscovery.awrap_model_call` (with automatic `HTTP 400/422` gateway fallback), and enforce strictly append-only anchor-ordered `tools[]` binding on non-inline protocols (`openai`, `gemini`) so unlocking a second deferred MCP tool never shifts earlier tool positions.
- Inject a deterministic, PII-free SHA-256 `prompt_cache_key` (`(ws, thread_or_task, agent_id, stage)`) on `protocol="openai"` model requests to pin multi-turn prefix routing to the same provider cache shard, with automatic one-shot parameter stripping if an OpenAI-compatible gateway rejects `prompt_cache_key` with HTTP 400/422.
- Upgrade context compaction in `src/agentos/deep_graph.py` to two cache-friendly stages: (1) configure earlier pre-summarization argument truncation (`truncate_args_settings` at `60%` window) and offload aged large `ToolMessage` results (`> 4,000` chars outside the preserved tail) via `deepagents`'s `_aoffload_tool_message_content` only at threshold crossings so normal turns never mutate historical message bytes; and (2) prepend a structured `[Preserved Working State]` anchor block (touched virtual/`/shared/`/sandbox paths, active `write_todos`, completed mutating receipts, and `DM-4` high-`noul` user constraints when a Decision model is configured) onto automatic and `compact_conversation` summaries.
- Piggyback bound workspace skill relevance questions (`DM-8`, `<= 8` `noul` questions, zero extra HTTP calls) onto the existing Turn-0 `_run_turn0_decision_preflight` batch in `src/agentos/deep_execution.py` and surface direct `read_file('/skills/main/<name>/SKILL.md')` guidance for matched skills without mutating `system_prompt`.

## Capabilities

### New Capabilities

### Modified Capabilities
- `model-connections`: Add deterministic `prompt_cache_key` shard routing (with gateway HTTP 400/422 fallback) for `openai` connections and inline `tool_addition` mid-conversation disclosure (with proxy fallback) for `anthropic` connections while preserving stable prompt-cache prefixes.
- `agent-context`: Preserve KV-cache prefixes during mid-run `/mcp-tools/...` discovery via inline or append-only tool disclosure, offload aged oversized tool outputs at pre-compaction thresholds, and prepend `[Preserved Working State]` + `DM-4` constraint anchors to context compaction summaries.
- `task-conversations`: Extend Turn-0 `decision_turn0_preflight` (`DM-8`) to evaluate bound workspace skills in the same zero-output preflight batch and inject direct `read_file('/skills/main/<name>/SKILL.md')` hints without mutating the cached system prompt.

## Impact

- **Runtime modules**: `src/agentos/deep_model.py`, `src/agentos/deep_graph.py`, `src/agentos/deep_execution.py`, `src/agentos/context_tools.py`.
- **Tests & casebooks**: `tests/test_prompt_cache_and_streaming.py`, `tests/test_decision_models.py`, `tests/protocol_stub.py`, `testcases/enhance-context-engineering-and-prompt-cache.md`, `testcases/README.md`, `tests/qa_catalog.py`.
