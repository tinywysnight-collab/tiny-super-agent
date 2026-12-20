# Proposal

## Why

Threads currently bind a single workspace Agent version (`tasks.agent_id`, `tasks.version`), and `task` subagent delegation runs hidden behind one parent Agent without peer visibility or direct member interaction. Members need a shared "War Room" conversation where multiple specialized Agents can be invited into one thread, scheduled sequentially or in parallel via `@mention`, debate or hand off work within explicit safety bounds, and exchange artifacts through a shared workspace while preserving each Agent's isolated checkpoint, tool grants, and Phase-2 extensibility toward background task boards and peer mailboxes.

## What Changes

- Let authorized members select multiple workspace Agents when creating a task (or `@mention` multiple Agents in Router / `+ New Task` using offset-bound `mention_tokens`) and dynamically invite or remove Agents (`+ Invite Agent`) in any existing thread, pinning each participant's execution version and collision-proof `@handle` in `task_agents` (deferring enrollment on unassigned automatic-routed tasks until Router binds the winning Agent, and reserving `role_in_task` `'lead'` and `'teammate'` for Phase-2 Agent Teams).
- Separate initial task assignment (`route_scope = 'task_assign'`, preserving original candidates and prompt across failed-route retries) from per-run unmentioned thread routing (`route_scope = 'thread_turn'`, re-queuing cleanly without double-billing Router when the selected peer Agent is currently busy or waiting). For multi-`@mention` human submissions (`>= 2` targets), snapshot each explicitly targeted Agent's effective model connection at acceptance, persist one idempotent `mode = 'stage_plan'` anchor Run (attributed to `Router` rather than any Agent), and materialize downstream stages (`request_id = "work:<work_item_id>"`) under `tasks FOR UPDATE` only after all preceding-stage items complete and publish their replies.
- Scope LangGraph checkpoints (`AsyncPostgresSaver`), `thread_checkpoints`, `task_delegate_versions`, `mcp_waits`, `agent_id`-namespaced `pending_tool_writes`, pending interrupts (`ask_user`, Watchdog `pause`, personal MCP OAuth), Channel access-revocation cleanup (including already-`invalidated` orphaned waits after MCP server deletion), and failed-checkpoint reruns per `(task, agent_id)` with full `agentos import-sqlite` compatibility. Enforce a unified, resumption-preserved `snapshot_msg_seq` visibility rule across prompt injection and `search_history` that excludes concurrent same-stage peer outputs and later unexecuted user prompts.
- Mount a collision-free, lease-fenced thread-shared virtual directory (`/shared/` by default, or `/agentos-shared-<suffix>/` on legacy path collision) via Deep Agents `CompositeBackend` and `StoreBackend` over a single-transaction AgentOS PostgreSQL `BaseStore` adapter (`<= 5 MiB` per UTF-8 file, `<= 20 MiB` per thread, tombstone-safe per-file revision CAS, `tool_effects` crash-takeover replay deduplication, and all-or-nothing mixed private + `/shared/` `apply_patch`), requiring zero Kubernetes shared disks (`ReadWriteMany` PVC/NFS).
- Bind a structured main-scope `mention_agent` coordination tool whenever a thread has two or more active Agents (and the executing Agent has non-empty `system_tools`), inheriting `initiating_user` personal MCP boundaries, enforcing `max_hops` (default `3`, configurable via `AGENTOS_TEAM_MAX_HOPS`), and fencing both queued autonomous Runs and in-flight staged handoffs on monotonic `tasks.human_turn_epoch`.
- Update the bilingual (English and Simplified Chinese) workspace UI, live WebSocket trace multiplexer, Execution Log, and Trace Explorer to show thread Agent rosters, offset-bound `@handle` autocomplete, speaker and handoff badges, parallel/sequential stage progress, concurrent live traces, and accurate per-run Agent vs. `Router` (`stage_plan`) attribution.

## Capabilities

### New Capabilities

- `multi-agent-threads` covers thread Agent roster management, offset-bound `@mention` parsing, per-run thread routing with target serialization, acceptance-bound parallel/sequential stage dispatch, per-Agent checkpoints and OAuth/revocation isolation, unified snapshot-bounded context sync, `human_turn_epoch`-fenced `mention_agent` handoffs, and the transactional PostgreSQL `/shared/` workspace.

### Modified Capabilities

- `task-conversations` extends target-scoped supplement prefix merging, work-item-linked per-Agent independent waits/reruns, and execution attribution when multiple Agents share one thread.
- `thread-files` enforces attachment media compatibility across explicitly mentioned or roster-routed thread Agents and permits atomic `apply_patch` and `export_file` on `/shared/`.
- `agent-context` surfaces active thread peers, `/shared/` mount roots, `mention_agent` discovery, remaining autonomous hop budget, and `snapshot_msg_seq`-bounded speaker-attributed thread history search.
- `postgresql-storage` adds `task_agents`, `task_work_items`, scoped `pending_routes`, composite `thread_checkpoints(task, agent_id)` and `task_delegate_versions(task, parent_agent, delegate)`, `sqlite_import.py` composite-key support, LangGraph PostgreSQL `store` bootstrap, and strict earlier-stage-gated concurrent multi-Worker claiming.
- `observability` multiplexes concurrent per-Agent live trace streams inside one open thread without cross-run attempt resets.
- `trace-explorer` attributes each run row in execution comparisons and searches to its executing Agent version while distinguishing `Router`-only `stage_plan` and unbound routing runs.
- `interface-localization` localizes thread Agent roster controls, `@mention` stage statuses, handoff notices, and per-Agent wait/rerun actions in English and Simplified Chinese.

## Impact

Extend `src/agentos/schema.sql`, `db.py`, `store.py`, `sqlite_import.py`, `runtime.py`, `deep_graph.py`, `deep_execution.py`, `apply_patch_tool.py`, `context_tools.py`, `media_policy.py`, `mcp_oauth.py`, `channels.py`, `workspace_events.py`, `trace_explorer.py`, `api.py`, `docs/DATABASE.md`, `README.md`, and `src/agentos/static/` without adding third-party Python dependencies or altering the 17 visible / 6 internal 23-tool Agent configuration catalog.
