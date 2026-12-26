# Proposal

## Why

A four-angle post-change audit of `2026-12-26-add-eval-framework-and-canary-rollouts` (`c8ad321`) uncovered critical runtime, replay, privacy, and UI defects before deploying to `dev`: Workers spin in a tight `pg_notify` yield loop when unclaimable queued runs exist, recorded mutating tools fail with `tool_outcome_unknown`, sandbox-profiled Agents fail every trial with `channel_access_revoked`, `_chat_fallback_rubric_score` closes the Worker's shared `_ModelRoutingTransport` and skips `anthropic`/`gemini` chat connections, uninvited non-admin members can read harvested private-thread prompts and trial outputs, and editing cases or `0%` drafts in the UI loses fields or fails to promote unchanged drafts. Fixing these defects now guarantees hermetic, multi-protocol, ACL-safe evaluation benchmarks and reliable canary rollouts in production.

## What Changes

- **Worker Eval Queue, Preemption, & Orphan Cleanup**:
  - Yield evaluation runs to live user work only when claimable live runs exist and only between trials (`trials_executed_in_claim >= 1`), returning actual execution progress from `execute_claimed_eval_run` so idle Workers never enter a 0 ms `claim -> yield` `pg_notify` busy-spin loop.
  - Make `_eval_lease_heartbeat` resilient to transient `database_busy` errors and race it against active trial execution and rubric scoring so `POST /api/evals/runs/{id}/cancel` or lease loss aborts in-flight trials immediately.
  - Reap expired orphaned `tasks(is_eval = TRUE)` rows during `claim_eval_run` and `run_observability_housekeeping`, filter `NOT COALESCE(t.is_eval, FALSE)` in monthly partition pruning, and suppress orphaned child OTLP spans and live-trace `pg_notify` frames during `is_eval` trials.
- **Hermetic Replay, Sandbox Profile Compatibility, HITL, & `/memory/` Guards**:
  - Skip `pending_tool_writes` `complete_write` when replaying recorded mutating tools in `tool_mode="recorded"`, enforce argument-matched single-use replay on mutating tools while preserving recorded error codes, and intercept `generate_image`, `list_mcp_resources`, `list_mcp_resource_templates`, `read_mcp_resource`, `read_mcp_binary_resource`, and `execute` in `recorded` mode.
  - Bypass Channel/sandbox `effective_task_members` checks (`channel_access_revoked`) and personal OAuth MCP credentials / workspace image cooldown mutations during `is_eval = TRUE` runs, record HITL `tool_approval` requests in trial `called_tools` (auto-approving virtual file / recorded writes unless `expected_status == "waiting"`), and enforce defense-in-depth `is_eval` write blocks and `sanitize_memory_markdown` across `/memory/`.
- **Thread-ACL Privacy & Secret Redaction Hardening**:
  - Filter harvested cases (`source_task IS NOT NULL` or `source = 'harvested'`) and their trial excerpts by `store._can_access_task_row` for non-admin readers (stripping raw `recorded_tools` for non-admins and excluding personal-OAuth MCP receipts and private messages during shared-thread harvesting).
  - Scrub sensitive URL query parameters (`?key=`, `?api_key=`, `?token=`, `?secret=`, `?sig=`), composite Bearer tokens (`:` / `|`), `"cookies"` dictionaries, `/memory/user/` paths (including encoded/dot-segment variants), and truncated candidate titles across `redaction.py` and `evals.py`.
- **Multi-Protocol Rubric Judge, `pass@k`/`pass^k` Denominators, Canary Attribution, & Bilingual UI**:
  - Replace the hand-rolled OpenAI-only HTTP judge in `_chat_fallback_rubric_score` with non-closing multi-protocol `deep_model._create_protocol_llm` (`openai`, `anthropic`, `gemini`), calibrate `_heuristic_rubric_fallback` without the permissive `0.75` single-hit floor, and compute `pass@k` / `pass^k` across a consistent suite denominator (`len(cases)`).
  - Exclude unbound `pending_routes` and `stage_plan` Router runs from per-version rollout metrics and `_maybe_auto_rollback_canary`, keep live `agents.display_name` unchanged on `0%` draft saves, align `media_policy.check_selection` and `Store.enqueue` across active canaries, preserve `seed_files`/`recorded_tools`/extra `assertions` when editing cases in `#evals`, and allow `#edit/{id}` to promote unchanged drafts cleanly with localized rollout error messages.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `agent-evaluations`: Enforce non-admin thread-ACL filtering and deeper secret/`/memory/user/` scrubbing on harvested cases, hermetic `recorded` replay across mutating business tools, `generate_image`, MCP resources, and sandbox-profiled Agents, claimability-gated Worker preemption with immediate cancellation and orphan reaping, and non-closing multi-protocol (`openai`, `anthropic`, `gemini`) fallback rubric grading with consistent `pass@k` / `pass^k` suite denominators.
- `agent-configuration`: Keep live `agents.display_name` isolated from `0%` draft edits, allow promoting unchanged candidate drafts via `PUT /api/agents/{id}`, exclude unbound Router / `stage_plan` runs from canary auto-rollback statistics, and align attachment media checks across partial and `100%` canaries.
- `interface-localization`: Preserve `seed_files`, `recorded_tools`, and advanced assertions when editing cases in `#evals`, protect `#evals` live refreshes during CJK IME composition, reflect active draft/canary state on `#edit/{id}`, and localize rollout validation error codes in English and Simplified Chinese.

## Impact

- **Backend**: `src/agentos/evals.py`, `src/agentos/eval_api.py`, `src/agentos/runtime.py`, `src/agentos/deep_execution.py`, `src/agentos/deep_graph.py`, `src/agentos/sandbox_journal.py`, `src/agentos/sandbox_tools.py`, `src/agentos/image_generation.py`, `src/agentos/mcp.py`, `src/agentos/mcp_resources.py`, `src/agentos/memory.py`, `src/agentos/redaction.py`, `src/agentos/model_connections.py`, `src/agentos/media_policy.py`, `src/agentos/store_auth_agents.py`, `src/agentos/store_submission.py`, `src/agentos/store_execution.py`, `src/agentos/store_observability.py`, `src/agentos/telemetry.py`, `src/agentos/db.py`.
- **Frontend**: `src/agentos/static/evals.js`, `src/agentos/static/workspace.js`, `src/agentos/static/strings.js`, `src/agentos/static/index.html`.
- **Dependencies**: Zero new third-party dependencies (`pyproject.toml` and `uv.lock` untouched; `SYSTEM_TOOL_NAMES` remains 22 tools).
