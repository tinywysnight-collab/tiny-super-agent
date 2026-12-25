# Proposal

## Why

AgentOS currently omits Anthropic `cache_control` prompt-caching breakpoints across multi-turn tool loops, runs a 400ms SQL polling loop across 14 tables for WebSocket revision updates (`BUG-08`), hides already-built `150ms` `TurnLiveBuffer` answer deltas inside the collapsed bottom `#turn-trace-inspector` panel instead of streaming live replies in `#messages`, serializes intra-turn `read_only=True` external/MCP tool calls, rebuilds an 8-connection `AsyncConnectionPool` on every Run, and drops trailing tracebacks when sandbox command output exceeds `32 KiB`. Addressing these five bottlenecks delivers massive prompt-cache savings, event-driven push efficiency, real-time main-chat token streaming, intra-turn read parallelism, and preserved tail diagnostics without altering any existing API or UI interaction contract.

## What Changes

- **Anthropic `cache_control` prompt caching (`model-connections`)**:
  - Automatically place up to three `cache_control: {"type": "ephemeral"}` breakpoints on Anthropic Messages payloads—on the last offered tool definition, the system prompt block, and the last non-thinking content block of the stable conversation prefix (`messages[-2]`, right ahead of `BudgetNoticeMiddleware`'s ephemeral tail message)—keeping total breakpoints `<= 4`.
- **Event-driven WebSocket revisions, batched sandbox fingerprinting & single-query live frame checks (`postgresql-storage`, `BUG-08`)**:
  - Add a statement-level PostgreSQL `AFTER INSERT OR UPDATE OR DELETE` `pg_notify` trigger on revision-driving tables so `WorkspaceEvents` wakes immediately on database commits (with a 5-second safety-net fallback and instant initial revision delivery upon WebSocket subscribe) instead of polling every 400ms, batch the N+1 active sandbox-operation lookup in `Store.session_revisions`, and consolidate `Store.session_can_deliver_live_frame` + `observability_fernet_key` into a fast single-query authorization check.
- **Main-chat `#messages` live streaming assistant draft & parallel `read_only=True` intra-turn tools (`task-conversations`)**:
  - Render `TurnLiveBuffer` `content_delta` (and optional collapsible `reasoning_delta`) live inside `#messages` (`#live-chat-stream`) for active main-stage Agent runs while preserving `#turn-trace-inspector` and every existing `#messages article` / `.assistant` / `.run-progress` DOM contract, reconciling cleanly when the persisted message commits.
  - Allow intra-turn `read_only=True` external/MCP business tools to execute concurrently while keeping mutating (`read_only=False`) tools serialized in `tool_calls` order.
- **Shared process-lifetime async checkpointer pool & head+tail `32 KiB` sandbox output truncation (`postgresql-storage`, `sandbox-execution`)**:
  - Reuse a process-lifetime `AsyncConnectionPool` per `(Database, event_loop)` across consecutive runs on a Worker (closing cleanly in `Database.close()`).
  - Switch `sandbox_provider.Output` truncation (`> 32 KiB`) from head-only slicing to head (`12 KiB`) + middle-elision marker + tail (`~20 KiB`) preservation so trailing stack traces and exit summaries survive within the `32 KiB` UTF-8 budget.

## Capabilities

### New Capabilities

<!-- None: performance, caching, and live-streaming enhancements within existing capabilities. -->

### Modified Capabilities

- `model-connections`: Add automatic ephemeral `cache_control` prompt-caching breakpoints on Anthropic tools, system instructions, and stable conversation prefixes.
- `task-conversations`: Stream live `TurnLiveBuffer` assistant answer deltas directly inside `#messages` during active runs and execute intra-turn `read_only=True` external/MCP tools concurrently while keeping mutating tools serialized.
- `postgresql-storage`: Replace 400ms WebSocket SQL revision polling with commit-triggered PostgreSQL `LISTEN/NOTIFY` push wakeups, batched sandbox-operation queries, consolidated live-frame verification, and loop-shared `AsyncConnectionPool` reuse.
- `sandbox-execution`: Preserve both leading context and trailing error/summary lines with an explicit middle-truncation marker when sandbox command output exceeds `32 KiB`.

## Impact

- **Backend**: `src/agentos/deep_model.py`, `src/agentos/deep_graph.py`, `src/agentos/schema.sql`, `src/agentos/sandbox.sql`, `src/agentos/workspace_events.py`, `src/agentos/store_auth_agents.py`, `src/agentos/db.py`, `src/agentos/sandbox_provider.py`.
- **Frontend**: `src/agentos/static/workspace.js`, `src/agentos/static/workspace.css`, `src/agentos/static/strings.js`, and cache-busting `?v=` query hashes in `src/agentos/static/index.html` and `src/agentos/static/workspace.js`.
