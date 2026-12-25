# Design

## Context

See `proposal.md` for motivation. Existing invariants that MUST remain 100% intact:
- `BudgetNoticeMiddleware` (`src/agentos/deep_graph.py:1059-1133`) appends `\n\n[Remaining budget: ...]` ephemerally ONLY onto `request.messages[-1]` (never `system_message` or `messages[:-1]`), which 20+ existing tests verify directly.
- `tests/acceptance_ui.py` asserts exact counts and styles on `#messages article`, `#messages .assistant`, `#messages article time`, `#messages button`, and `#messages .run-progress`.
- `OBS-C3` (`tests/test_observability.py:2202`) requires immediate `1008` closure with zero leaked live trace frames if `store.logout(...)` executes right before `send_live_traces` acquires `send_lock`.

## Goals / Non-Goals

**Goals:**
- Attach deterministic Anthropic `cache_control: {"type": "ephemeral"}` breakpoints on `tools[-1]`, `system`, and `messages[-2]` (`<= 4` total breakpoints, skipping `thinking`/`redacted_thinking` blocks).
- Replace `WorkspaceEvents.poll_commits` `0.4s` busy-polling with statement-level PostgreSQL `pg_notify` triggers (`agentos_rev_<hash>`) on revision-driving tables + immediate initial revision push on subscribe + `5.0s` fallback heartbeat, batch the N+1 `_active_operation_for` query in `Store.session_revisions`, and collapse `Store.session_can_deliver_live_frame` into a single joined SQL query (plus memory-first `observability_fernet_key` lookup).
- Render live `TurnLiveBuffer` `content_delta` / `reasoning_delta` inside `#messages` (`#live-chat-stream` `.live-chat-draft`) without using `<article>`, `.assistant`, or `<button>` tags so zero existing Playwright selectors collide.
- Allow intra-turn `read_only=True` `_business_tool` calls to run in parallel while keeping `read_only=False` calls serialized via `batch_events`.
- Reuse a loop-keyed `AsyncConnectionPool` on `Database` across consecutive runs (closing cleanly in `Database.close()`) and switch `sandbox_provider.Output` to head (`12 KiB`) + marker + tail (`~20 KiB`) truncation within `32,768` UTF-8 bytes.

**Non-Goals:**
- Removing `BudgetNoticeMiddleware`'s tail `[Remaining budget: ...]` cue on `messages[-1]` (preserved because `messages[-2]` is already the prompt-cache prefix boundary).
- Replacing `#turn-trace-inspector` (kept in full alongside the new `#live-chat-stream` main-chat preview).

## Decisions

### Decision 1: Three-Point Anthropic Ephemeral `cache_control` Injection (`deep_model.py`)
- **Choice**: In `AgentOSChatAnthropic._get_request_payload`, count any caller-supplied `cache_control` markers first (`budget_left = max(0, 4 - existing_markers)`). In priority order while `budget_left > 0`:
  1. Tag a shallow copy of `payload["tools"][-1]` with `{"cache_control": {"type": "ephemeral"}}`.
  2. Convert string `payload["system"]` to `[{"type": "text", "text": sys_str, "cache_control": {"type": "ephemeral"}}]` (or tag the last block dict if already a list).
  3. If `len(payload.get("messages", ())) >= 2`, inspect `payload["messages"][-2]`: convert string `content` to a single `text` block with `cache_control`, or copy the last block in `content` whose `type not in ("thinking", "redacted_thinking")` with `cache_control`.
- **Rationale**: `BudgetNoticeMiddleware` mutates only `messages[-1]`, so `tools` + `system` + `messages[:-1]` form an immutable prefix across every step of an Agent tool loop.

### Decision 2: Statement-Level PostgreSQL `NOTIFY` Wakeup + Batched Queries (`schema.sql`, `sandbox.sql`, `workspace_events.py`, `store_auth_agents.py`)
- **Choice**:
  - Define `agentos_notify_workspace_commit()` in `schema.sql` emitting `pg_notify('agentos_rev_' || substr(encode(sha256(current_schema()::bytea), 'hex'), 1, 16), TG_TABLE_NAME)` via `AFTER INSERT OR UPDATE OR DELETE FOR EACH STATEMENT` triggers on `run_events`, `sessions`, `agent_catalog_revisions`, `event_channels`, `channel_threads`, `tasks`, `task_members`, `task_agents`, `plugin_releases`, and sandbox tables (`sandbox_profiles`, `sandbox_workspaces`, `sandbox_assignments`, `sandbox_operations`, `sandbox_revisions`, `sandbox_volumes`).
  - Listen to both `live_notify_channel(schema)` and `rev_notify_channel(schema)` on `WorkspaceEvents.listen_live_traces`'s single dedicated `AsyncConnection`, waking `self._commit_wakeup` immediately on commit notifications (with a `5.0s` timeout fallback for session expiry / file-backed `channel-map.yaml` changes) and pushing an immediate revision snapshot to newly subscribed clients.
  - Batch active `sandbox_operations` lookup across `proj_ids` with `WHERE project = ANY(%s)` in `Store.session_revisions`, and merge `sessions` + `tasks` + `runs` lookup into one query in `Store.session_can_deliver_live_frame`.

### Decision 3: Selector-Safe `#live-chat-stream` in `#messages` (`static/workspace.js`, `static/workspace.css`)
- **Choice**: Emit `<div id="live-chat-stream" class="live-chat-stream">...</div>` right before `runProgress(d)` inside `<section id="messages">` when `inFlight(d.status)`. Render each active main-stage (`stage === "agent"`) run with non-empty `content` or `reasoning` as `<div class="live-chat-draft" data-live-draft-run="...">` (with `<details class="live-chat-reasoning">` for live thinking and `<div class="live-chat-content">` for streaming text), updating `#live-chat-stream` in place inside `refreshLiveTraceDom()` on every `150ms` WebSocket frame.

### Decision 4: Parallel `read_only=True` Business Tools, Loop-Scoped `AsyncConnectionPool`, and Head+Tail `Output`
- **Choice**:
  - In `deep_graph.py`, pass `mutating_business_wires` (excluding tools with `bool(definition.get("read_only")) is True`) to `_business_tool` so only mutating tools wait on `batch_events`, allowing read-only MCP/plugin tools in the same turn to run concurrently.
  - In `db.py`, cache one open `AsyncConnectionPool` per live `asyncio.AbstractEventLoop` on `Database`, closing all cached pools on `Database.close()` (and pruning closed loops automatically).
  - In `sandbox_provider.py`, keep up to `12,288` head bytes and a rolling `20,480`-byte tail deque/buffer once output exceeds `32,768` bytes, joining redacted head + `\n...[truncated]...\n` + redacted tail within `<= 32,768` UTF-8 bytes.

## Risks / Trade-offs

- **[Risk] `Database.close()` called synchronously after an async loop has stopped in `pytest-asyncio`** → Mitigation: Track `(weakref.ref(loop), pool)` entries; if the owning loop is running, schedule/await close safely, and if the loop is stopped or closed, run a short cleanup loop or close underlying connections without raising `RuntimeError`.
- **[Risk] Trigger DDL re-execution idempotency across `Store.initialize()`** → Mitigation: Use `CREATE OR REPLACE FUNCTION` and `DROP TRIGGER IF EXISTS ...; CREATE TRIGGER ...` so repeated `schema.sql` / `sandbox.sql` runs remain 100% idempotent (and `agentos_schema_migrations` automatically detects the updated `ddl_digest`!).
