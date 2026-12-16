# Verification — migrate-to-postgresql

## 2026-12-15 — pass (verified across `agentos_test`, dedicated `agentos` schema on `agentos_dev`, and all external review regressions)

Using change: `migrate-to-postgresql` (override with `openspec-verify-change <other>`).

Verified against the `feat/migrate-to-postgresql` worktree (`.worktrees/migrate-to-postgresql`). The schema is `spec-driven`. All 7 tracked tasks (`1.1`, `1.2`, `2.1`, `2.2`, `3.1`, `3.2`, `4.1`) and all planning artifacts (`proposal.md`, three delta specs, `design.md`, `tasks.md`, and `testcases.md`) are complete. All 5 ADDED requirements in `postgresql-storage` and 3 MODIFIED requirements across `task-conversations` and `model-connections` are implemented, mapped to concrete code locations, and covered across 255 backend pytest tests (`89%` coverage across `src/agentos/`), 72 Playwright browser UI tests (`tests/acceptance_ui.py`), standalone multi-process acceptance suites (`tests/acceptance_mcp_skills.py`, `tests/acceptance_delegation.py`), 45 GitHub Review MCP tests, `ruff check`, strict `mypy`, `uv build`, and strict `openspec validate --all --strict` (12/12 passed). Zero critical issues and zero warnings remain.

### Summary

| Dimension | Status |
| --- | --- |
| Completeness | 7/7 tasks complete, 5 ADDED (`postgresql-storage`) + 3 MODIFIED (`task-conversations`, `model-connections`) requirements verified |
| Correctness | All requirements and scenarios covered across `PGM-01`..`PGM-05` automated equivalents (16 dedicated suites in `tests/test_postgresql_storage.py`, 255 backend tests passing, 72 Playwright UI tests passing, multi-process MCP/delegation suites passing, and live `agentos_dev` cutover into dedicated `agentos` schema verified) |
| Coherence | Design decisions followed (`psycopg 3` connection pooling with session timeout guardrails, dedicated non-`public` `agentos` schema defaulting with `CREATE SCHEMA IF NOT EXISTS` and hard `public`-schema rejection, `Store.initialize_schema()` vs. `Store.initialize()` separation, 12 owned `BIGSERIAL`/sequence columns, durable recovery & metering structures decoupled from partitioned `run_events`, NULL-safe `CASE WHEN ... THEN LEAST(...) END` cache pricing, `DEFAULT`-free UTC monthly `run_events` partitions with commit-gated cache promotion and online `DETACH PARTITION ... CONCURRENTLY`, `FOR UPDATE OF t, r SKIP LOCKED` non-blocking claim, post-lock & pre-commit wall-clock lease fencing, advisory-locked `(ws, author, request_id)` idempotency, stateless `AsyncPostgresSaver` branch cloning, and atomic conflict-detecting `agentos import-sqlite` preserving `'null'::jsonb`, root checkpoint identity, and sequence watermarks) |

### Manual Casebook Execution Record (`PGM-01` through `PGM-05`)

| Case ID | Scope | Verified via | Outcome |
| --- | --- | --- | --- |
| `PGM-01` | PostgreSQL initialization, `.sqlite3` & `public`-schema rejection, Fernet `BYTEA` storage, and `test`/`dev`/`uat` schema isolation | `tests/test_postgresql_storage.py` (`test_dsn_validation_rejects_sqlite_paths_and_guard_blocks_non_test_db`, `test_pool_guardrails_idempotent_schema_and_all_12_owned_sequences`, `test_auto_create_dedicated_non_public_schema_and_env_override`), parallel `tests/acceptance_mcp_skills.py` & `tests/acceptance_delegation.py` (0 leftover `test_%` schemas in `agentos_test`, 0 tables in `public`), and live `agentos_dev` HTTP/Worker readiness on port `5184` (`agentos` schema; external live-provider `tests/acceptance.py` step not run in automated CI per environment-isolation policy) | Pass (live external-provider sub-step noted separately) |
| `PGM-02` | `FOR UPDATE OF t, r SKIP LOCKED` non-blocking claim, post-lock wall-clock Run/Channel lease fencing, quota failover, and deadlock retry | `tests/test_postgresql_storage.py` (`test_schema_vs_seed_separation_two_session_skip_locked_and_late_tool_fencing`, `test_five_worker_concurrent_skip_locked_claims_and_channel_wall_clock_fencing`, `test_external_review_p1_p2_lease_race_checkpoint_integrity_idempotency_and_partition_rollback`), `tests/test_channels.py`, `tests/test_mcp_connections.py`, `tests/test_worker_queue.py` | Pass |
| `PGM-03` | `DEFAULT`-free UTC monthly `run_events` partitioning, commit-gated partition cache, online `DETACH CONCURRENTLY`, and cross-month durable state/metering | `tests/test_postgresql_storage.py` (`test_run_events_partition_routing_online_detach_and_historical_waiting_guard`, `test_null_safe_cache_hit_pricing_and_cross_month_partition_pruned_durability`, `test_external_review_p1_p2_lease_race_checkpoint_integrity_idempotency_and_partition_rollback`) | Pass |
| `PGM-04` | Stateless cross-directory Worker checkpoint resume and failed-node `Rerun` via `AsyncPostgresSaver` | `tests/test_postgresql_storage.py` (`test_out_of_order_parallel_questions_reclaim_and_stateless_cross_dir_worker`), `tests/test_checkpoint_rerun.py`, `tests/test_delegation_runtime.py`, `tests/test_engine_checkpoint.py`, `tests/test_rubric_verification.py` | Pass |
| `PGM-05` | Lossless, conflict-detecting `agentos import-sqlite` migration (secrets, root checkpoints, `'null'::jsonb`, queued reruns, and sequence watermarks) | `tests/test_postgresql_storage.py` (`test_sqlite_import_preflight_secrets_conflicts_active_leases_and_sequence_rollback`, `test_import_rejects_mismatched_wait_checkpoint`, `test_sqlite_import_checkpoints_queued_reruns_and_post_cutover_execution`, `test_code_review_edge_cases_jsonb_null_concurrent_versioning_and_branch_cleanup`, `test_external_review_p1_p2_lease_race_checkpoint_integrity_idempotency_and_partition_rollback`) plus two-pass idempotent real-snapshot import into `agentos_dev` (`agentos` schema: `3` users, `4` agents, `2` tasks, `3` runs, `80` tool calls, `28` model calls, `272` events, `148` checkpoints; `public` schema: `0` tables) | Pass |

### Issues by Priority

- **CRITICAL**: None.
- **WARNING**: None.
- **SUGGESTION**: None.

### Integrated Check Summary

- `openspec validate --all --strict`: 12 passed, 0 failed
- `ruff check src/ tests/`: all checks passed
- `mypy --strict src/`: 0 issues across 29 source files
- `pytest tests/ --ignore=tests/acceptance_ui.py --cov=src/agentos --cov-report=term-missing -q`: 255 passed (`89%` total coverage)
- `pytest tests/acceptance_ui.py -q`: 72 passed
- `python tests/acceptance_mcp_skills.py` & `python tests/acceptance_delegation.py`: passed (`0` leftover schemas in `agentos_test`)
- `uv build --offline`: built `agentos_workspace-0.1.0` sdist and wheel cleanly
- Casebook parity: `cmp -s openspec/changes/archive/2026-12-15-migrate-to-postgresql/testcases.md testcases/migrate-to-postgresql.md` byte-for-byte identical

### Final Assessment

All checks passed. Ready to archive to `openspec/changes/archive/2026-12-15-migrate-to-postgresql/` and cut over `agentos_uat` (`agentos` schema).
