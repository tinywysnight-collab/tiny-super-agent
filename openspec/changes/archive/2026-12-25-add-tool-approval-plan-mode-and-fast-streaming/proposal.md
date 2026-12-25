# Proposal

## Why

Live chat streaming currently batches tokens every `150ms` (`6.6 fps`), runs a 5-table SQL permission query on every streamed frame, and hides tool activity inside `#live-chat-stream` whenever a model turn executes tool calls before emitting text; meanwhile, mutating tools lack a configurable pre-execution human approval gate (`Approve` / `Edit JSON` / `Reject`), and users cannot draft a read-only execution plan before running side effects. Raising Real-Time Streaming UX & HITL / Plan Mode from `6.8` to `9.1` closes these gaps using native `HumanInTheLoopMiddleware` and zero-polling `NOTIFY` invalidation.

## What Changes

- Cut live streaming throttle (`LIVE_THROTTLE_SECONDS`) from `150ms` to `60ms` (`16.6 fps`), add a `pg_notify`-invalidated `2.0s` live-frame authorization cache in `WorkspaceEvents` eliminating 95%+ of per-frame SQL checks while preserving immediate revocation, and render live running/completed tool activity pills (`tool_start` / `tool_end` with redacted target summaries) directly inside `#live-chat-stream`.
- Add configurable Agent-version tool approval policies (`approval_policy`: `"none"` default, `"external_writes"`, `"sandbox_and_writes"`) backed by LangChain's native `HumanInTheLoopMiddleware(interrupt_on=..., interrupt_mode="batched")`, Worker-releasing `kind="tool_approval"` checkpoint persistence, `POST /api/threads/{thread}/tool-approval` supporting `approve`, tool-name-locked JSON `edit`, and `reject` decisions, and a localized inline review card in `#thread/<id>`.
- Add per-submission composer `Plan / Act` execution mode (`execution_mode`: `"act"` default | `"plan"`), enforcing a strict read-only tool filter (`read_only` tools + `write_todos` + `ask_user`) across main and `general-purpose` scopes during `Plan` runs and rendering a one-click localized **Approve & Execute Plan** action on completed plan replies to continue in `Act` mode on the same thread checkpoint.

## Capabilities

### New Capabilities

### Modified Capabilities
- `agent-configuration`: Persist and expose configurable per-version `approval_policy` (`none`, `external_writes`, `sandbox_and_writes`, defaulting to `none`) in the Agent API and editor.
- `task-conversations`: Stream live tool activity pills alongside `60ms` answer deltas, pause and resume gated tool batches (`approve`, `edit`, `reject`) via `POST /api/threads/{thread}/tool-approval`, and enforce read-only `execution_mode="plan"` runs with one-click **Approve & Execute Plan** continuation.
- `observability`: Cache positive live-frame session/lease authorization verdicts for up to `2.0s` with immediate `rev_channel` `pg_notify` invalidation so `60ms` multi-Agent streaming scales without per-frame database bottlenecks or delayed revocation.
- `interface-localization`: Localize `approval_policy` settings, inline tool-approval review cards (`Approve`, `Edit arguments`, `Reject`), live tool activity pills, and composer `Plan / Act` + **Approve & Execute Plan** controls in English and Simplified Chinese.

## Impact

- **Backend & schema**: `src/agentos/schema.sql`, `src/agentos/api.py`, `src/agentos/store_types.py`, `src/agentos/store_auth_agents.py`, `src/agentos/store_threads.py`, `src/agentos/store_submission.py`, `src/agentos/store_execution.py`, `src/agentos/telemetry.py`, `src/agentos/workspace_events.py`, `src/agentos/deep_graph.py`, `src/agentos/deep_execution.py`.
- **Frontend**: `src/agentos/static/workspace.js`, `src/agentos/static/strings.js`, `src/agentos/static/workspace.css`, `src/agentos/static/index.html`.
- **Tests & casebooks**: `tests/test_prompt_cache_and_streaming.py`, `tests/test_hitl_and_plan_mode.py`, `testcases/add-tool-approval-plan-mode-and-fast-streaming.md`, `testcases/README.md`, `tests/qa_catalog.py`.
