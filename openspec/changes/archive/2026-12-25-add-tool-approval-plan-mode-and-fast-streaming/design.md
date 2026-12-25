# Design

## Context

See `proposal.md` for motivation and scope. `langchain==1.5.2` and `deepagents==0.7.46` ship native `HumanInTheLoopMiddleware(interrupt_on=..., interrupt_mode="batched")`, which raises a single LangGraph `interrupt(HITLRequest)` per turn for gated tool calls and resumes cleanly via `Command(resume={interrupt_id: {"decisions": [...]}})`. Meanwhile, AgentOS already persists Worker-releasing interrupts in `thread_checkpoints.pending_questions` (used for `ask_user`, `watchdog`, MCP OAuth consent, and `rename_thread`) and pushes live `NOTIFY` frames through `WorkspaceEvents`.

## Goals / Non-Goals

**Goals:**
- Deliver `60ms` (`16.6 fps`) live streaming and live tool activity pills without multiplying PostgreSQL session-verification queries or weakening `1008` session revocation.
- Reuse native `HumanInTheLoopMiddleware` (`interrupt_mode="batched"`) for Worker-releasing `approve` / `edit` / `reject` tool review with zero custom tool-wrapping state machines.
- Enforce a hard read-only execution barrier (`execution_mode="plan"`) in `_ScopeToolFilterMiddleware` across main and `general-purpose` scopes, paired with a one-click **Approve & Execute Plan** transition to `execution_mode="act"`.

**Non-Goals:**
- Altering default behavior for existing Agents or submissions (`approval_policy` defaults to `"none"`, `execution_mode` defaults to `"act"`).

## Decisions

1. **`60ms` `TurnLiveBuffer` + `rev_channel`-invalidated `2.0s` positive auth cache + live tool pills**:
   - *Rationale*: Lowering `LIVE_THROTTLE_SECONDS` from `0.15` to `0.06` triples visual smoothness. Caching positive `"ok"` verdicts from `store.session_can_deliver_live_frame` keyed by `(token_digest, ws, task, run, lease)` for `2.0s` inside `WorkspaceEvents`—and clearing the cache immediately whenever `rev_channel` receives a PostgreSQL `NOTIFY` (which fires via DB triggers on session/membership/lease mutations)—eliminates 95%+ of per-frame SQL queries while keeping session revocation immediate. Enhancing `TelemetryToolMiddleware`'s `tool_start` frame with a redacted `detail` preview (`file_path`, `query`, `url`, `subagent_type`) lets `#live-chat-stream` display active and completed tool pills even on tool-only turns before prose begins.
2. **Native `HumanInTheLoopMiddleware` (`batched`) + `POST /api/threads/{thread}/tool-approval`**:
   - *Rationale*: Adding `approval_policy TEXT NOT NULL DEFAULT 'none' CHECK (approval_policy IN ('none', 'external_writes', 'sandbox_and_writes'))` to `versions` lets `build_graph` construct `interrupt_on` (`InterruptOnConfig(allowed_decisions=["approve", "edit", "reject"])`) for matching tool wires and pass it to `create_deep_agent(..., interrupt_on=...)` (plus `HumanInTheLoopMiddleware` on `gp_middleware`). When `result["__interrupt__"]` contains an `action_requests` dict, `deep_execution` serializes a `kind="tool_approval"` entry in `pending_questions` carrying redacted display metadata (`logical_name`, `wire_name`, `args`, `server_name`) and parks the Run (`waiting`), releasing the Worker. `POST /api/threads/{thread}/tool-approval` validates the decisions list against `action_requests`, locks `edited_action["name"]` to the original `wire_name` so edits can never switch tools, validates `args` is a JSON object, and queues a resumption Run with `resume_payload={interrupt_id: {"decisions": normalized_decisions}}` (mirroring `confirm_thread_rename`).
3. **Hard read-only `Plan` barrier (`execution_mode="plan"`) + one-click Act continuation**:
   - *Rationale*: Adding `execution_mode TEXT NOT NULL DEFAULT 'act' CHECK (execution_mode IN ('act', 'plan'))` on `runs` (and `task_work_items`) lets `_ScopeToolFilterMiddleware` restrict `permitted` tools to `{w for w in permitted if read_only_wires.get(w, False) or w in {"write_todos", "ask_user"}}` whenever `execution_mode == "plan"`. Both model-offered schemas and `_check_dispatch` enforce the barrier across main and `general-purpose` scopes, `PreFinishReceiptGuardMiddleware` (`DM-6`) skips side-effect checks on `plan` runs, and `store.thread` exposes `execution_mode` on `execution_log` / `messages` so completed `plan` replies render a localized **Approve & Execute Plan** button.

## Risks / Trade-offs

- **[Risk] Reviewer editing tool JSON arguments could attempt to redirect execution to an unapproved tool** → *Mitigation*: Server-side `approve_thread_tool_calls` pins `edited_action["name"]` to the stored `action_requests[i]["wire_name"]` and rejects non-dict `args` or mismatched decision counts with HTTP 422.
- **[Risk] Stale cached `"ok"` auth verdict after session logout or membership removal** → *Mitigation*: Only `"ok"` verdicts are cached (`2.0s` max TTL), `rev_channel` `pg_notify` clears the cache immediately on commit, and `Store.logout` / membership changes fire `rev_channel` notifications.
