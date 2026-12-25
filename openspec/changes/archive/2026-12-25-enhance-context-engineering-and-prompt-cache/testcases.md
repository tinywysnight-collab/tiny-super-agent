# Manual End-to-End Test Cases — `enhance-context-engineering-and-prompt-cache`

## Shared Prerequisites

- Start PostgreSQL 16+ with an isolated test database (`AGENTOS_TEST_DB_URL`) or a disposable QA schema in `agentos_test` (`http://127.0.0.1:5194`) alongside `uv run python -m tests.protocol_stub --host 127.0.0.1 --port 18980` or live Anthropic, OpenAI, and Gemini endpoints.
- Sign in as `owner`.

---

## Case `CEC-01`: Mid-Conversation Deferred MCP Tool Discovery Preserves KV-Cache Prefixes

- **Spec scenario**: `agent-context` -> *Discover a deferred operation and a skill*
- **Prerequisites & roles**: Agent bound to an MCP server with `>= 8` operations (`files_read` enabled), tested once with an `anthropic` connection and once with an `openai` or `gemini` connection (plus an Anthropic-compatible proxy rejecting `tool_addition` with HTTP 400).
- **Concrete inputs**:
  - Turn 1: `Read /mcp-tools/main/<tool_z>/SKILL.md and summarize its parameters.`
  - Turn 2: `Now read /mcp-tools/main/<tool_a>/SKILL.md and invoke both tools.`
- **Numbered actions**:
  1. Run Turn 1 and Turn 2 on the `anthropic` connection and inspect recorded wire payloads (`tools` array and mid-conversation `system` `tool_addition` blocks).
  2. Repeat against an Anthropic-compatible stub returning HTTP 400 `"unknown block type: tool_addition"` on the first inline attempt.
  3. Repeat Turn 1 (unlocking `tool_z`) and Turn 2 (unlocking `tool_a`) on the `openai` connection and inspect `payload["tools"]` ordering across turns.
- **Observable expected results**:
  - On native Anthropic, top-level `payload["tools"]` and `payload["system"]` remain 100% byte-identical across Turn 1, Turn 2, and Turn 3 while `tool_addition` blocks appear at fixed anchored message positions.
  - On the proxy rejecting `tool_addition`, the Worker automatically downgrades once (`inline_tools_unsupported`) without failing the run.
  - On `openai`/`gemini` (and fallback mode), `payload["tools"]` appends `[..., tool_z]` then `[..., tool_z, tool_a]` in first-read order rather than inserting `tool_a` ahead of `tool_z`.
- **Evidence to record**: Recorded wire `tools` names list per turn and `cached_input` hit metrics in Trace Inspector.

---

## Case `CEC-02`: OpenAI `prompt_cache_key` Shard Pinning and Strict-Gateway Fallback

- **Spec scenario**: `model-connections` -> *Route OpenAI multi-turn requests with a deterministic prompt cache key and strip on gateway rejection*
- **Prerequisites & roles**: Workspace with one standard `protocol="openai"` connection and one strict `protocol="openai"` gateway returning HTTP 400 `"Extra inputs are not permitted: prompt_cache_key"`.
- **Concrete inputs**:
  - Two-turn conversation in `#thread/<id>`: Turn 1 `Inspect context_info`, Turn 2 `Check current_time in UTC`.
- **Numbered actions**:
  1. Execute both turns against the standard `openai` stub and inspect `payload["prompt_cache_key"]` on every request in that thread.
  2. Switch the Agent to the strict `openai` gateway stub and execute the same prompt.
- **Observable expected results**:
  - All main-scope turns in the same `(ws, thread, agent)` send an identical 32-char lowercase hex `prompt_cache_key` containing zero plaintext prompt, username, or API key data, while subagent scopes use a distinct stage-scoped key.
  - When the strict gateway rejects `prompt_cache_key`, the Worker strips `prompt_cache_key` once (`prompt_cache_key_unsupported`), completes the turn cleanly without consuming transient retry budget, and omits `prompt_cache_key` on subsequent turns for that target.
- **Evidence to record**: Stub wire request payloads and `trace_spans` attributes.

---

## Case `CEC-03`: Pre-Summarization Argument Truncation and `[Preserved Working State]` (`DM-4`) Compaction Anchors

- **Spec scenario**: `agent-context` -> *Compact eligible context and keep working*
- **Prerequisites & roles**: Agent with `files_read`, `files_write`, `conversation` (`compact_conversation`, `write_todos`), and an active default `gemini-decision-2` connection.
- **Concrete inputs**:
  - Multi-turn session writing `/shared/architecture.md`, updating `write_todos` (`in_progress`: `"Verify OAuth callback origin"`), stating explicit user constraint `"Never modify legacy_v1 tables and keep ports above 8000"`, and invoking `compact_conversation`.
- **Numbered actions**:
  1. Execute the file write and `write_todos` turns with user constraints in `#thread/<id>`.
  2. Trigger `compact_conversation` (or cross the `85%` automatic summarization window after `60%` argument truncation).
  3. Inspect the resulting summary message in the next turn's model input delta (`Trace Drawer -> Input Delta`).
- **Observable expected results**:
  - Large older tool arguments above `60%` window are truncated before full summarization is needed.
  - When compaction executes, the summary starts with `[Preserved Working State]` listing `/shared/architecture.md`, active `write_todos` item `"Verify OAuth callback origin"`, completed mutating receipt `write_file`, and the `DM-4`-selected user constraint (`"Never modify legacy_v1 tables..."`).
- **Evidence to record**: `trace_payloads.input_delta` on the post-compaction `chat` span and `stage="decision"` (`purpose="compaction_anchors"`) trace span.

---

## Case `CEC-04`: Zero-Extra-Call Turn-0 Bound Skill Pre-Hinting (`DM-8`)

- **Spec scenario**: `task-conversations` -> *Route an unmentioned task and pre-unlock Top-K deferred MCP tools without mid-run cache churn*
- **Prerequisites & roles**: Workspace with active default `gemini-decision-2` connection and an Agent (`@PA`) binding two published skills (`pptx` and `sql-audit`) plus `files_read`.
- **Concrete inputs**:
  - Prompt: `@PA Generate a 3-slide quarterly sample presentation.`
- **Numbered actions**:
  1. Submit the prompt and inspect `run_events` (`decision_turn0_preflight`) and `trace_spans` (`stage="decision"`).
  2. Inspect Turn 1's tool calls in **Tool calls** / **Trace Inspector**.
- **Observable expected results**:
  - Exactly **one** `turn0_preflight` Decision HTTP call executes at Turn 0, evaluating bound skills alongside `DM-1b`/`DM-3` and persisting `pre_selected_skills: ["/skills/main/pptx/SKILL.md"]`.
  - Turn 0 delivers a tail supplement guiding the Agent to call `read_file("/skills/main/pptx/SKILL.md")` directly without calling `ls` on `/skills/main/pptx` and without mutating `system_prompt`.
- **Evidence to record**: `decision_turn0_preflight` event JSON and Turn-1 `read_file` receipt (`0` `ls` `tool_error` spans).
