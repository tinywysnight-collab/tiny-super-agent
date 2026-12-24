# Spec Delta

## MODIFIED Requirements

### Requirement: Preserve model attribution across a switch

The platform SHALL associate requests and receipts with the executing turn, its connection and its model across `openai`, `anthropic`, and `gemini` protocols. Usage and estimated costs SHALL derive once from raw transport receipts—keeping unreported output or cache counts as `NULL` rather than `0`—and configured pricing under existing coverage rules.

#### Scenario: Inspect a thread that used two models

- **WHEN** a member reopens a thread that received responses from two connections
- **THEN** the execution log distinguishes the two turns and their models. The usage breakdown and totals include their respective reported tokens exactly once, retaining existing unknown-price and missing-receipt indications.

#### Scenario: Normalize token and cache usage across OpenAI, Anthropic, and Gemini receipts

- **WHEN** streaming and non-streaming JSON turns execute against priced `openai`, `anthropic` (`input_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens`, `output_tokens`), and `gemini` (`promptTokenCount`, `cachedContentTokenCount`, `candidatesTokenCount`, `thoughtsTokenCount`) connections—including responses omitting cache keys, reporting `0` cache hits, omitting output token keys on a tool-only Gemini receipt versus reporting explicit `0`, or retrying pre-usage errors
- **THEN** `extract_usage` normalizes raw wire receipts once without double-adding SDK `UsageMetadata` or summing cumulative Gemini stream chunks, preserves `cached_input IS NULL` (`cache_partial=true`) when cache keys are omitted versus `0` (`cache_partial=false`) when explicitly zero, preserves `output IS NULL` (`partial=true`, excluded from `priced_calls`) when Gemini omits both output token keys versus `output=0` (`partial=false`) when explicitly zero, and reports exact totals on `GET /api/usage` and thread details.

## ADDED Requirements

### Requirement: Apply protocol-aware Agent reasoning defaults and per-turn overrides during execution

When `reasoning_enabled=true`, the Worker SHALL map effective effort (`low`, `medium`, `high`, `max`) deterministically within remaining `context_window` bounds (`reasoning_effort` on `openai`, output-bounded `thinking` on `anthropic`, and `thinking_level` on Gemini 3 versus `thinking_budget` on other `gemini` models), omit the entire reasoning field when disabled or stripped after explicit HTTP 400/422 rejection, and replay isolated same-protocol signatures.

#### Scenario: Per-turn reasoning effort maps across OpenAI, Anthropic, and Gemini connections

- **WHEN** Agents bound to `openai`, `anthropic` (normal window, a tight window with `500` remaining tokens, and an exhausted window with `<=0` remaining tokens), `gemini-2.5-pro`, and `gemini-3.1-pro-preview` run with `reasoning_enabled=false` and with `reasoning_enabled=true` across `low`, `medium`, `high`, and `max` overrides
- **THEN** `reasoning_enabled=false` completely omits `reasoning_effort`, `thinking`, and `thinkingConfig` (with `include_thoughts` unset rather than `false`); `reasoning_enabled=true` sends `reasoning_effort` (`low`..`max`) on `openai`, mutually exclusive `thinking_budget` (`2048`..`24576`) on `gemini-2.5-pro`, and `thinking_level` on `gemini-3.1-pro-preview`; and `anthropic` clamps `thinking.budget_tokens` below `max_tokens <= remaining_window`, sets `max_tokens=500` with `thinking` completely omitted when only `500` tokens remain, and stops before dispatch when `remaining_window <= 0`.

#### Scenario: Preserve signed thinking and thought blocks across multi-turn tool calls

- **WHEN** an `anthropic` or `gemini` run returns list-valued content blocks containing visible text, signed `thinking`/`redacted_thinking` or Gemini `thought_signature` metadata, and two parallel tool calls on Turn 1, then executes Turn 2 on the same protocol—or switches on Turn 2 to a cross-protocol fallback connection
- **THEN** `AIMessage.content` preserves the clean visible string text, parallel tool calls retain their exact order and IDs, Turn 2 on the same protocol replays the isolated signature blocks from `_agentos_protocol_replay`, and cross-protocol Turn 2 dispatch or `trace_payloads.input_delta` excludes foreign signature and `redacted_thinking` blocks without mutating stored messages.

#### Scenario: Provider rejecting reasoning parameters falls back cleanly

- **WHEN** an Agent with `reasoning_enabled=true` receives an HTTP 400 or 422 explicitly naming an unsupported reasoning/thinking parameter on primary target A (including a Gemini target rejecting `thinkingConfig`, followed by a later failover to reasoning-capable fallback B), versus receiving an unrelated HTTP 400 for malformed input
- **THEN** target A strips the entire reasoning/thinking field (`thinkingConfig`, `thinking`, or `reasoning_effort`) once (`reasoning_unsupported`) and retries without consuming transient retry attempts while fallback B still evaluates its own reasoning support independently, whereas the unrelated HTTP 400 fails immediately as `content_rejection` without stripping or retrying.

#### Scenario: Execute structured routing, compaction, subagents, and rubric grading across protocols

- **WHEN** workspaces configured separately with `openai`, `anthropic` (`reasoning_enabled=true`), and `gemini` (`reasoning_enabled=true`) connections execute automatic Router assignment (including an invalid candidate response), multi-Agent `stage_plan` (including a malformed plan), `general-purpose` subagent delegation, automatic and manual `compact_conversation`, `/verify` `ToolStrategy` rubric grading, and a turn returning malformed or unauthorized tool arguments
- **THEN** structured Router calls use `method="function_calling"` with extended reasoning disabled, an invalid Router candidate records `invalid_router_choice` on the `chat` span and fails the Run with `model_failed` while keeping `pending_routes` unbound for retry, a malformed `stage_plan` falls back to a single parallel Stage 0 (`invalid_stage_plan_fallback`), `anthropic` `/verify` grading suppresses `thinking` alongside forced `tool_choice`, compaction and subagents succeed, and invalid tool calls are rejected by `parse_calls`.

#### Scenario: Legacy claude api_compatibility versions execute under the bound connection protocol

- **WHEN** a pre-upgrade Agent version stored with `api_compatibility="claude"` executes a run bound to a workspace `anthropic` (or `openai` / `gemini`) connection
- **THEN** the Worker dispatches using the bound connection's `protocol` and completes the run instead of failing with `claude_api_not_supported`.

## REMOVED Requirements

### Requirement: Apply Agent reasoning defaults and per-turn overrides during execution

**Reason**: Replaced by `Apply protocol-aware Agent reasoning defaults and per-turn overrides during execution` so reasoning configuration follows the bound connection's `protocol` (`openai`, `anthropic`, `gemini`) and `claude_api_not_supported` is retired.
**Migration**: Bind Agents to `openai`, `anthropic`, or `gemini` model connections and use `reasoning_enabled` plus `reasoning_effort` (`low`, `medium`, `high`, `max`).
