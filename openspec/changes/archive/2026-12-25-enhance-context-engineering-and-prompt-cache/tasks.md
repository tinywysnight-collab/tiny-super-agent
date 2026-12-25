# Tasks

Manual end-to-end casebook: [testcases.md](testcases.md) (`CEC-01` through `CEC-04`).

## 1. Cache-Preserving Mid-Conversation Tool Disclosure and OpenAI Prompt Cache Key

- [x] 1.1 Preserve inline `ToolDisclosure` messages (`tool_addition`) in `OperationDiscovery.awrap_model_call` while enabling `mid_conversation_tools` and `mid_conversation_system_messages` on Anthropic profiles (with automatic HTTP 400/422 proxy fallback), and enforce strictly append-only first-read anchor ordering for non-inline protocols in `src/agentos/deep_graph.py` and `src/agentos/deep_model.py`; verify in `tests/test_prompt_cache_and_streaming.py` (`CEC-01`).
- [x] 1.2 Inject deterministic SHA-256 `prompt_cache_key` (`(ws, thread_or_task, agent_id, stage)`) on `protocol="openai"` requests and strip it once per target on explicit HTTP 400/422 gateway rejection in `src/agentos/deep_model.py`; verify multi-turn shard key consistency and gateway fallback in `tests/test_prompt_cache_and_streaming.py` (`CEC-02`).

## 2. Two-Stage Pre-Compaction Truncation, Working-State Anchors (`DM-4`), and Turn-0 Skill Hints (`DM-8`)

- [x] 2.1 Configure `60%` window pre-summarization argument truncation (`truncate_args_settings`) and prepend structured `[Preserved Working State]` anchors (touched paths, pending `write_todos`, completed mutating receipts, and `DM-4` high-`noul` user constraints) onto automatic and `compact_conversation` summaries in `src/agentos/deep_graph.py`; verify in `tests/test_prompt_cache_and_streaming.py` and `tests/test_decision_models.py` (`CEC-03`).
- [x] 2.2 Load bound workspace skills ahead of `_run_turn0_decision_preflight` in `src/agentos/deep_execution.py`, evaluate up to eight bound skills (`DM-8`, `noul >= 0.60`) in the existing Turn-0 Decision batch (`0` extra HTTP calls), and append direct `read_file('/skills/main/<name>/SKILL.md')` guidance without mutating `system_prompt`; verify in `tests/test_decision_models.py` (`CEC-04`).

## Workflow follow-up

- Validate `enhance-context-engineering-and-prompt-cache --strict`, complete `openspec-verify-change`, publish `testcases/enhance-context-engineering-and-prompt-cache.md`, sync delta specs into `openspec/specs/`, and archive the change.
