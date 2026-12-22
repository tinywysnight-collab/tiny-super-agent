# Tasks: Slim Model Facade, Lease-Fenced Checkpoint Saver, and Modular Store

Manual end-to-end verification cases live beside this task list in [testcases.md](testcases.md) (`SL-01` through `SL-05`).

## 1. Slim Model Composition and Telemetry (`SL-01`)

- [x] 1.1 Replace `MeteredChatModel(BaseChatModel)` in `src/agentos/deep_model.py` with a plain `@dataclass` `ScopeModel` bundling `AgentOSChatOpenAI` and the 4 model `AgentMiddleware` classes (`create_for_scope`, `for_scope`, `invoke_standalone`, `invoke_router_structured`) while preserving `_OpenAICompatTransport` (`_convert_json_completion_to_sse`). (`SL-01`)
- [x] 1.2 Deduplicate chat trace-span attribute and payload construction in `ModelTelemetryMiddleware` across error, truncated-output, and success turns without altering span schemas or Watchdog accounting. (`SL-01`)
- [x] 1.3 Update `src/agentos/deep_graph.py`, `src/agentos/deep_execution.py`, `src/agentos/runtime.py`, and model/middleware unit tests (`tests/test_deep_meter.py`, `tests/test_media_policy.py`, `tests/test_metering.py`, `tests/test_scoped_instructions.py`, plus comments in `tests/test_observability.py` and `tests/test_thread_files_and_patch.py`) to use `ScopeModel` directly and verify zero `MeteredChatModel` references remain. (`SL-01`)

## 2. Lease-Fenced Checkpoint Saver Without Branch Cloning (`SL-02`, `SL-03`)

- [x] 2.1 Add additive `checkpoint_write_journal` DDL to `src/agentos/schema.sql` and `Store.initialize_schema()` (`GENERATION = 1` unchanged), and write failing tests first covering: (a) atomic `FencedAsyncPostgresSaver.aput` / `aput_writes` lease fencing (`BusinessToolError("superseded")` with zero committed rows on expired/replaced lease), (b) zero `O(N)` row duplication across multi-turn thread execution, (c) rollback of aborted turn and failed `Command(resume=...)` in-place `checkpoint_writes` mutations when resuming a preserved `ask_user` interrupt or sending a new follow-up message versus `POST /api/tasks/{task}/rerun`, and (d) seamless resumption of legacy `{thread_id}:{lease}` checkpoint refs. (`SL-02`, `SL-03`)
- [x] 2.2 Implement `FencedAsyncPostgresSaver(AsyncPostgresSaver)`, `_checkpoint_thread_id`, and `prepare_checkpoint_stream` in `src/agentos/deep_execution.py` (removing `clone_checkpoint_branch`), update journal/checkpoint cleanup in `Store.finish`, and update checkpoint branch assertions in `tests/` so all new and existing checkpoint, subagent, peer-wait, and rerun tests pass. (`SL-02`, `SL-03`)

## 3. Retire SQLite Import and Modularize `Store` (`SL-04`, `SL-05`)

- [x] 3.1 Delete `src/agentos/sqlite_import.py`, remove `import-sqlite` from `src/agentos/main.py` and `Store.import_target`, remove `check-import` / `imported()` from `deploy/minikube/qa.py` and `deploy/minikube/isolated.py`, preserve `origin = 'import'` compatibility in `src/agentos/deployment.py`, update `README.md` and `docs/DATABASE.md`, and add/update CLI and PostgreSQL schema-upgrade tests (`tests/test_postgresql_storage.py`, `tests/test_kubernetes.py`, `tests/test_multi_agent_threads.py`, `tests/test_general_tools_catalog.py`, `tests/test_mcp_connections.py`, `tests/test_plugin_api.py`, `tests/test_retired_demo_tools.py`, `tests/test_shared_store.py`, `tests/test_workspace.py`, `tests/legacy_delegation.py`). (`SL-04`)
- [x] 3.2 Decompose `src/agentos/store.py` into `store_types.py`, `store_bootstrap.py`, `store_auth_agents.py`, `store_threads.py`, `store_submission.py`, `store_execution.py`, and `store_observability.py` composed via `src/agentos/store.py`, preserving all `agentos.store` re-exports, dynamic `TOOL_NAMES` / `password_hash` monkeypatch lookup, and top-down lock ordering. (`SL-05`)

## 4. Full Verification and Casebook Publication (`SL-01`..`SL-05`)

- [x] 4.1 Run `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/`, `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` (`>= 80%`), `uv run pytest tests/acceptance_ui.py`, standalone acceptance suites (`acceptance_general_tools.py`, `acceptance_watchdog.py --smoke`, `acceptance_multi_agent.py`), live `tests/acceptance.py`, `uv build`, and `openspec validate --all --strict`, then record `verification.md` and publish `testcases/slim-model-fenced-saver-and-store-modules.md`. (`SL-01`, `SL-02`, `SL-03`, `SL-04`, `SL-05`)
