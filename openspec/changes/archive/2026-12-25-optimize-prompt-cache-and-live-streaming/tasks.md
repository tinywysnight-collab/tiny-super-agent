# Tasks: Optimize Prompt Cache, Event-Driven Push, Live Chat Streaming, and Execution Throughput

Manual end-to-end verification cases live beside this task list in [testcases.md](testcases.md) (`PCS-01` through `PCS-04`).

## 1. Anthropic Prompt Caching and Intra-Turn Read-Only Tool Parallelism (`PCS-01`)

- [x] 1.1 Attach up to three `cache_control: {"type": "ephemeral"}` prompt-caching breakpoints (`tools[-1]`, `system`, and the last non-thinking content block of `messages[-2]`) in `AgentOSChatAnthropic._get_request_payload` (`src/agentos/deep_model.py`), and allow intra-turn `read_only=True` external/MCP business tools to execute concurrently in `_business_tool` (`src/agentos/deep_graph.py`) while keeping mutating tools serialized; verify `tests/test_prompt_cache_and_streaming.py` and `tests/test_multi_protocol_runtime.py` pass (`PCS-01`).

## 2. Commit-Triggered PostgreSQL Push Revisions, Consolidated Live Frame Auth, and Shared Async Pool (`PCS-02`)

- [x] 2.1 Add statement-level `agentos_notify_workspace_commit()` `pg_notify` triggers across revision-driving tables in `src/agentos/schema.sql` and `src/agentos/sandbox.sql`, wake `WorkspaceEvents.poll_commits` reactively via `LISTEN` with immediate initial connect snapshots (`src/agentos/workspace_events.py`, `BUG-08`), batch active `sandbox_operations` lookups and consolidate `session_can_deliver_live_frame` into a single joined query (`src/agentos/store_auth_agents.py`), and reuse loop-scoped `AsyncConnectionPool` instances in `Database.async_checkpointer_pool` (`src/agentos/db.py`); verify `tests/test_shared_socket.py` and `tests/test_observability.py` pass (`PCS-02`).

## 3. Main-Chat `#messages` Live Streaming Drafts and Head+Tail Sandbox Output Truncation (`PCS-03`, `PCS-04`)

- [x] 3.1 Render live `TurnLiveBuffer` `content_delta` and collapsible `reasoning_delta` previews directly inside `#messages` (`#live-chat-stream` `.live-chat-draft`) in `src/agentos/static/workspace.js`, `src/agentos/static/workspace.css`, and `src/agentos/static/strings.js` (updating `?v=` cache-busting asset digests in `src/agentos/static/index.html` and `src/agentos/static/workspace.js`), and switch `sandbox_provider.Output` (`src/agentos/sandbox_provider.py`) to head+tail truncation with middle elision within `32,768` UTF-8 bytes; verify `ruff`, `mypy --strict`, `tests/test_sandbox.py`, and `scripts/qa.py affected` pass (`PCS-03`, `PCS-04`).

## Workflow follow-up

- Record `openspec/changes/optimize-prompt-cache-and-live-streaming/verification.md`, publish `testcases/optimize-prompt-cache-and-live-streaming.md` (`cmp -s`), and link it in `testcases/README.md` and `tests/qa_catalog.py`.
- Sync delta specs to `openspec/specs/`, validate with `openspec validate --specs --strict`, archive `optimize-prompt-cache-and-live-streaming`, and commit cleanly.
