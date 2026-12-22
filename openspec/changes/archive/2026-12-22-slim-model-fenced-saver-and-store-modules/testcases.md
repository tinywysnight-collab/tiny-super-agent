# Manual End-to-End Casebook: Slim Model Facade, Lease-Fenced Checkpoint Saver, and Modular Store

These cases validate the `slim-model-fenced-saver-and-store-modules` change against a running AgentOS workspace backed by an isolated disposable schema in `agentos_test` (`AGENTOS_TEST_DB_URL=postgresql:///agentos_test`) without touching `agentos_dev` or `agentos_uat`.

## Shared Isolated Setup

1. Export a disposable non-`public` schema DSN in `agentos_test`:
   ```sh
   export SL_SCHEMA="test_sl_$(python3 -c 'import secrets; print(secrets.token_hex(4))')"
   export AGENTOS_DB="postgresql:///agentos_test?options=-csearch_path%3D${SL_SCHEMA}"
   export AGENTOS_CREDENTIAL_KEY="$(uv run python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
   export AGENTOS_PASSWORD="sl-verify-password"
   ```
2. Initialize the workspace:
   ```sh
   uv run agentos init
   ```
3. When finished with all manual cases, drop only the disposable schema in `agentos_test`:
   ```sh
   psql postgresql:///agentos_test -v ON_ERROR_STOP=1 -c "DROP SCHEMA IF EXISTS ${SL_SCHEMA} CASCADE;"
   ```

---

## SL-01 — Direct `AgentOSChatOpenAI` + `ScopeModel` middleware execution, router structured selection, and JSON-to-SSE gateway compatibility

- **Spec Scenario**: `Claim concurrent work without blocking or deadlocking Workers` (model middleware metering, trace spans, and non-SSE gateway compatibility after `MeteredChatModel` removal)
- **Prerequisites & Role**: Initialized disposable workspace (`owner` admin session), API (`uv run agentos serve --port 5184`) and Worker (`uv run agentos worker`) running against `$AGENTOS_DB`, with a configured OpenAI-compatible model connection (or `tests/acceptance.py` + `tests/test_deep_meter.py`).
- **Concrete Inputs**:
  - Multi-Agent routing prompt: `"Compare the attached architecture options and summarize key trade-offs."`
  - Agent tool-using turn + rubric-verified turn + non-streaming JSON gateway response (`Content-Type: application/json` when request has `"stream": true`).
- **Numbered Actions**:
  1. Confirm `MeteredChatModel` no longer exists in `src/agentos/`:
     ```sh
     ! rg -n "MeteredChatModel" src/agentos/ tests/
     ```
  2. Run the model middleware, JSON-to-SSE transport, media hydration, fallback, and observability suites:
     ```sh
     AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run pytest -q tests/test_deep_meter.py tests/test_metering.py tests/test_media_policy.py tests/test_observability.py
     ```
  3. Against the live API + Worker on `http://127.0.0.1:5184`, submit a multi-turn task (`uv run python tests/acceptance.py http://127.0.0.1:5184`) and inspect `/api/tasks/{task_id}` and `/api/tasks/{task_id}/traces`.
- **Observable Expected Results**:
  - `rg` finds zero occurrences of `MeteredChatModel`.
  - Router selection, main-agent streaming turns, `general-purpose` subagent turns, and rubric grader turns record exact `model_calls`, `run_model_requests`, and `trace_spans` (`operation = 'chat'`, `gen_ai.usage.*`, `agentos.timing.*`, `agentos.budget.*`) with identical schema on both error and success paths.
  - Gateways returning `application/json` for `stream: true` requests transparently normalize into SSE chunks via `_OpenAICompatTransport` without `Content-Encoding` mismatch or missing usage receipts.
- **Evidence to Record**: `pytest` pass count for the four test modules, live task ID, recorded `model_calls` token usage, and `trace_spans` chat span attributes.

---

## SL-02 — `FencedAsyncPostgresSaver` atomic lease fencing and zero-copy multi-turn checkpoint persistence

- **Spec Scenario**: ` postgresql-storage` -> `Fence out expired or replaced leases and survive transient lock contention` & `Claim parallel peer Agent runs concurrently while serializing same-Agent turns`
- **Prerequisites & Role**: Disposable schema `$SL_SCHEMA` in `agentos_test`, `owner` account.
- **Concrete Inputs**:
  - Three sequential turns on one thread (`Turn 1`, `Turn 2`, `Turn 3`) writing a virtual file `/notes.md` in `StateBackend`.
  - Simulated expired/superseded Worker lease (`runs.lease_until` in the past or replaced `runs.lease`) attempting `saver.aput(...)` and `saver.aput_writes(...)`.
- **Numbered Actions**:
  1. Confirm `clone_checkpoint_branch` is completely removed from `src/agentos/`:
     ```sh
     ! rg -n "clone_checkpoint_branch" src/agentos/
     ```
  2. Execute a 3-turn conversation on a single thread and query PostgreSQL `checkpoints`:
     ```sql
     SELECT DISTINCT thread_id FROM checkpoints;
     ```
  3. Attempt `FencedAsyncPostgresSaver.aput` and `FencedAsyncPostgresSaver.aput_writes` under an expired `lease_until` and under a replaced `lease`, then query `checkpoints`, `checkpoint_blobs`, and `checkpoint_writes` for the attempted `checkpoint_id` / `task_id`.
  4. Run a Stage-0 parallel multi-Agent batch (`@agent_a` and `@agent_b`) across two Workers concurrently (`AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python tests/acceptance_multi_agent.py`).
- **Observable Expected Results**:
  - All 3 sequential turns on the thread persist under a single stable `checkpoints.thread_id` (`{thread_id}:{agent_id}`) rather than creating or copying per-lease `{thread_id}:{lease}` copies.
  - Expired or replaced lease calls to `aput` and `aput_writes` raise `BusinessToolError("superseded")` and commit zero rows to `checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, or `checkpoint_write_journal`.
  - Parallel peers `@agent_a` and `@agent_b` checkpoint concurrently on `{thread_id}:agent_a` and `{thread_id}:agent_b` without deadlocking or blocking on `tasks`.
- **Evidence to Record**: `SELECT thread_id, COUNT(*) FROM checkpoints GROUP BY thread_id` across 3 turns, `superseded` rollback test output, and `acceptance_multi_agent.py` summary.

---

## SL-03 — Clean baseline rollback vs. `POST /api/tasks/{task}/rerun` and legacy `branch_thread_id` upgrade resumption

- **Spec Scenario**: `postgresql-storage` -> `Fence out expired or replaced leases and survive transient lock contention` & `Upgrade pre-existing threads and initialize shared store tables in non-public schemas`
- **Prerequisites & Role**: Disposable schema `$SL_SCHEMA` in `agentos_test`, `owner` account.
- **Concrete Inputs**:
  - Case A (`ask_user` answer failure + retry with new answer): Agent pauses on `ask_user("Pick city")`; first answer `"first_city"` fails mid-turn (`model_http_503`); member submits a retry/new answer `"second_city"` (or sends a new follow-up message after an unrerunnable/aborted turn).
  - Case B (`POST /api/tasks/{task}/rerun`): Agent completes tool call `step_1`, fails on the next model turn, and member invokes `POST /api/tasks/{task}/rerun`.
  - Case C (Legacy pre-upgrade `branch_thread_id`): A `waiting` thread whose `thread_checkpoints.checkpoint_ref` points to legacy `branch_thread_id = "{thread_id}:{old_lease}"` receives its answer after upgrade.
- **Numbered Actions**:
  1. Run the checkpoint rerun, write-journal rollback, subagent interrupt, and legacy-stream upgrade tests:
     ```sh
     AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run pytest -q tests/test_checkpoint_rerun.py tests/test_deep_worker.py tests/test_multi_agent_threads.py
     ```
  2. Verify Case A delivers `"second_city"` (not `"first_city"`) to the resumed `interrupt()` and leaves zero orphaned `checkpoint_write_journal` rows after completion.
  3. Verify Case B (`POST /api/tasks/{task}/rerun`) resumes from `failed_checkpoint_ref` (`ainvoke(None)`) with `step_1` executed exactly once.
  4. Verify Case C resumes the legacy `{thread_id}:{old_lease}` stream directly without row cloning or missing-checkpoint errors.
- **Observable Expected Results**:
  - In-place `__resume__` / `__error__` writes from failed Case A are restored to the pre-attempt baseline via `checkpoint_write_journal`, so `"second_city"` is observed by the Agent.
  - Explicit `POST /api/tasks/{task}/rerun` preserves `failed_checkpoint_ref` (including active `general-purpose` subgraph checkpoints) and completes without repeating `step_1`.
  - Pre-upgrade `waiting` threads resume seamlessly under `GENERATION = 1`.
- **Evidence to Record**: Test execution output for Case A/B/C, tool execution count (`1`), and `SELECT COUNT(*) FROM checkpoint_write_journal` (`0` after completion).

---

## SL-04 — Retirement of `agentos import-sqlite` and preservation of historical `origin = 'import'` schema compatibility

- **Spec Scenario**: `postgresql-storage` -> `REMOVED: Import an existing SQLite workspace into PostgreSQL` & `kubernetes-deployment` -> `Reinstall after uninstall`
- **Prerequisites & Role**: Disposable schema `$SL_SCHEMA` in `agentos_test`.
- **Concrete Inputs**:
  - CLI command: `uv run agentos import-sqlite /tmp/nonexistent.sqlite3`
  - Existing PostgreSQL schema containing `agentos_schema_version(generation=1, state='ready', origin='import')` and a seeded `owner` user.
- **Numbered Actions**:
  1. Confirm `src/agentos/sqlite_import.py` is deleted and `uv run agentos import-sqlite /tmp/nonexistent.sqlite3` exits non-zero with `argparse` invalid-choice output (`choose from 'init', 'serve', 'worker'`).
  2. Run `Store.initialize_schema()` twice against an upgraded PostgreSQL schema containing legacy rows (`versions.system_tools IS NULL`, historical specialist records, waiting checkpoints, and an unassigned `pending_routes` row).
  3. Run `deployment.admit(conn)` (and `uv run pytest -q tests/test_kubernetes.py tests/test_postgresql_storage.py`) against a ready schema whose `agentos_schema_version.origin` is `'import'`.
- **Observable Expected Results**:
  - `agentos import-sqlite` is rejected as an unknown CLI subcommand and zero imports of `agentos.sqlite_import` remain anywhere in `src/`, `deploy/`, or `tests/`.
  - `Store.initialize_schema()` upgrades legacy PostgreSQL rows idempotently while keeping `public` empty.
  - `deployment.admit()` accepts existing `generation = 1, state = 'ready', origin = 'import'` schemas without error.
- **Evidence to Record**: CLI exit code (`2`) and stderr message, `test_postgresql_storage.py` and `test_kubernetes.py` pass counts.

---

## SL-05 — Modular `Store` facade compatibility, monkeypatch targets, and canonical lock ordering

- **Spec Scenario**: `postgresql-storage` -> `Persist workspace and checkpoint state in PostgreSQL` & `Claim concurrent work without blocking or deadlocking Workers`
- **Prerequisites & Role**: Disposable schema `$SL_SCHEMA` in `agentos_test`.
- **Concrete Inputs**:
  - Public imports: `from agentos.store import Store, Settings, Problem, Row, uid, salted_password, password_hash, TOOL_NAMES, RESERVED_TOOL_NAMES, WEB_SEARCH, model_history`
  - Monkeypatch overrides: `monkeypatch.setattr(agentos.store, "TOOL_NAMES", ...)` and `monkeypatch.setattr(agentos.store, "password_hash", ...)`
- **Numbered Actions**:
  1. Verify `src/agentos/store.py` composes `Store` from the domain modules (`store_types.py`, `store_bootstrap.py`, `store_auth_agents.py`, `store_threads.py`, `store_submission.py`, `store_execution.py`, `store_observability.py`) and each module passes `uv run mypy --strict src/` and `uv run ruff check src/ tests/`.
  2. Run the full automated unit, concurrency, and Playwright UI suites:
     ```sh
     AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run pytest tests/ --cov=src/agentos --cov-report=term-missing
     AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run pytest tests/acceptance_ui.py
     ```
- **Observable Expected Results**:
  - `ruff check` and `mypy --strict src/` pass with `0` errors.
  - Every existing `from agentos.store import ...` symbol and `monkeypatch.setattr(store, ...)` target resolves and behaves identically, with overall `src/agentos` test coverage `>= 80%` and `0` test failures.
- **Evidence to Record**: Line counts of `src/agentos/store.py` and `src/agentos/store_*.py`, `mypy`/`ruff` status, full `pytest` pass count, and coverage percentage.
