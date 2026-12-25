# Design

## Context

See `proposal.md` for motivation and scope. No schema migrations or external dependencies are needed; all eleven defects sit in Python control-plane/Worker middleware and Vanilla JS SPA handlers introduced across `fea8aaa`, `433be43`, and `cd6955d`.

## Goals / Non-Goals

**Goals:**
- Prevent checkpoint corruption or unexpected Plan-to-Act escalation across every continuation boundary (`enqueue`, `tool_approval`, `confirm_rename_thread`, `peer_waits`, `rerun`, `stage_plan`, and `OperationDiscovery`).
- Guarantee message-coordinate and Anthropic block-ordering invariants across `_AgentOSSummarizationMiddleware`, `MediaHydrationMiddleware`, and Turn-0 `DM-8` skill hints.
- Close remaining edge cases in `WorkspaceEvents` live-frame caching/attempt fencing, `redaction.py` diagnostic scrubbing, and `observability.js` / `workspace.js` trace diagnostic UI.

**Non-Goals:**
- Altering PostgreSQL DDL (`execution_mode` columns already exist on `runs` and `task_work_items`).
- Introducing long-term cross-thread memory (planned separately as its own architectural change).

## Decisions

1. **Tool Approval Question Guard & Inherited `execution_mode` Across All Continuations**:
   - In `Store.enqueue()` (`src/agentos/store_submission.py`), reject `matched_pq.get("kind") == "tool_approval"` with `Problem(409, "tool_approval_required")` alongside `rename_thread`, and add localized `"tool_approval_required"` copy in `src/agentos/static/strings.js`.
   - Change `Message.execution_mode` (`src/agentos/api.py`) and `Store.enqueue(..., execution_mode: str | None = None)` so omitted `execution_mode` inherits `paused_run["execution_mode"]` when answering a pending `question` (defaulting to `"act"` for new turns). Propagate `execution_mode` explicitly across `confirm_rename_thread` (`src/agentos/store_threads.py`), `peer_waits._resume` (`src/agentos/peer_waits.py`), `_dispatch_peers` (`src/agentos/store_execution.py`), and waited-batch `Store.rerun` (`src/agentos/store_submission.py`).
   - In `src/agentos/static/workspace.js`, omit `execution_mode` from `answerPendingQuestion()` and inline `ask_user` option chips so question answers inherit the paused Run's mode, and clear `executionModes.delete(p)` when creating a task from `#router` or `#agents/<id>`.

2. **Strict Plan-Mode Barrier in `OperationDiscovery` & Multi-Agent `stage_plan`**:
   - Filter `deferred_mcp` and `/mcp-tools/` `OperationIndex` entries in `configure_agent_scope` / `build_scope_middleware` (`src/agentos/deep_graph.py`) to `read_only` tools whenever `execution_mode == "plan"`.
   - Gate `can_mention_peers` in `Store.claim` and `Store.publish_stage_plan` (`src/agentos/store_execution.py`) on `execution_mode != "plan"` so `stage_plan` never cancels omitted peers as `delegated_to_lead` when `mention_agent` is stripped.

3. **Raw-Coordinate Stage-1 Offloading, Lineage-Scoped `DM-4` Receipts, Anthropic Media Ordering, and Turn-0 `DM-8` Skill Hints**:
   - In `_AgentOSSummarizationMiddleware` (`src/agentos/deep_graph.py`), return `None` when `cutoff <= 0 or cutoff >= len(messages)` so current-turn tool results inside the protected tail are never offloaded; map offloaded `ToolMessage` replacements back onto raw `request.messages` by message ID before calling `super().awrap_model_call(...)` so `_get_effective_messages` never slices an already-compacted array a second time; and pass `read_only_wires` + lineage run IDs into `_acreate_summary` so `[Preserved Working State]` lists only mutating business receipts from the active Run lineage.
   - In `AgentOSChatAnthropic._get_request_payload` (`src/agentos/deep_model.py`), splice `HumanMessage(content=list(extra_user_blocks))` immediately ahead of any trailing `SystemMessage`s so `langchain_anthropic` keeps inline `tool_addition` blocks and `betas` intact.
   - In `graph_input` (`src/agentos/deep_execution.py`), compute `skill_hint_suffix` up front and append it to the trailing `HumanMessage` in the initial `not run["checkpoint_ref"]` branch as well as continuation turns.

4. **Monotonic Live-Frame Fencing, Diagnostic Redaction, and Trace UI Polish**:
   - In `WorkspaceEvents` (`src/agentos/workspace_events.py`), resolve `channels._channel_map_path()` in `_current_channel_map_stamp()`, fence `_latest_run_attempt` updates and `run_end` pops on `attempt_num >= prev_att[0]` while dropping stale lower-attempt frames, and cap `_remember_live_auth_ok` TTL by remaining `session.expires` and `run.lease_until`.
   - In `src/agentos/redaction.py`, change `\b\[endpoint\]` in `_URL_QUERY_RE` to `(?<!\w)\[endpoint\]` and scrub `str` values (in addition to containers) under `_ECHOED_DICT_CONTAINER_KEYS`.
   - In `src/agentos/static/observability.js` (`spanAnomalies`), suppress redundant `HTTP <code> · ` prefixing when `label` already begins with `HTTP <code>` and skip empty badges; in `src/agentos/static/workspace.js`, search `[...allDiagnostics, ...nonInvokeDiagnostics]` with `.findLast()` so `[data-open-failed-trace]` targets the specific leaf `chat`/`execute_tool` span rather than an outer `invoke_agent` wrapper.

## Risks / Trade-offs

- **[Risk] Message ID matching during Stage-1 tool offloading if a synthetic `ToolMessage` lacks an `id`** → Mitigation: LangChain `ToolNode` always stamps `ToolMessage.id` (or `tool_call_id` fallback); match by `id` first and `(tool_call_id, index)` fallback so every offloaded `ToolMessage` maps deterministically onto raw `request.messages`.
- **[Risk] Frontend static asset cache staleness after editing `workspace.js`, `observability.js`, and `strings.js`** → Mitigation: Refresh `?v=<sha256[:12]>` cache-busting query hashes across `workspace.js` and `index.html` and verify via `scripts/qa.py full`.
