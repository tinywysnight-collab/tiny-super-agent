# Design

## Context

See `proposal.md` for motivation and scope. AgentOS runs on locked `deepagents 0.7.46`, `langchain 1.5.2`, `langchain-core 1.9.2`, `langchain-openai 1.8.8`, `langgraph 1.2.25`, `langgraph-checkpoint-postgres 3.3.0`, and `mcp 1.30.0`. Across rapid feature iterations, outer runtime layers accumulated custom re-implementations of framework primitives and multi-generation compatibility shims:

- `MeteredChatModel` (`src/agentos/deep_model.py` + `src/agentos/model_stream.py`, 1,568 lines) implements a bespoke OpenAI HTTP/SSE client in `_agenerate` without `_astream`, coupling transport, retry/fallback/cooldowns, media hydration, `RunBudget`, Watchdog slow-call timers, live `pg_notify` streaming, and span/billing persistence into one 800-line loop. Because the built-in `general-purpose` subagent omits a dedicated `model` instance in `build_graph`, concurrent subagents share the parent's mutable `MeteredChatModel(stage="agent")` instance and misattribute subagent usage to `"agent"`.
- Tool wrappers repeat `store.renew` (18 sites), `store.tool_call` (47 sites), and `_locate_owning_ai_id` (4 modules), with 8 error paths ignoring `store.tool_call(...) == False` on superseded leases.
- `build_graph` (`src/agentos/deep_graph.py`) duplicates a ~100-line middleware stack three times (main, `general-purpose`, legacy specialist) behind two 34-parameter functions, eagerly compiles an unreachable `general-purpose` subgraph when `task` is disabled, instantiates a throwaway `FilesystemMiddleware` on every `/verify` build (leaking a 4-thread `ThreadPoolExecutor`), and only disambiguates `tool_call_id` collisions in `OperationDiscovery` *after* summarization has already occurred.
- Following the `peer_waits` merge (`mention_agent(..., wait=true)`), `ChatModel.plan_stages` (`src/agentos/runtime.py`) still mandates that every `@mentioned` handle in a prompt appear in `stages`, causing peers mentioned inside a lead-orchestrated prompt (`@architect draft and ask @security to review`) to execute twice—once inside `architect`'s `mention_agent(wait=true)` barrier and again when `Store.finish` advances to Stage 1.
- Security and fencing audits identified un-scrubbed `os.environ` inheritance and unbounded/networked `pip install` in `worker_plugins.py`, missing SSRF and RFC 8414 validation in `mcp_connections.py`/`mcp_oauth.py`, unthrottled 32 MiB `scrypt` allocations per `/api/login` call, and missing lease/`state = 'pending'` guards on `pending_tool_writes` completion/uncertain updates.

## Goals / Non-Goals

**Goals:**
- Delegate OpenAI-compatible HTTP/SSE transport, token streaming, tool-call assembly, and structured output to `langchain_openai.ChatOpenAI`, keeping only provider-delta overrides (`reasoning_content` and cache-token normalization) in a thin subclass and moving cross-cutting concerns into per-scope `AgentMiddleware` layers.
- Centralize tool lease renewal, error normalization, and receipt persistence in one middleware stack and unify main/subagent graph assembly behind one scope factory without breaking atomic `record_local_tool_effect` transactions or LangGraph `interrupt()` resumptions.
- Harden plugin subprocess isolation, MCP/OAuth SSRF & metadata validation, `/api/login` memory/rate bounds, and `pending_tool_writes` lease/state fencing.
- Upgrade `stage_plan` to structured output with subset-stage planning so lead-orchestrated `mention_agent(wait=true)` workflows never double-run peers.
- Replace 23 granular tool grants, `read_todos`, legacy workspace specialists, and multi-mode Watchdog configuration/replay with 5 capability groups, `general-purpose`-only `task`, and single-mode active Watchdog supervision.

**Non-Goals:**
- Replacing `clone_checkpoint_branch` (`{thread_id}:{agent_id}:{lease}`) with a single-thread lease-fenced `AsyncPostgresSaver` or delegating `/shared/` reads to `PostgresStore` (deferred to the storage/checkpointer change so `PregelLoop` `DeltaChannel` and lazy `cancel_checkpoint` transitions are isolated and verified independently).
- Splitting `src/agentos/store.py` into multiple repository modules or introducing Alembic schema migrations.
- Modifying external OTLP/Prometheus libraries (existing `trace_spans` storage and `/metrics` endpoints remain in place, minus retired Watchdog drift/replay surfaces).

## Decisions

### 1. Thin `AgentOSChatOpenAI(ChatOpenAI)` Subclass + Per-Scope Middleware Pipeline

- **Choice**: Subclass `langchain_openai.ChatOpenAI` (~130 lines) purely for wire compatibility, instantiate a separate model wrapper per scope (`"agent"`, `"sub:general-purpose"`, `"grader"`, `"router"`), and layer four focused `awrap_model_call` middlewares: `ModelTelemetryMiddleware` -> `ModelResilienceMiddleware` (composing `ModelRetryMiddleware`) -> `MediaHydrationMiddleware`.
- **Rationale & Verified Upstream Constraints**:
  1. `ChatOpenAI` must be constructed with `use_responses_api=False` (preventing automatic routing to `/responses`), `max_retries=0` (avoiding `3 × 3 = 9` SDK × middleware retry multiplication), `stream_usage=True` (`ChatOpenAI` defaults `stream_usage` to `False` whenever `base_url` or `http_async_client` is supplied), and explicit `profile={"max_input_tokens": context_window, "image_inputs": False, "pdf_inputs": False, ...}` (non-OpenAI names such as `glm-5.4` resolve `profile=None`, breaking `SummarizationMiddleware` fractional triggers).
  2. Overriding `_convert_chunk_to_generation_chunk`, `_create_chat_result`, and `_get_request_payload` extracts `delta.reasoning_content` / `message.reasoning_content`, echoes `reasoning_content` on assistant tool-call turns in multi-turn history, and normalizes `usage.prompt_cache_hit_tokens` and top-level `usage.cached_tokens` into `usage_metadata.input_token_details["cache_read"]`.
  3. Native `_astream` emits `AIMessageChunk`s directly to LangGraph and callbacks while driving `TurnLiveBuffer` (`StreamRedactor` 512-char lookahead secret redaction) and stall timers (`60s` TTFT, `120s` inter-token progress).
  4. **Why not stock `ModelFallbackMiddleware` or stock `UnsupportedContentMiddleware` media base64?**
     - Stock `ModelFallbackMiddleware` catches every `Exception` (including HTTP 400/401), is non-sticky across turns, ignores PostgreSQL `model_cooldowns`, and silently strips media via `UnsupportedContentMiddleware` instead of failing closed with `media_fallback_incompatible` (or preventing `pdf_text` -> binary `pdf` escalation). `ModelResilienceMiddleware` holds two immutable `AgentOSChatOpenAI` instances (primary and optional fallback), resolves `run_model_bindings` once at construction instead of per turn, enforces `model_cooldowns` and sticky failover on `{"quota", "rate_limit", "timeout", "transport"}`, and handles one-shot HTTP `400`/`422` capability downgrades (`reasoning_effort`, `stream=false`, `pdf -> pdf_text`).
     - Stock `FilesystemMiddleware` base64 `read_file` blocks are committed to PostgreSQL checkpoints by the `tools` node *before* `wrap_model_call` executes, and OpenAI Chat Completions rejects `image_url`/`file` blocks inside `role: "tool"`. Retaining lightweight `_agentos_media_ref` markers in `MeteredFilesystemMiddleware` and hydrating transient `HumanMessage` media / `pypdf` windows inside `MediaHydrationMiddleware` preserves zero-base64 checkpoints and strict Chat Completions compatibility.

### 2. Decoupling `FatalRunError` from `GraphBubbleUp`

- **Choice**: Define `FatalRunError` / `BusinessToolError` as direct `Exception` subclasses (not `GraphBubbleUp`) and explicitly re-raise `FatalRunError` in `ToolErrorMiddleware`'s `aon_error` (returning `None`), `ModelRetryMiddleware`'s `retry_on` (`False`), `ModelResilienceMiddleware`, and rubric evaluation hooks.
- **Rationale**: In `langgraph.pregel._runner`, `_should_stop_others` treats `GraphBubbleUp` as normal `interrupt()` control flow and refuses to cancel sibling parallel futures when `superseded` or `run_deadline` fires. Making `FatalRunError` a standard `Exception` lets `PregelRunner` cancel sibling in-flight tasks immediately and allows `AgentOSCompactMiddleware` to delete its 115-line `_arun_compact` override (relying on upstream `SummarizationToolMiddleware._arun_compact` with a light wrapper that re-raises `FatalRunError`).

### 3. Unified `ToolLifecycleMiddleware` + `build_scope_middleware(ScopeConfig)`

- **Choice**:
  - Introduce `ToolLifecycleMiddleware(awrap_tool_call)` outer to `ToolErrorMiddleware` to handle `store.renew(run)`, owning `AIMessage.id` resolution, `ToolProblem` -> structured JSON `ToolMessage(status="error")` conversion, sanitized `store.tool_call` receipt recording (including `ToolNode` Pydantic schema validation errors), and immediate `FatalRunError("superseded")` abort whenever `store.tool_call` returns `False`.
  - Exempt tools carrying `metadata={"self_receipted": True}` (`send_update`, `sleep`, `export_file`, `mention_agent(wait=false)`, `/shared/` writes) on their atomic `store.record_local_tool_effect` success path, and exempt `GraphBubbleUp` interrupts (`ask_user`, `rename_thread`, `mention_agent(wait=true)`, personal MCP OAuth) until final resolution.
  - Extract `ScopeConfig` and `build_scope_middleware(cfg)` in `deep_graph.py` for `"main"` and `"sub:general-purpose"`. When `"task"` is not granted on the main Agent, skip building `gp_tools`/`gp_middleware` entirely and keep `_ScopeToolFilterMiddleware` to hide `"task"` (since `FilesystemMiddleware` requires `"read_file"` in `tools=` even when disabled, and `HarnessProfile` is a process-global mutable registry unsafe for per-run mutation).
  - Reuse read-only tool callables from a cached static helper for `RubricMiddleware` instead of instantiating `FilesystemMiddleware(backend=StateBackend())` per build; set `human_message_token_limit_before_evict=None` when `"read_file"` is disabled; call `configure_trace_policy(TracePolicy(process_inputs=omit_payload))` at Worker startup; pass `SkillToolResolver` to `OperationDiscovery`; and apply `f"{turn}:{call['id']}"` disambiguation across *all* turns in `OperationDiscovery.awrap_model_call`.
- **Alternatives Considered**: Replacing `rename_thread` with `HumanInTheLoopMiddleware` was rejected because `rename_thread` requires pre-interrupt eligibility checks and synchronous `tasks.title_revision` HTTP 409 CAS mutation inside `POST /api/threads/{thread}/rename-confirmation`.

### 4. Option C Smart `stage_plan` Coordination with `peer_waits`

- **Choice**: Execute both single-Agent `route` and multi-`@mention` `plan_stages` via `AgentOSChatOpenAI.with_structured_output(Schema, method="function_calling")` (`StagePlanOutput(stages: list[list[str]])`), passing recent public thread turn excerpts (`<= 5` turns, bounded length) and per-target `{"id", "handle", "name", "can_mention_peers", "instructions"}`.
- **Subset Validation & Fallback**:
  - `publish_stage_plan` accepts any non-empty 2D list of target Agent IDs with no duplicates where `seen_agents <= set(ordered_agents)`.
  - Prompt instructions direct the planner: (a) group independent parallel requests into one shared stage `[["a", "b"]]`; (b) schedule one-way relays (or leads with `can_mention_peers=False`) as sequential stages `[["a"], ["b"]]`; (c) when a lead Agent with `can_mention_peers=True` is asked to consult other mentioned peers and revise/summarize, emit `[["lead"]]` so the lead orchestrates those peers via `mention_agent(wait=true)` without a duplicate Stage 1 run. Any `planning` `task_work_items` omitted from `clean_stages` transition atomically to `status = 'cancelled', cancel_reason = 'delegated_to_lead'`.
  - If planning fails after normal model retries/fallback or returns an invalid structure, `publish_stage_plan` falls back to a single parallel stage `[ordered_agents]` (`fallback_reason = "parallel_error_fallback"` or `"invalid_stage_plan_fallback"`) instead of serializing independent peers.

### 5. Capability-Group Tool Authorization, Specialist Retirement & Single-Mode Watchdog

- **Five Capability Groups + Four Automatic Core Tools**:
  - Remove `read_todos` (vacuous when `write_todos` is disabled, and `write_todos` already echoes the list) and `web_search(kind="time")` (superseded by offline `current_time`).
  - Map the remaining 22 system tools deterministically:
    - `files_read` -> `["ls", "read_file", "glob", "grep"]`
    - `files_write` -> `["write_file", "edit_file", "delete", "apply_patch", "export_file"]` (selecting `files_write` requires `files_read`; API returns HTTP 422 `files_read_required` if `files_write` is requested without `files_read`, and the UI auto-checks/locks `files_read` while `files_write` is checked)
    - `web` -> `["web_search", "web_fetch"]`
    - `collaboration` -> `["task"]` (and gates `mention_agent` injection in `>= 2`-Agent threads!)
    - `conversation` -> `["ask_user", "current_time", "search_history", "send_update", "rename_thread", "sleep"]`
    - Automatic core runtime tools (enabled whenever `len(capability_groups) >= 1`, disabled only when `capability_groups == []`): `["tool_search", "context_info", "write_todos", "compact_conversation"]`.
  - Immutable `versions.system_tools` continues storing the expanded ordered tool list so runtime tool lookup stays `O(1)`. `GET /api/agents` and `GET /api/tools` expose `capability_groups` (deriving enabled groups from legacy `versions.system_tools` rows on read). `POST /api/agents` and `PUT /api/agents/{id}` accept `capability_groups` (omitted on create = all 5 groups; omitted on update = preserve existing; `[]` = zero system tools; legacy `visible_system_tools` or `read_todos` in `system_tools` returns HTTP 422).
- **Complete Retirement of Legacy Workspace Specialist Runtime**:
  - Delete `SpecialistDefinition`, `specialist_subagent_names`, specialist stack assembly in `deep_graph.py`/`deep_execution.py`, `/skills/sub-<agent_id>/` and `/mcp-tools/sub-<agent_id>/` child mounts, and live runtime queries against `task_delegate_versions` / `version_delegates` / `delegation_*`. `task` runs only `general-purpose`. Historical `messages` and `tool_calls`/`model_calls` rows remain untouched for audit/billing display.
- **Single-Mode Active Watchdog**:
  - Collapse `WatchdogDecideMiddleware` + `WatchdogActMiddleware` into one `WatchdogMiddleware` (`abefore_model`).
  - Default `AGENTOS_WATCHDOG_MODE` to `"enforce"` (accepting `"observe"` only as an operator passive-logging override; invalid values still fail Worker startup). Remove per-Agent `watchdog_mode` from Agent create/edit/detail APIs & UI, remove mixed-mode Worker drift banners, delete `replay_watchdog_from_spans`, `FakeMonotonicClock` (move test clock to `tests/`), and `GET /api/threads/{thread}/runs/{run}/watchdog-replay`.

### 6. Security & Fencing Hardening

- **Plugin Subprocess & Upload Hardening (`worker_plugins.py`, `plugin_api.py`)**:
  - Enforce `MAX_WHEEL_BYTES = 25 * 1024 * 1024` during streaming body read in `POST /api/plugins` (`HTTP 413 wheel_too_large`).
  - Pass scrubbed `env={"PATH": ..., "LC_ALL": "C.UTF-8", "PYTHONNOUSERSITE": "1"}` (zero `AGENTOS_*`, DB, or model variables), `--no-deps --no-index` to `pip install`, wall-clock timeouts (`60s` install, `30s` tool call capped by remaining `RunBudget`), `BoundedSemaphore(4)`, and `RLIMIT_CPU` / `RLIMIT_AS` preexec limits modeled on `src/agentos/pdf_text.py`.
- **MCP & OAuth SSRF + RFC 8414 Validation (`mcp_connections.py`, `mcp_oauth.py`, `web_search.py`)**:
  - Route outbound HTTP clients for MCP discovery/sessions, OAuth metadata/token exchange, and `web_search` (`mcp.ClientSession` + `streamable_http_client`) through `PinnedPublicNetworkBackend` (except when `web_search` uses an operator-configured `AGENTOS_WEB_SEARCH_PROXY`).
  - Reject loopback HTTP (`127.0.0.1`, `[::1]`, `localhost`) when `deployment.deployed()` is true unless the `host:port` (or hostname) appears in operator `AGENTOS_MCP_ALLOWED_HOSTS`.
  - In `mcp_oauth.py`, parse protected-resource and AS metadata through `mcp.shared.auth` (`ProtectedResourceMetadata`, `OAuthMetadata`) and `validate_metadata_issuer`; verify `pinned = srv.get("issuer")` *before* fetching AS metadata; validate `token_endpoint` through `endpoint()` + `PinnedPublicNetworkBackend` for both confidential and public PKCE clients; support `client_secret_basic` and `client_secret_post` via `OAuthContext.prepare_token_auth`; and map all malformed upstream responses to `Problem(502, "mcp_oauth_discovery_invalid")` instead of uncaught 500s.
- **Login `scrypt` Protection (`api.py`, `store.py`)**:
  - Guard `scrypt` verification with an `asyncio.Semaphore(4)` (waiting up to `2.0s` before returning `HTTP 429 login_rate_limited` with `Retry-After`) plus an in-memory bounded LRU sliding-window failure limiter keyed by `(client_ip, username)` and `client_ip` (`HTTP 429 login_rate_limited` after repeated failures within 60s).
- **`pending_tool_writes` Fencing (`pending_writes.py`)**:
  - Acquire `store._lock_and_check_lease(db, run)` inside `complete_write`, `release_write`, and `mark_uncertain`, require `WHERE task = %s AND call_key = %s AND state = 'pending'`, and replace the Python loop in `check_existing_write_across_rerun_chain` with a single `origin_run_id` / `ANY(%s)` lookup.

## Risks / Trade-offs

- **[Third-party OpenAI-compatible gateways omitting streaming usage or rejecting `function_calling`]** → Explicitly pass `stream_usage=True`, normalize `prompt_cache_hit_tokens`/top-level `cached_tokens`, retain `wire_tokens` compaction fallback when `usage_metadata` is `None`, and fall back cleanly to parallel stage dispatch if a Router model rejects tool-calling structured output.
- **[Existing tests and callers sending `system_tools` or `visible_system_tools` or expecting `AGENTOS_WATCHDOG_MODE=observe` default]** → Support `capability_groups` as the canonical Agent configuration contract (allowing `system_tools` only when matching valid capability expansions or migrating fixtures cleanly while rejecting `visible_system_tools` and `read_todos` with 422), and update Watchdog/UI/configuration test suites concurrently so `AGENTOS_WATCHDOG_MODE` defaults to active supervision (`enforce`).
- **[Pre-existing tasks with historical `task_delegate_versions` pins]** → Historical messages, billing receipts, and trace spans remain readable, while active `task` calls on resumed threads expose only `general-purpose`; document draining active legacy specialist runs prior to upgrade.

## Migration Plan

1. Drain active Workers before deploying the upgraded image so any in-flight legacy specialist runs or `observe`-default assumptions settle cleanly.
2. Deploy schema/API/Worker together: no destructive `DROP TABLE` is executed against `version_delegates` or `task_delegate_versions` so `agentos import-sqlite` and historical audit views remain non-destructive, while existing `versions.system_tools` arrays map deterministically onto the 5 `capability_groups` on read.
3. Operators using private internal MCP endpoints in deployed (`AGENTOS_HTTPS=1`) environments add their approved internal `host[:port]` entries to `AGENTOS_MCP_ALLOWED_HOSTS`; operators needing passive Watchdog logging during troubleshooting set `AGENTOS_WATCHDOG_MODE=observe`.
