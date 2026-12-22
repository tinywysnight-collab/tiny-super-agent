# Design: Slim Model Facade, Lease-Fenced Checkpoint Saver, and Modular Store

## Context

`refactor-native-deepagent-runtime` moved AgentOS onto `create_deep_agent` (`AgentOSChatOpenAI` + `AgentMiddleware`), native `SubAgentMiddleware`, and capability-grouped tools, and is live in Kubernetes `dev` (Helm Revision 6, `GENERATION = 1`). Three structural cleanups remain:

1. `src/agentos/deep_model.py` (`2,763` lines) still defines `MeteredChatModel(BaseChatModel)` (`287` lines) even though `build_graph` unwraps `.native_model` (`AgentOSChatOpenAI`) and attaches `.scope_middleware` directly to `create_deep_agent` and `AgentOSRubricMiddleware`. `ModelTelemetryMiddleware` also duplicates `record_trace_span` attribute/payload assembly across failed and completed turns.
2. `src/agentos/deep_execution.py` still calls `clone_checkpoint_branch`, copying all rows for a thread/Agent across `checkpoints`, `checkpoint_blobs`, and `checkpoint_writes` onto a new `{thread_id}:{lease}` branch on every turn, while `AsyncPostgresSaver` itself runs in `autocommit=True` pipeline mode without checking `runs.lease` inside `aput` / `aput_writes`.
3. `src/agentos/sqlite_import.py` (`2,118` lines) is obsolete after PostgreSQL cutover, and `src/agentos/store.py` (`8,976` lines) concentrates six distinct persistence domains in one file.

## Goals / Non-Goals

**Goals:**
- Replace `MeteredChatModel(BaseChatModel)` with a lightweight plain `@dataclass` `ScopeModel` bundling `AgentOSChatOpenAI` and its 4 `AgentMiddleware` instances while preserving `_OpenAICompatTransport` (`_convert_json_completion_to_sse`) for non-SSE JSON completion gateways and deterministic `MockTransport` fixtures.
- Deduplicate chat trace-span construction in `ModelTelemetryMiddleware` with zero change to span attributes, payloads, OTLP exports, or Watchdog evaluation.
- Subclass `AsyncPostgresSaver` as `FencedAsyncPostgresSaver` so every `aput` and `aput_writes` runs inside an explicit `conn.transaction()`, locks `runs` (`FOR SHARE`) to verify active non-expired lease ownership post-lock and pre-commit, and persists onto a stable per-Agent stream (`{thread_id}:{agent_id}`) with `O(1)` undo-journal rollback of aborted attempts instead of `O(N)` per-lease branch cloning.
- Maintain `GENERATION = 1` PostgreSQL schema compatibility so rolling upgrades and rollbacks in Kubernetes (`agentos_dev`) continue resuming pre-existing `waiting` threads without migration downtime.
- Retire `src/agentos/sqlite_import.py` and `agentos import-sqlite` while keeping `deployment.admit()` compatible with existing schemas marked `origin = 'import'`.
- Decompose `src/agentos/store.py` into focused domain mixin/helper modules while keeping all `agentos.store` public imports, monkeypatch attributes (`TOOL_NAMES`, `password_hash`, instance methods), and lock-ordering invariants intact.

**Non-Goals:**
- Changing user-visible HTTP API endpoints, UI layouts, Agent tool semantics, or bumping `deployment.GENERATION`.
- Removing `_OpenAICompatTransport` or `AgentOSChatOpenAI`'s `reasoning_content` echo, cache-token normalization, or stream stall timers.

## Decisions

### 1. Replace `MeteredChatModel(BaseChatModel)` with `@dataclass ScopeModel`

- **Decision**: Define `@dataclass ScopeModel` in `src/agentos/deep_model.py` holding `model: AgentOSChatOpenAI`, `middleware: tuple[AgentMiddleware[Any, Any, Any], ...]`, `store: Store`, `run: Row`, `budget: RunBudget`, `stage: str`, and `resilience: ModelResilienceMiddleware`, exposing:
  - `ScopeModel.create(...)` / `await ScopeModel.create_for_scope(...)` and `for_scope(stage, fallback_stage=...)` (sharing preloaded fallback endpoint resolution).
  - `await invoke_standalone(messages, **model_settings) -> AIMessage` and `await invoke_router_structured(messages, schema=..., evaluator=...) -> Any` delegating directly to `_run_model_middleware_pipeline` for calls outside `create_deep_agent` (`ChatModel.route` and `ChatModel.plan_stages` in `src/agentos/runtime.py`, plus direct middleware unit tests).
- **Rationale**: `build_graph` accepts `BaseChatModel | ScopeModel` (unwrapping `ScopeModel.model` and `ScopeModel.middleware`, while still supporting plain `BaseChatModel` test doubles). This deletes `BaseChatModel` subclass plumbing (`bind_tools`, `_generate`, `_agenerate`, `_get_ls_params`, `_llm_type`, Pydantic `PrivateAttr` fields) without changing how `create_deep_agent` or `AgentOSRubricMiddleware` executes `AgentOSChatOpenAI`.
- **Telemetry deduplication**: Consolidate `ModelTelemetryMiddleware`'s duplicate `record_trace_span` dictionary construction into one shared `_record_chat_span(...)` helper used by `_record_failed_turn` and the normal completion path.

### 2. `FencedAsyncPostgresSaver` on Stable `{thread_id}:{agent_id}` Streams with Pre-Image Write Journaling

- **Why naive shared-`thread_id` overwrite is unsafe**:
  1. Passing `configurable["checkpoint_id"]` into `graph.ainvoke(None, config)` or `graph.aget_state(config)` sets `live=False` and `is_time_traveling=True` in LangGraph `Pregel`, causing already-finished tasks in a rerun superstep to re-execute instead of reusing `pending_writes`. Resuming and rerunning MUST therefore address `{ "configurable": { "thread_id": stream_tid } }` with the target checkpoint positioned at the head of `stream_tid`.
  2. During an active subgraph call (`checkpoint_ns != ''`), subgraph checkpoints carry UUIDv6 `checkpoint_id > root_checkpoint_id` with `metadata.parents[''] == root_checkpoint_id`.
  3. When Lease `L2` executes `Command(resume=...)` on an interrupted checkpoint created by Lease `L1`, LangGraph `aput_writes` mutates `checkpoint_writes` (`__resume__`, `__error__`, or `NULL_TASK_ID` delta-input slots) **in place** on `L1`'s `checkpoint_id` before producing a new checkpoint. If `L2` subsequently fails and a later run `L3` retries `L1`'s preserved `ask_user` interrupt (or starts a new turn from `L1`'s baseline), `L2`'s in-place `__resume__` write would replay stale input unless rolled back.
  4. `AsyncPostgresSaver._cursor(pipeline=True)` uses `conn.pipeline()` without `conn.transaction()` on `autocommit=True` pools when libpq pipeline mode is supported, which does not provide multi-statement rollback on a mid-flush lease failure.
- **Decision**:
  1. **Stable stream resolution (`_checkpoint_thread_id(run)`)**:
     - If `run["checkpoint_ref"]` carries an existing `branch_thread_id` (either `{thread_id}:{agent_id}`, a pre-upgrade `{thread_id}:{old_lease}` stream in `agentos_dev`, or a `{thread_id}:{agent_id}:cancel:{lease}` quiescent stream), reuse that exact `branch_thread_id` with zero copying.
     - Otherwise use `{thread_id}:{agent_id}` (defaulting `agent_id` to `"general"` when unset). Every turn on a thread therefore stays on one stream for its lifetime with zero `clone_checkpoint_branch` table copies.
  2. **Transactional lease fencing in `FencedAsyncPostgresSaver(AsyncPostgresSaver)`**:
     - Override `aput` and `aput_writes` to acquire a pooled async connection under `async with conn.transaction():` and first execute:
       `SELECT state, lease, lease_until FROM runs WHERE id = %s FOR SHARE`
       verifying `state == 'running'`, `lease == expected_lease`, and `float(lease_until) > time.time()` both post-lock and immediately before transaction commit (raising `BusinessToolError("superseded")` to abort and roll back on mismatch/expiry).
     - Locking `runs FOR SHARE` (without locking `tasks FOR UPDATE`) obeys the canonical `runs -> checkpoints*` lock order, prevents deadlocks with `Store.renew` (`tasks -> runs`), and allows parallel multi-Agent peers on the same `task` to checkpoint concurrently without serializing on `tasks`.
     - Stamp `metadata = {**metadata, "agentos_lease": expected_lease, "agentos_run_id": run_id}` on every `aput` checkpoint and track `(checkpoint_ns, checkpoint["id"])` in `saver._own_checkpoint_ids`.
  3. **Additive `checkpoint_write_journal` undo log for pre-existing checkpoints**:
     - Add `CREATE TABLE IF NOT EXISTS checkpoint_write_journal (...)` in `schema.sql` (`GENERATION = 1` unchanged).
     - Whenever `FencedAsyncPostgresSaver.aput_writes` targets a `(checkpoint_ns, checkpoint_id)` not created by the current lease (`(checkpoint_ns, checkpoint_id) not in self._own_checkpoint_ids`), capture the first pre-image of each target `(task_id, idx)` row from `checkpoint_writes` into `checkpoint_write_journal ... ON CONFLICT DO NOTHING` (`existed = TRUE` with prior `(channel, type, blob, task_path)` or `existed = FALSE` when absent) inside the same transaction before applying the write.
  4. **`O(1)` stream preparation (`prepare_checkpoint_stream(store, run)`)**:
     - Before running the graph on `stream_tid`:
       - If `run["checkpoint_ref"]` is `None`: delete any uncommitted rows for `stream_tid` across `checkpoint_write_journal`, `checkpoint_writes`, `checkpoint_blobs`, and `checkpoints` (cleaning up any crashed Turn-1 Attempt-1 leftovers).
       - If `run["checkpoint_ref"]` specifies `(target_cp_id, target_lease)`:
         - Identify any uncommitted/aborted leases on `stream_tid` that wrote after `(target_cp_id, target_lease)` (root checkpoints with `checkpoint_id > target_cp_id`, subgraph checkpoints whose root parent `> target_cp_id` or whose root parent `== target_cp_id` with `agentos_lease != target_lease`, and `checkpoint_write_journal` rows with `lease != target_lease` on checkpoints not belonging to kept leases).
         - Restore `checkpoint_writes` pre-images from `checkpoint_write_journal` (deleting `existed = FALSE` rows and restoring `existed = TRUE` rows), delete those journal entries, and delete the aborted checkpoints and their writes. On normal turns (`99.9%` of cases), zero uncommitted rows exist so `prepare_checkpoint_stream` performs zero mutations.
     - On `Store.finish` committing a new baseline `checkpoint_ref` on `stream_tid`, clear `checkpoint_write_journal` entries for `stream_tid` up to the committed lease, while preserving `cancel_checkpoint` as a single 1-row quiescent `empty_checkpoint()` on `{thread_id}:{agent_id}:cancel:{lease}` when a run parks on `peer_wait` or `agent_handoff`.

### 3. Complete `sqlite_import.py` Retirement and `store.py` Domain Decomposition

- **Retiring `sqlite_import.py`**:
  - Delete `src/agentos/sqlite_import.py`, remove `import-sqlite` from `src/agentos/main.py` and `Store.import_target`, remove `check-import` / `imported()` from `deploy/minikube/{qa.py,isolated.py}`, and remove SQLite-import-only tests while converting schema-upgrade / legacy-row tests (`test_multi_agent_threads.py`, `test_general_tools_catalog.py`, `test_mcp_connections.py`, `test_plugin_api.py`, `test_retired_demo_tools.py`, `test_shared_store.py`, `test_workspace.py`, `legacy_delegation.py`) to seed legacy PostgreSQL rows directly via `Store.initialize_schema()`.
  - Keep `marker["origin"] in ("bootstrap", "import")` in `src/agentos/deployment.py:admit` so previously imported databases (`agentos_uat`) continue passing deployment admission checks.
- **Decomposing `src/agentos/store.py`**:
  - Extract cohesive modules under `src/agentos/`:
    - `store_types.py`: `Row`, `Settings`, `Problem`, `LoginRateLimiter`, `_ExpiredRunLeaseError`, constants (`WEB_SEARCH`, `RESERVED_TOOL_NAMES`, `TOOL_NAMES`), and stateless helpers (`uid`, `mcp_execution_member`, `password_hash`, `salted_password`, `one`, `_as_json_text`, `_table_exists_in_current_schema`, `_load_message_attachments_map`, `model_history`, `route_state`, `validate_stage_plan_stages`, `parse_verify_directive`, `agent_catalog_changed`).
    - `store_bootstrap.py`: `_StoreBootstrapMixin` (`initialize_schema`, `initialize`, `_initialize_schema_locked`, `_backfill_multi_agent_upgrade`, `_seed_workspace_locked`).
    - `store_auth_agents.py`: `_StoreAuthAgentsMixin` (access checks, members, invites, sessions, login/logout/locale, Agent CRUD). Look up `TOOL_NAMES` and `password_hash` via `agentos.store` at call time so `monkeypatch.setattr(agentos.store, ...)` continues working identically.
    - `store_threads.py`: `_StoreThreadsMixin` (thread roster, sleep wake checks, rename confirmation, active pending questions, task status recomputation, `tasks`, `thread`).
    - `store_submission.py`: `_StoreSubmissionMixin` (`enqueue`, `enqueue_channel_run`, `promote_next_deferred_channel_event`, `rerun`, `_rerun_blocked_by_writes`, `_is_retired_pr_approval`, `task_is_idle`).
    - `store_execution.py`: `_StoreExecutionMixin` (`claim`, `_start`, `_load_peer_public_updates`, `media_candidates`, `bind_route`, `_dispatch_peers`, `_materialize_work_item_run`, `publish_stage_plan`, `_lock_and_check_lease`, `_holds_lease`, `renew`, `_save_checkpoint`, `_clear_consumed_mcp_interrupt`, `finish`, checkpoint pruning helpers, `_publish_outcome`, live supplements).
    - `store_observability.py`: `_StoreObservabilityMixin` (`observability_fernet_key`, `notify_live_trace`, `thread_traces`, `_receipt_steps`, `update_watchdog_summary`, `record_trace_span`, `trace`, `model_call`, `saved_tool_result`, `record_local_tool_effect`, `tool_call`, receipt queries, `workspace_usage`, Worker heartbeats, `run_observability_housekeeping`).
    - `store.py`: Slim composition facade defining `Store` and re-exporting all symbols previously importable from `agentos.store`.

## Risks / Trade-offs

- **[Risk] Module-level monkeypatching in existing tests breaks after splitting `store.py`** -> **Mitigation**: Keep `TOOL_NAMES` and `password_hash` re-exported on `agentos.store` and resolve them through the `agentos.store` module namespace inside `_StoreAuthAgentsMixin` and `_StoreBootstrapMixin`.
- **[Risk] Pre-existing `waiting` threads in `agentos_dev` use legacy `{thread_id}:{old_lease}` `branch_thread_id` values** -> **Mitigation**: `_checkpoint_thread_id(run)` preserves any existing `checkpoint_ref["branch_thread_id"]` directly without copying rows, so in-flight `waiting` threads in `agentos_dev` resume seamlessly after rollout.
- **[Risk] `checkpoint_write_journal` grows on long-lived threads** -> **Mitigation**: `Store.finish` deletes committed/obsolete `checkpoint_write_journal` rows for `stream_tid` upon checkpoint advancement, keeping journal rows bounded to active or unrecovered attempts only.
