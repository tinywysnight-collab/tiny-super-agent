# Design

## Context

See `proposal.md` for motivation. The evaluation runner (`src/agentos/evals.py`), API (`src/agentos/eval_api.py`), sticky canary rollout state (`agent_rollouts`), and bilingual UI (`src/agentos/static/evals.js`) landed in `2026-12-26-add-eval-framework-and-canary-rollouts`. No database schema migration is required to resolve the post-rescan defects; all fixes preserve existing Generation-2 tables, `pyproject.toml`, `uv.lock`, and the 22-tool `SYSTEM_TOOL_NAMES` surface.

## Goals / Non-Goals

**Goals:**
- Prevent idle Worker `claim -> yield` spin loops, preempt in-flight trials on cancel/lease loss, and reap crashed `tasks(is_eval = TRUE)` rows without blocking monthly partition pruning.
- Make `tool_mode="recorded"` and `is_eval = TRUE` completely hermetic across mutating business tools, `generate_image`, MCP resource reads, `sandbox_profile`-enabled Agents, `HumanInTheLoopMiddleware`, personal OAuth MCP tokens, model cooldowns, `/memory/`, OTLP child spans, and live-trace notifications.
- Enforce per-case thread-ACL visibility for non-admin readers and extend `redaction.py` / `evals.py` to scrub URL query secrets, composite Bearer tokens, `"cookies"` dictionaries, `/memory/user/` paths, and truncated candidate titles.
- Reuse `deep_model._create_protocol_llm` for non-closing multi-protocol (`openai`, `anthropic`, `gemini`) fallback rubric grading, keep `pass@k` / `pass^k` denominators consistent across A/B variants, isolate canary attribution and `0%` draft `display_name`, align attachment media checks, and fix `#evals` / `#edit/{id}` UI state preservation.

**Non-Goals:**
- Provisioning live OpenSandbox containers for ephemeral `is_eval` runs or adding simulated multi-turn user persona agents (tracked on the future benchmark roadmap).
- Adding third-party evaluation SDKs or database schema columns.

## Decisions

1. **Claimability-gated inter-trial yielding & cancellation racing**:
   - *Decision*: Because `Worker.once()` already calls `store.claim(worker)` immediately before `claim_eval_run(store)`, a newly claimed `eval_run` will execute at least one trial (`trials_executed_in_claim >= 1`) before checking whether to yield back to the queue, and `has_queued_live_user_run(store, worker=worker)` will match `Store.claim` eligibility (excluding runs blocked behind `running`, `awaiting_children`, or `waiting` siblings on the same thread/agent or requiring a sandbox Worker when `worker` is non-capable). `execute_claimed_eval_run` returns `bool` (`trials_executed_in_claim > 0`) to `Worker.once()`.
   - *Cancellation & lease fencing*: `_eval_lease_heartbeat` catches `database_busy(exc)` and retries, sets an `asyncio.Event` on cancel/lease loss, and cancels the foreground trial `asyncio.Task` immediately so neither `worker._run_claimed` nor `score_eval_trial` lingers after cancellation.
   - *Orphan reaping*: `_cleanup_ephemeral_eval_trial_sync` runs inside `run_with_db_retry` (locking `tasks` then `runs` top-down and using indexed `prefix LIKE 'agentos.<ws>.<task_id>.%' ESCAPE '\\'` on `store`), while `claim_eval_run` and `run_observability_housekeeping` reap any `tasks WHERE is_eval = TRUE` older than `EVAL_LEASE_SECONDS` with no unexpired `running` run, and `Database.prune_table_partitions` excludes `t.is_eval`.

2. **Hermetic `recorded` replay & `sandbox_profile` / HITL / `/memory/` isolation**:
   - *Decision*: In `make_business_call` (`deep_execution.py`), a successful `recorded` interception records its receipt and returns `result` directly before `complete_write`, while `build_recorded_tool_interceptor(recorded_tools)` takes `(tool_name, remote_entry, args, *, read_only: bool = True)`: mutating calls require an unused exact `(name, args_canon)` match (`unrecorded_external_write_blocked` when missing/reused, while preserving recorded `status="failed"` error codes). The same `eval_tool_interceptor` check is wired into `invoke_generate_image`, `mcp_resources` (`list_mcp_resources`, `list_mcp_resource_templates`, `read_mcp_resource`, `read_mcp_binary_resource`), and `sandbox_tools.build_execute`.
   - *Sandbox & OAuth safety*: When `bool(run.get("is_eval"))` is `True`, `Project.context` returns `{}`, `Store.finish` skips the Channel/sandbox `can_access_task` / `fence_revoked` check, `image_generation` skips `model_recovery.open_cooldown`, and `mcp.invoke` / `mcp_resources` reject personal-OAuth (`auth not in ("anonymous", "workspace_bearer")`) token resolution with `mcp_personal_auth_blocked_in_eval`.
   - *HITL & `/memory/`*: `_collect_trial_artifacts_sync` merges `thread_checkpoints.pending_questions` (`kind == "tool_approval"`) into `called_tools`; `is_eval` trials bypass interactive `HumanInTheLoopMiddleware` pauses unless `eval_expected_status == "waiting"`; and `consolidate_compacted_memories`, `is_private_single_user_thread`, and `commit_memory_batch_in_tx` enforce explicit `is_eval` blocks while `validate_seed_files` applies `memory.sanitize_memory_markdown` and reserves `/mcp-tools`, `/shared`, `/workspace`, and `/baseline`.

3. **Non-closing multi-protocol rubric judge**:
   - *Decision*: Replace the ad-hoc `httpx.AsyncClient(transport=routed_tr)` OpenAI call in `_chat_fallback_rubric_score` with `deep_model._create_protocol_llm(protocol, http=chat_http, base_url=base_url, api_key=api_key, model_name=model_name, context_window=..., streaming=False)`. `AgentOSChatOpenAI`, `AgentOSChatAnthropic`, and `AgentOSChatGemini` already wrap `chat_http` via non-closing protocol compatibility clients that preserve `_ROUTING_TRANSPORT_CACHE` and `AGENTOS_WEB_DNS_MODE`. `_heuristic_rubric_fallback` computes proportional token coverage without the `0.75` single-keyword floor.

4. **Thread-ACL propagation & redaction**:
   - *Decision*: For non-admin callers (`not user["admin"]`), `get_eval_suite_detail`, `get_eval_run_detail`, and `list_eval_overview` check `store._can_access_task_row` on every case with `source_task IS NOT NULL` (or inside a `source = 'harvested'` suite), failing closed when `source_task` was deleted or uninvited and omitting raw `recorded_tools` from non-admin responses. `redaction.py` scrubs sensitive URL query values, composite Bearer tokens, and `"cookies"` keys, and `evals.py` strips `/memory/user/...` paths across all persisted case and trial fields.

5. **Canary attribution, attachment checks, and UI state preservation**:
   - *Decision*: Exclude `r.mode IN ('channel_ingest', 'stage_plan')` and runs with remaining `pending_routes` rows from rollout counters and `_maybe_auto_rollback_canary`. Keep `agents.display_name` unchanged when `rollout_mode == "draft"` (syncing on `promote` / `rollback`), allow `PUT /api/agents/{id}` with `rollout_mode == "promote"` to promote an unchanged candidate version, and fall back to a media-compatible `stable_version` during `Store.enqueue` if a partial-canary candidate lacks attachment support. On the frontend, preserve `seed_files`, `recorded_tools`, and advanced assertions on `caseDraft` (and preserve omitted `seed_files` / `recorded_tools` on `PUT /api/evals/cases/{id}`), sync `#edit/{id}` release choices with active draft/canary state, guard `#evals` WebSocket redraws during `composing || pending`, and localize rollout error codes.

## Risks / Trade-offs

- **[Risk] Strict `(name, args_canon)` matching in `recorded` mode rejects prompts where an LLM varies optional whitespace in tool arguments** → Canonical JSON serialization (`sort_keys=True`) normalizes key order; read-only tools fall back to an unused same-name entry only when the recorded entry had empty `args` (`{}`), while mutating tools strictly enforce exact argument matching for safety.
- **[Risk] Auto-bypassing HITL approval in `is_eval` runs could mask HITL policy tests** → Only bypass `HumanInTheLoopMiddleware` when `eval_expected_status != "waiting"`, so cases asserting `expected_status: "waiting"` continue testing `tool_approval` interruption and recording gated tool names in `called_tools`.
