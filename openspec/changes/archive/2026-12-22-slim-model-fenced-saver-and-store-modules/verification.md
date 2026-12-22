# Verification report for slim-model-fenced-saver-and-store-modules

2026-12-22 · Post-apply verification · spec-driven

**Pass.** All 8 tasks (`1.1` through `4.1`), both specification deltas (`postgresql-storage` and `kubernetes-deployment`), and all 5 manual end-to-end journeys (`SL-01` through `SL-05`) are verified. The change is ready for commit, archive, and deployment.

| Dimension | Result |
| --- | --- |
| Completeness | All 8 tasks in `tasks.md` are complete. `MeteredChatModel(BaseChatModel)` (`287` lines), `clone_checkpoint_branch`, and `src/agentos/sqlite_import.py` (`2,118` lines) are completely retired, `FencedAsyncPostgresSaver` and `checkpoint_write_journal` are implemented, and `src/agentos/store.py` (`8,976` -> `70` lines) is decomposed into 7 domain modules. |
| Correctness | Every modified and removed requirement across `postgresql-storage` and `kubernetes-deployment` is backed by passing automated and live acceptance checks: `561 passed` unit/integration tests (`87%` coverage), `94 passed` Chrome UI tests, three multi-process acceptance harnesses, and a live `glm-5.4` browser run. |
| Coherence | All design decisions in `design.md` hold: `@dataclass ScopeModel` passes native `AgentOSChatOpenAI(ChatOpenAI)` + composable model `AgentMiddleware` hooks to `create_deep_agent` while preserving `_OpenAICompatTransport`; `FencedAsyncPostgresSaver` fences `aput` and `aput_writes` under `runs FOR SHARE` inside `conn.transaction()` on stable `{thread_id}:{agent_id}` streams with `O(1)` pre-image write rollback and legacy `{thread_id}:{lease}` resumption; and `agentos.store` preserves all public exports, monkeypatch hooks, and canonical lock ordering. |

## Repeated engineering checks

- `uv sync --locked`: Passed.
- `uv run ruff check src/ tests/ deploy/`: Passed (`All checks passed!`, `0` lint issues).
- `uv run mypy --strict src/`: Passed (`Success: no issues found in 55 source files`).
- `git diff --check`: Passed (`0` whitespace or merge-marker issues).
- `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run pytest tests/ --cov=src/agentos --cov-report=term-missing`: **561 passed, 0 failed, 87% total line coverage** (`17,356` statements; `deep_model.py` `93%`, `deep_execution.py` `93%`, `deep_graph.py` `91%`, `store.py` `100%`, `store_auth_agents.py` `96%`, `store_types.py` `95%`, `store_execution.py` `93%`, `store_threads.py` `93%`, `store_submission.py` `92%`, `store_bootstrap.py` `91%`, `store_observability.py` `89%`).
- `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run pytest tests/acceptance_ui.py`: **94 passed, 0 failed** in `167.77s` across desktop and `390x844` mobile Chrome viewports.
- `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python tests/acceptance_general_tools.py`: Passed and dropped disposable schemas.
- `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python tests/acceptance_watchdog.py --smoke`: Passed default active supervision (`enforce`) and dropped disposable schema.
- `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python tests/acceptance_multi_agent.py`: Passed 3-Worker and 1-Worker multi-Agent acceptance (`parallel_overlap_seconds = 0.419`, sequential and parallel `peer_waits`, dual-stream lease takeover) and dropped disposable schema.
- `uv build` and `openspec validate --all --strict`: Built `dist/agentos_workspace-0.1.0.tar.gz` and `dist/agentos_workspace-0.1.0-py3-none-any.whl`; strict OpenSpec validation passed (`22 passed, 0 failed`).

## Requirement review

Source paths below are relative to `src/agentos/` unless prefixed with `tests/`, `deploy/`, `docs/`, or `README.md`.

| Delta capability and requirements | Implementation and test evidence |
| --- | --- |
| [`postgresql-storage`](specs/postgresql-storage/spec.md): Persist workspace and checkpoint state in PostgreSQL; Fence out expired or replaced leases and survive transient lock contention (`FencedAsyncPostgresSaver`, `checkpoint_write_journal`, zero `O(N)` branch cloning, legacy `branch_thread_id` compatibility) | SL-01, SL-02, SL-03, SL-05. `deep_model.py` replaces `MeteredChatModel(BaseChatModel)` with `@dataclass ScopeModel` (`create_for_scope`, `for_scope`, `ainvoke`, `invoke_router_structured`) and `_record_chat_span` while preserving `_OpenAICompatTransport` and `AgentOSChatOpenAI._get_ls_params` (`ls_provider = "agentos"`). `schema.sql` and `store_bootstrap.py` add `checkpoint_write_journal` (`GENERATION = 1`). `deep_execution.py:131-365` implements `_checkpoint_thread_id`, `prepare_checkpoint_stream`, and `FencedAsyncPostgresSaver(AsyncPostgresSaver)` locking `SELECT state, lease, lease_until FROM runs WHERE id = %s FOR SHARE` inside `conn.transaction()`, journaling first pre-images of prior-lease `checkpoint_writes` slots, and re-checking `time.time() < lease_until` before commit. `store_execution.py` rolls back aborted write-journal pre-images on lease loss/failure while preserving shared `{thread_id}:{agent_id}` streams on completion, and `deep_graph.py:432-505` signals `batch_events` only on normal returns or `GraphBubbleUp` so fatal tool aborts never wake sibling writes. `store.py` (`70` lines) composes `store_types.py`, `store_bootstrap.py`, `store_auth_agents.py`, `store_observability.py`, `store_threads.py`, `store_submission.py`, and `store_execution.py`. Verified in `tests/test_checkpoint_rerun.py` (`13 passed`), `tests/test_deep_meter.py` (`8 passed`), `tests/test_multi_agent_threads.py` (`69 passed`), and `tests/test_slim_review_regressions.py` (`49 passed`). |
| [`postgresql-storage`](specs/postgresql-storage/spec.md) & [`kubernetes-deployment`](specs/kubernetes-deployment/spec.md): Retire `agentos import-sqlite` and `src/agentos/sqlite_import.py` while preserving `origin = 'import'` PostgreSQL schema admission | SL-04. `sqlite_import.py` (`2,118` lines) is deleted, `import-sqlite` is removed from `main.py` and `Store.import_target`, and `check-import` / `imported()` are removed from `deploy/minikube/{qa.py,checks.py,isolated.py}` while `deployment.py` continues admitting existing `generation = 1, state = 'ready', origin IN ('init', 'import')` PostgreSQL schemas. Verified in `tests/test_postgresql_storage.py` (`14 passed`, including CLI exit-code `2` verification for `agentos import-sqlite`) and `tests/test_kubernetes.py` (`50 passed`). |

## Casebook outcomes

All cases ran against disposable schemas in `agentos_test` leaving `agentos_dev` and `agentos_uat` untouched (`0` leftover `test_%` schemas confirmed via `pg_namespace`).

| Case | Observations | Limits of the run |
| --- | --- | --- |
| SL-01 | Zero `MeteredChatModel` references remain across `src/` and `tests/`; `ScopeModel` + `AgentOSChatOpenAI` recorded identical `model_calls`, `run_model_requests`, and `trace_spans` (`operation = 'chat'`, `gen_ai.usage.*`, `agentos.timing.*`, `agentos.budget.*`) across router structured selection, main-agent streaming, `general-purpose` subagents, compaction (`ls_provider = 'agentos'`), and rubric grading, while `_OpenAICompatTransport` normalized non-SSE JSON responses cleanly. | Interactive human typing into `testcases/model_fixture.py` was not manually stepped; automated transport and live `glm-5.4` browser runs covered the full HTTP/SSE and middleware stack. |
| SL-02 | Zero `clone_checkpoint_branch` references remain in `src/agentos/`; multi-turn conversations persisted onto a single `{thread_id}:{agent_id}` checkpoint stream without per-lease row duplication; expired-`lease_until` and replaced-`lease` calls to `FencedAsyncPostgresSaver.aput` and `aput_writes` raised `BusinessToolError("superseded")` and committed `0` rows across `checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, and `checkpoint_write_journal`; parallel multi-Agent runs overlapped (`0.419s`) on independent `{thread_id}:{agent_id}` streams without deadlocks. | Verified via `tests/test_checkpoint_rerun.py` and 3-Worker `tests/acceptance_multi_agent.py`. |
| SL-03 | Failed `Command(resume="WrongCity")` attempt rolled back its in-place `__resume__` / `__error__` `checkpoint_writes` slots via `checkpoint_write_journal` so retry delivered `"RightCity"` and purged journal rows to `0` on completion; `POST /api/tasks/{task}/rerun` resumed `failed_checkpoint_ref` (including active `general-purpose` subgraph checkpoints and post-tool fenced `MAT-C19` checkpoints) without repeating settled tools; legacy `{thread_id}:{lease}` checkpoint refs resumed in place without cloning. | Verified via `tests/test_checkpoint_rerun.py`, `tests/test_thread_files_and_patch.py`, and `tests/test_multi_agent_threads.py`. |
| SL-04 | `src/agentos/sqlite_import.py` is absent; `agentos import-sqlite` exited with code `2` (`invalid choice: 'import-sqlite'`); idempotent `Store.initialize_schema()` upgraded pre-existing PostgreSQL rows cleanly while keeping `public` empty; `deployment.admit()` accepted ready schemas with `origin = 'import'`. | Verified via `tests/test_postgresql_storage.py` and `tests/test_kubernetes.py`; live `minikube` Helm upgrade was intentionally deferred pending user approval. |
| SL-05 | `src/agentos/store.py` (`70` lines, `100%` coverage) re-exports the complete `agentos.store` API from 7 cycle-free domain modules (`89%`–`96%` coverage each), passed `mypy --strict src/` (`55` files) and `ruff check`, preserved `monkeypatch.setattr(store, "TOOL_NAMES", ...)` and `password_hash` hooks, and passed all `561` `pytest` tests plus `94` Playwright UI tests. | Verified across full `pytest` and `acceptance_ui.py` suites. |

### Live provider

A fresh disposable PostgreSQL schema (`test_live_sl_88453f5d3285` in `agentos_test`) with a live API (`127.0.0.1:5184`) and Worker configured via `.secrets/zai-key` (`glm-5.4`) passed `uv run python tests/acceptance.py http://127.0.0.1:5184` in Chrome: General Agent completed the live `Reply with the single word READY.` conversation over WebSocket, persisted checkpoints directly on stable stream `6be430f68a2644db9817641e9dec76cc:general` (`0` branch clones, `0` residual `checkpoint_write_journal` rows), and recorded a real `model_calls` receipt (`model = 'glm-5.4'`, `input = 5,469`, `output = 3`). Both processes were stopped cleanly and `DROP SCHEMA test_live_sl_88453f5d3285 CASCADE` was verified.

## Assessment

No critical findings, warnings, or open issues remain. All completeness, correctness, and coherence checks passed.
