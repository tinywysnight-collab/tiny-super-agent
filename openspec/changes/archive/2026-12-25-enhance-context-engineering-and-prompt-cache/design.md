# Design

## Context

See `proposal.md` for motivation and scope. `deepagents==0.7.46` already ships native `ToolDisclosure` (`deepagents.middleware._tool_disclosure`) and two-tier `SummarizationMiddleware` (`truncate_args_settings` + `_acreate_summary`), while `langchain_anthropic` natively formats `tool_addition` mid-conversation `SystemMessage` blocks when a model profile enables `mid_conversation_tools` and `mid_conversation_system_messages`. Three gaps currently prevent AgentOS from realizing full prefix-cache efficiency and post-compaction accuracy: (1) `OperationDiscovery.awrap_model_call` overwrote `view.messages` with `request.messages` and non-inline protocols sorted disclosed tools alphabetically rather than append-only by first-read anchor; (2) `AgentOSChatOpenAI` omitted `prompt_cache_key`; and (3) `create_summarization_middleware` used identical `0.85` thresholds for both `truncate_args_settings` and full summarization without prepending structured working-state anchors (`DM-4`) or piggybacking bound skill pre-hints (`DM-8`) onto Turn-0 Decision preflight.

## Goals / Non-Goals

**Goals:**
- Preserve KV-cache prefixes when unlocking deferred MCP tools mid-run (zero `tools[]` mutation on Anthropic via native `ToolDisclosure`; strictly append-only anchor-ordered `tools[]` on OpenAI Chat Completions, Gemini, and proxy fallback).
- Route multi-turn `openai` requests consistently to the same provider cache shard via an opaque SHA-256 `prompt_cache_key`, with zero-regression fallback on strict gateways.
- Reclaim context earlier (`60%` window argument truncation) and preserve deterministic working state + `DM-4` high-`noul` user constraints across automatic and manual compaction, plus piggyback `DM-8` bound skill pre-selection onto Turn-0 Decision preflight with zero extra HTTP calls.

**Non-Goals:**
- Switching `AgentOSChatOpenAI` from Chat Completions to the OpenAI Responses API (`use_responses_api=True`), which would break third-party OpenAI-compatible providers (`GLM-5.4`, DeepSeek, Qwen, vLLM).

## Decisions

1. **Preserve inline `ToolDisclosure` messages on Anthropic and enforce anchor-ordered append-only fallback**:
   - *Rationale*: In `OperationDiscovery.awrap_model_call` (`src/agentos/deep_graph.py`), map temporary `{turn}:` prefixed transcript messages back to their original `request.messages[i]` objects by object identity while retaining any newly inserted `SystemMessage` (`tool_addition`) blocks in `view.messages`. Enable `mid_conversation_tools=True` and `mid_conversation_system_messages=True` on `_default_model_profile(..., protocol="anthropic")`. In `ModelResilienceMiddleware`, if an Anthropic-compatible proxy rejects `tool_addition` / `mid-conversation-tool-changes` / `inline-tools` with HTTP 400/422, disable `mid_conversation_tools` on that target's profile and retry once (`inline_tools_unsupported`). When `mid_conversation_tools` is `False`, bind newly disclosed tools sorted by `(first_read_message_index, tool_name)` so `tools[]` grows strictly append-only.
2. **Deterministic opaque `prompt_cache_key` on `protocol="openai"`**:
   - *Rationale*: `SHA-256("agentos:pck:{ws}:{thread_or_task}:{agent_id}:{stage}")[:32]` is 32 lowercase hex characters, deterministic across turns and Worker replicas, and leaks zero user data. Adding `_is_prompt_cache_key_rejection` to `ModelResilienceMiddleware` strips `prompt_cache_key` once on HTTP 400/422 when a non-OpenAI gateway uses `extra="forbid"`.
3. **60% pre-summarization argument truncation + `[Preserved Working State]` (`DM-4`) summary header**:
   - *Rationale*: Passing `truncate_args_settings={"trigger": ("fraction", 0.60), "keep": ("fraction", 0.15), "max_length": 2000}` to `SummarizationMiddleware` reclaims oversized old `write_file`/`edit_file` arguments before hitting the `0.85` summarization trigger while leaving normal below-60% turns byte-identical. Wrapping `summ._acreate_summary` prepends a deterministic `[Preserved Working State]` block (touched file paths extracted from tool calls, active non-completed `todos`, completed mutating tool receipts, and up to 5 high-`noul` user constraints scored via `evaluate_workspace_decisions(..., purpose="compaction_anchors")` when a Decision model is configured).
4. **Zero-extra-call `DM-8` bound skill pre-hinting in `_run_turn0_decision_preflight`**:
   - *Rationale*: Loading `selected_skills` ahead of `_run_turn0_decision_preflight` lets us add up to 8 `skill_{idx}` `noul` questions to the existing single Turn-0 Decision batch. Top-2 skills (`noul >= 0.60`) are recorded in `decision_turn0_preflight` and appended as a lightweight tail supplement (`Read '/skills/main/<name>/SKILL.md' directly with read_file without calling ls on skill subdirectories`) so `system_prompt` stays immutable across turns.

## Risks / Trade-offs

- **[Risk] Local `tests/protocol_stub.py` or custom Anthropic proxies might inspect `messages` assuming no mid-conversation `system` role or beta header** → *Mitigation*: Verify `tests/protocol_stub.py` handles mid-conversation `system` / `tool_addition` cleanly and keep automatic HTTP 400/422 `inline_tools_unsupported` downgrade in `ModelResilienceMiddleware`.
- **[Risk] Non-OpenAI compatible endpoints rejecting `prompt_cache_key`** → *Mitigation*: Detect explicit `prompt_cache_key` HTTP 400/422 errors and strip once per target without consuming retry attempts, identical to `reasoning_unsupported`.
