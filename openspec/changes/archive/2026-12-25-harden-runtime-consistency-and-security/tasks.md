# Tasks: Harden Runtime Consistency and Security Boundaries

Manual end-to-end verification cases live beside this task list in [testcases.md](testcases.md) (`RCS-01` through `RCS-06`).

## 1. Subagent Crash-Takeover Idempotency and Worker Lease Supervision (`RCS-01`, `RCS-02`)

- [x] 1.1 Anchor `general-purpose` child `generate_image` `tool_effects` keys (`src/agentos/image_generation.py`) and child sandbox `Slot("helper", ...)` operations (`src/agentos/sandbox_tools.py`) to `(parent_turn_id, parent_call_id, ordinal)` via `current_parent_task_call()` with SHA-256 request-digest conflict rejection, validate Gemini `pinned_model` identifiers against URL path injection, and verify unit/integration tests pass for subagent takeover replay and digest conflicts (`RCS-01`).
- [x] 1.2 Add `psycopg.InterfaceError` to `is_transient_db_error()` (`src/agentos/db.py`) and co-supervise `Worker.heartbeat` alongside `Worker.execute(run)` (`src/agentos/runtime.py`) so unexpected heartbeat exit immediately cancels foreground run execution without crashing the Worker loop; verify with targeted Worker heartbeat fault tests (`RCS-02`).

## 2. Checkpoint Watermark, Rerun Continuation, and Shared-Store State Consistency (`RCS-02`)

- [x] 2.1 Select `input_seq` in `Store.finish` (`src/agentos/store_execution.py`), preserve unadvanced continuation metadata (`peer_resume`, `resume_payload`, `question_id`, `answered_interrupt_id`) in `Store.rerun` (`src/agentos/store_submission.py`), and set `resumed_from_run` while clearing stale `interrupt_id` in `Store.confirm_thread_rename` (`src/agentos/store_threads.py`); verify with regression tests covering peer watermark monotonicity, continuation reruns, and rename confirmations (`RCS-02`).
- [x] 2.2 Escape SQL `LIKE` wildcards (`%`, `_`, `\`) and enforce `filter` / `query` matching in `AgentOSPostgresBaseStore` (`src/agentos/shared_store.py`), populate `speaker_agent` on `send_update` progress messages (`src/agentos/context_tools.py`), report `sub:general-purpose` scope metadata on child context/resource tools while keeping `/mcp-tools/main/` and `/skills/main/` VFS mounts intact (`src/agentos/context_tools.py`, `src/agentos/mcp_resources.py`, `src/agentos/deep_execution.py`), and check `channel_threads` membership revocation before MCP OAuth waits on interactive runs (`src/agentos/deep_execution.py`, `src/agentos/mcp_resources.py`); verify unit/integration tests pass (`RCS-02`, `RCS-04`).

## 3. Outbound SSRF, OAuth Discovery, GitHub Pagination, and Archive/Plugin Bounds (`RCS-03`, `RCS-04`)

- [x] 3.1 Enforce public-address validation and `PinnedAsyncTransport(trust_env=False)` on non-loopback HTTPS model endpoints unless allowlisted in `AGENTOS_MODEL_ALLOWED_HOSTS` while preserving explicit loopback relays (`src/agentos/model_connections.py`, `src/agentos/deep_model.py`, `src/agentos/image_generation.py`), and verify `Link: <...>; rel="next"` pagination origins match `github_api()` with `trust_env=False` in `src/agentos/channels.py`; verify SSRF and cross-origin PAT leak regression tests pass (`RCS-03`).
- [x] 3.2 Require exact `/api/mcp/callback` paths without query/fragment suffixes (`src/agentos/mcp_api.py`, `src/agentos/mcp_connections.py`) and forbid public MCP OAuth `.well-known` discovery/token/authorization URLs from targeting loopback or `AGENTOS_MCP_ALLOWED_HOSTS` internal services (`src/agentos/mcp_oauth.py`), stream-cap ZIP decompression in `src/agentos/plugin_api.py` and `src/agentos/skills.py`, and cap plugin subprocess `stdout` at 4 MiB in `src/agentos/worker_plugins.py`; verify tests pass (`RCS-04`, `RCS-05`).

## 4. Redaction Overflow, `MultiFernet` Rotation, Cross-Replica Login Throttling, and Browser Headers (`RCS-05`, `RCS-06`)

- [x] 4.1 Fix `StreamRedactor` `>512`-character whitespace holdback overflow quote tracking and expand `src/agentos/redaction.py` to scrub `AGENTOS_DB` URI passwords, `AGENTOS_MODEL_KEY_FILE` secrets, `Proxy-Authorization`, and URL userinfo up to JSON depth `12`, and upgrade `src/agentos/crypto.py` to comma-separated `MultiFernet` key rotation; verify redaction and key-rotation tests pass (`RCS-05`, `RCS-06`).
- [x] 4.2 Ignore wildcard `FORWARDED_ALLOW_IPS="*"` in deployed mode, add additive `login_throttles` PostgreSQL per-account failed-login coordination across API replicas (`src/agentos/schema.sql`, `src/agentos/store_bootstrap.py`, `src/agentos/store_auth_agents.py`, `src/agentos/api.py`), escape `t(current)` in `src/agentos/static/workspace.js` (refreshing asset hash in `src/agentos/static/index.html`), attach global CSP / anti-framing / `nosniff` response headers in `src/agentos/api.py`, register any new test module in `tests/qa_catalog.py`, and verify `ruff`, `mypy --strict`, `scripts/qa.py smoke`, and affected domain suites pass (`RCS-06`).

## Workflow follow-up

- Record `openspec/changes/harden-runtime-consistency-and-security/verification.md`, publish `testcases/harden-runtime-consistency-and-security.md` (`cmp -s`), and link it in `testcases/README.md` and `tests/qa_catalog.py`.
- Sync delta specs to `openspec/specs/`, validate with `openspec validate --specs --strict`, archive `harden-runtime-consistency-and-security`, and commit cleanly.
