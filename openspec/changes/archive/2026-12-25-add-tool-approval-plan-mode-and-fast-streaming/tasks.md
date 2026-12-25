# Tasks

Manual end-to-end casebook: [testcases.md](testcases.md) (`SHP-01` through `SHP-05`).

## 1. Fast `60ms` Streaming, Notify-Invalidated Auth Cache, and Live Tool Pills

- [x] 1.1 Lower `LIVE_THROTTLE_SECONDS` to `0.06` (`60ms`) in `src/agentos/telemetry.py`, add a `rev_channel`-invalidated `2.0s` positive live-frame auth cache in `src/agentos/workspace_events.py` (with immediate `rev_channel` notification on `Store.logout`), and enrich `TelemetryToolMiddleware` `tool_start` frames with redacted target `detail` previews in `src/agentos/deep_graph.py`; verify auth cache hit reduction and immediate `1008` revocation in `tests/test_prompt_cache_and_streaming.py` (`SHP-01`).

## 2. Native `HumanInTheLoopMiddleware` Tool Approval (`approve` / `edit` / `reject`)

- [x] 2.1 Add `approval_policy` (`none` default, `external_writes`, `sandbox_and_writes`) to `versions` (`src/agentos/schema.sql`, `src/agentos/store_types.py`, `src/agentos/store_auth_agents.py`, `src/agentos/store_execution.py`, `src/agentos/api.py`), wire native `HumanInTheLoopMiddleware` (`interrupt_on`, `interrupt_mode="batched"`) in `src/agentos/deep_graph.py`, serialize `kind="tool_approval"` interrupts in `src/agentos/deep_execution.py`, and implement `POST /api/threads/{thread}/tool-approval` (`approve`, tool-locked JSON `edit`, `reject`) in `src/agentos/store_threads.py` and `src/agentos/api.py`; verify in `tests/test_hitl_and_plan_mode.py` (`SHP-02`, `SHP-03`).

## 3. Read-Only `Plan / Act` Mode and Bilingual UI Controls

- [x] 3.1 Add `execution_mode` (`act` default, `plan`) to `runs` and `task_work_items` (`src/agentos/schema.sql`, `src/agentos/store_submission.py`, `src/agentos/store_execution.py`, `src/agentos/store_threads.py`, `src/agentos/api.py`), enforce the read-only `Plan` tool barrier (`read_only` tools + `write_todos` + `ask_user`) across main and `general-purpose` scopes in `src/agentos/deep_graph.py`, and verify `Plan` -> `Act` execution in `tests/test_hitl_and_plan_mode.py` (`SHP-04`).
- [x] 3.2 Render live tool activity pills inside `#live-chat-stream`, localized `approval_policy` Agent editor controls, inline tool-approval review cards (`Approve`, `Edit arguments`, `Reject`), composer `Plan / Act` selector, and **Approve & Execute Plan** button across `src/agentos/static/{workspace.js,strings.js,workspace.css,index.html}`; verify bilingual UI contracts and asset hashes in `tests/test_hitl_and_plan_mode.py` (`SHP-05`).

## Workflow follow-up

- Run `uv run python scripts/qa.py full`, publish `testcases/add-tool-approval-plan-mode-and-fast-streaming.md`, sync delta specs into `openspec/specs/`, archive the change, and deploy to `minikube` `dev`.
