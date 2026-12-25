# Prompt caching, event-driven push, and live chat streaming manual acceptance

Use the isolated disposable PostgreSQL schema setup in `testcases/README.md` (`agentos_test` with a fresh `AGENTOS_QA_SCHEMA`, leaving `agentos_dev` and `agentos_uat` untouched) and local stubs (`tests.protocol_stub` and `tests/mcp_fixture.py`).

## Prerequisites and roles

- Accounts: `owner` (`admin=true`) and `teammate` (`admin=false`).
- Services: API on `http://127.0.0.1:5194`, Worker against the same `AGENTOS_DB`, `uv run python -m tests.protocol_stub --host 127.0.0.1 --port 18980`, and `uv run python tests/mcp_fixture.py --port 5190`.

---

## `PCS-01` — Anthropic `cache_control` prompt-caching breakpoints and parallel intra-turn read-only tools

- **Spec scenario**: `model-connections` (*Reuse cached tool, system, and conversation prefix tokens across multi-turn tool calls*) and `task-conversations` (*Watch live assistant answer tokens stream in the thread timeline and run read-only tools in parallel*).
- **Role**: `owner`.
- **Steps**:
  1. Bind an Agent to an Anthropic Messages connection (`http://127.0.0.1:18980/anthropic`) with system instructions and two `read_only=True` MCP/plugin tools plus one mutating `read_only=False` tool.
  2. Dispatch a two-turn task where Turn 1 invokes both `read_only=True` tools simultaneously (each sleeping 100ms in the fixture) and Turn 2 synthesizes the final answer.
  3. Inspect the recorded Turn 2 Anthropic wire payload on `protocol_stub` and the tool execution wall-clock timestamps.
- **Expected results**:
  - Turn 2's Anthropic payload carries `{"type": "ephemeral"}` `cache_control` on `tools[-1]`, `system[-1]`, and the last non-thinking block of `messages[-2]` (`<= 4` total breakpoints), while leaving `BudgetNoticeMiddleware`'s `[Remaining budget: ...]` cue isolated on `messages[-1]`.
  - The two `read_only=True` tools execute concurrently (total wall-clock `< 180ms` rather than `>= 200ms` serial), while mutating `read_only=False` tools serialize in request order.
- **Evidence to record**: Turn 2 wire `cache_control` block locations and overlapping `execute_tool` `started_at`/`ended_at` timestamps.

---

## `PCS-02` — Commit-triggered PostgreSQL push wakeups, consolidated live frame auth, and shared async pool

- **Spec scenario**: `postgresql-storage` (*Deliver cross-process Worker updates via push notification and reuse the Worker async pool*).
- **Role**: `owner` and `teammate`.
- **Steps**:
  1. Open two browser tabs subscribed to `/api/events`, leave the workspace idle for 3 seconds while observing `pg_stat_activity` / query logs, then commit a task state transition from an independent Worker process.
  2. Sign out `teammate` in another tab while an active thread is streaming `TurnLiveBuffer` tokens.
  3. Run two consecutive tasks on the same Worker process and inspect `Database.async_checkpointer_pool()` pool reuse.
- **Expected results**:
  - Both tabs receive their initial revision immediately on WebSocket connect (`< 50ms`) and receive the independent Worker's committed update reactively via PostgreSQL `NOTIFY` without 400ms SQL polling storms.
  - `teammate`'s WebSocket closes immediately with code `1008` upon logout without leaking post-logout live frames.
  - Consecutive runs on the same Worker event loop share a single open `AsyncConnectionPool`, which closes cleanly on Worker/Store shutdown.
- **Evidence to record**: WebSocket initial/push frame latencies, `1008` close code on logout, and identical pool object identity across consecutive runs.

---

## `PCS-03` — Main-chat `#messages` live streaming assistant reply draft

- **Spec scenario**: `task-conversations` (*Watch live assistant answer tokens stream in the thread timeline and run read-only tools in parallel*).
- **Role**: `owner`.
- **Steps**:
  1. Configure `protocol_stub` to stream a multi-chunk assistant reply with reasoning deltas and 200ms inter-chunk delays, submit a task, and watch `#thread/<id>` in English and Simplified Chinese.
- **Expected results**:
  - While the run is `running`, `#messages #live-chat-stream` displays the live streaming assistant draft card (`[data-live-draft-run]`) with incremental answer text and collapsible live thinking directly above `.run-progress`, without inflating `#messages article` or `#messages .assistant` persisted message counts.
  - When the run commits, the live draft clears atomically as the single persisted `<article class="assistant">` message renders.
- **Evidence to record**: Screenshot/DOM snapshot of `#live-chat-stream` mid-stream and final `#messages article.assistant` count (`1`).

---

## `PCS-04` — Head+tail `32 KiB` sandbox output truncation

- **Spec scenario**: `sandbox-execution` (*Capture both command startup header and final traceback from an oversized log*).
- **Role**: `owner`.
- **Steps**:
  1. Execute a sandbox command (or feed `sandbox_provider.Output`) emitting a startup line containing a configured secret, `60 KiB` of intermediate log lines, and a trailing `Traceback: AssertionError: expected 42` footer.
- **Expected results**:
  - `Output.truncated` is `True`, total UTF-8 byte length is `<= 32,768`, the leading startup line appears with the secret redacted (`[REDACTED]`), the middle elision marker (`...[truncated]...`) is present, and the trailing `Traceback: AssertionError: expected 42` footer is preserved intact.
- **Evidence to record**: Returned `truncated` boolean, UTF-8 byte length, redacted head prefix, and preserved tail traceback line.
