# AgentOS PostgreSQL Database Architecture

This document defines the persistence architecture, schema design, declarative partitioning lifecycle, concurrency fencing, deadlock prevention invariants, three-tier environment topology, and legacy SQLite migration procedure for AgentOS.

## 1. Driver Stack and Connection Pooling

AgentOS uses **PostgreSQL 16+** as its sole operational and graph-checkpoint persistence engine:

- **Operational SQL (`src/agentos/db.py`, `src/agentos/schema.sql`)**: `psycopg[binary,pool]>=3.2` (`ConnectionPool` with `row_factory=dict_row`).
- **LangGraph Checkpoints (`src/agentos/deep_execution.py`)**: `langgraph-checkpoint-postgres>=3.0` (`AsyncPostgresSaver` over `AsyncConnectionPool` configured with `autocommit=True`, `prepare_threshold=None`, and `row_factory=dict_row`).
- **Session Guardrails**: Every pooled connection executes:
  ```sql
  SET TIME ZONE 'UTC';
  SET lock_timeout = '5s';
  SET statement_timeout = '60s';
  SET idle_in_transaction_session_timeout = '30s';
  ```
- **Pool Sizing**: Configurable via `AGENTOS_DB_POOL_MAX` (default `12` per process), preventing connection exhaustion across concurrent FastAPI servers and stateless Worker replicas.
- **Fail-Fast DSN & Non-`public` Schema Enforcement**: `AGENTOS_DB` MUST be a valid PostgreSQL URI (`postgresql://...` or `postgres://...`; legacy `.sqlite3` file paths fail fast at startup). When `AGENTOS_DB` does not carry an explicit `-csearch_path=<schema>`, AgentOS defaults to dedicated schema **`agentos`** (or `AGENTOS_DB_SCHEMA`, without `,public` fallback), auto-creates that schema (`CREATE SCHEMA IF NOT EXISTS`) during schema bootstrap, and hard-rejects any configuration or session targeting PostgreSQL's `public` schema.

## 2. Three-Tier Environment Topology (`test` / `dev` / `uat`)

Automated tests, development checks, and post-archive runtime validation are strictly isolated across three separate databases, and **none** of the environments ever store tables in `public`:

| Environment | Database Name | Schema | Environment Variable | Purpose & Lifecycle |
| :--- | :--- | :--- | :--- | :--- |
| **Test** | `agentos_test` | `test_<12hex>` | `AGENTOS_TEST_DB_URL` | Automated `pytest` and standalone multi-process acceptance suites (`tests/acceptance_mcp_skills.py`, `tests/acceptance_delegation.py`, `tests/acceptance_tool_wheels.py`, `tests/acceptance_retry.py`). Each test or script creates a disposable schema `test_<12hex>` via `?options=-csearch_path=test_<12hex>` (no `,public`) and runs `DROP SCHEMA IF EXISTS ... CASCADE` on teardown. |
| **Dev** | `agentos_dev` | `agentos` | `AGENTOS_DB` | Active feature development, UI verification, and pre-archive live acceptance (`tests/acceptance.py`). Database default `search_path` is set to `agentos` (`ALTER DATABASE agentos_dev SET search_path TO agentos;`); `public` stays empty. |
| **UAT** | `agentos_uat` | `agentos` | `AGENTOS_DB` | Post-archive stable runtime validation populated via one-way `agentos import-sqlite` cutover into dedicated schema `agentos` (`ALTER DATABASE agentos_uat SET search_path TO agentos;`); `public` stays empty. |

**Destructive Reset Safety Guard**: Before executing any `CREATE SCHEMA` or `DROP SCHEMA`, `assert_test_database_dsn()` parses `dbname` from the target DSN and aborts immediately with `RuntimeError` unless `dbname == 'agentos_test'` or `dbname.endswith('_test')`. **Never** run `dropdb` against `agentos_dev`, `agentos_test`, or `agentos_uat`.

## 3. Schema vs. Seed Separation and Owned Sequences

The optional `channel_threads.github_state` and `github_updated_at` store the observed lifecycle and its source timestamp. They are independent of `tasks.status`. A non-null `github_refresh_after` makes a linked PR or issue eligible for a detail lookup when due. Existing rows start at zero. The channel lease fences updates and external notices in the same transaction as the feed cursor. No extra run is created.

### 3.1 Schema Creation vs. Initial Seeding

- **`Store.initialize_schema()`**: Executes idempotent DDL (`schema.sql`, rolling UTC monthly `run_events`, `trace_spans`, and `trace_payloads` partitions, per-schema `observability_secrets` Fernet key initialization, and `PostgresSaver.setup()`). Inserts **zero** workspace/user/agent seed rows. Used directly by `agentos import-sqlite` so default accounts or Agents never collide with imported workspaces.
- **`Store.initialize()` (`agentos init`)**: Calls `initialize_schema()` and seeds `workspaces('workspace')`, `users('owner')`, `routers('main')`, `agents('general')`, and `versions('general', 1)` **only** when `workspaces` is empty.

### 3.2 Owned Sequences (Zero Implicit `rowid`)

All auto-increment primary keys and insertion-ordered tie-breakers use explicit owned `BIGSERIAL` / `SEQUENCE` columns so `pg_get_serial_sequence(table, column)` resolves non-null in every schema:

1. `runs.seq` (`BIGSERIAL PRIMARY KEY`)
2. `messages.seq` (`BIGSERIAL PRIMARY KEY`)
3. `tool_calls.seq` (`BIGSERIAL PRIMARY KEY`)
4. `run_events.seq` (`BIGINT NOT NULL DEFAULT nextval('run_events_seq_seq')` + `ALTER SEQUENCE run_events_seq_seq OWNED BY run_events.seq`)
5. `model_connection_revisions.revision` (`BIGSERIAL PRIMARY KEY`)
6. `users.seq`, `agents.seq`, `model_calls.seq`, `plugin_wheels.seq`, `plugin_installs.seq`, `channel_events.seq`, `mcp_waits.seq` (`BIGSERIAL UNIQUE NOT NULL`)

### 3.3 Native `JSONB`, Encrypted `BYTEA`, and Durable Recovery State

- **`JSONB` Columns**: `versions.tools`, `versions.system_tools` (nullable ordered system-tool snapshot; SQL `NULL` preserves the pre-upgrade 10-tool baseline on legacy rows and `agentos import-sqlite` imports), `model_connection_revisions.input_media` (one optional `image` flag plus at most one of `pdf` for original delivery or `pdf_text` for local extraction. Missing flags disable the corresponding uploads, default `'[]'::jsonb`), `runs.attachment_ids`, `runs.active_checkpoint_ref` (`{"lease": ..., "checkpoint_id": ...}` paired atomically with `tool_effects` for Turn-1/mid-batch crash takeover), `runs.resume_payload`, `runs.failed_checkpoint_ref`, `runs.watchdog_summary`, `messages.rubric_result`, `thread_checkpoints.checkpoint_ref` / `question_options` / `pending_questions`, `tool_calls.args` / `result` (allowlist-sanitized metadata), `tool_effects.result_json`, `pending_routes.candidates`, `run_events.data`, `trace_spans.attributes`, `trace_payloads.input_delta` / `tool_args` / `tool_result` (allowlist-sanitized metadata with zero raw file/page/patch/base64 payloads), `delegation_questions.options`, `plugin_wheels.manifest`, `plugin_tools.definition`, `event_channels.events` / `repositories`, `mcp_tools.schema`, `skill_releases.files`, and `pending_tool_writes.result_json`.
- **`BYTEA` Columns**:
  - Fernet-encrypted credentials (6 columns): `model_connection_revisions.secret`, `event_channels.secret`, `mcp_servers.client_secret`, `mcp_servers.shared_secret`, `mcp_credentials.secret`, and `mcp_consents.verifier` (where empty `'\x'::bytea` marks an invalidated consent verifier).
  - Per-schema live `NOTIFY` AEAD key (1 column): `observability_secrets.fernet_key` (generated per dedicated schema to cryptographically isolate database-wide PostgreSQL `LISTEN`/`NOTIFY` frames).
  - Binary package & thread file payloads (2 columns): `plugin_wheels.content` and `thread_files.content` (`<= 5 MiB` validated `upload`, `generated`, and `export` files, with unbound staged uploads pruned via `FOR UPDATE SKIP LOCKED` on `idx_thread_files_unbound_expiry`).
- **Durable Control, Observability & Metering State (Decoupled from `run_events` / `trace_*` Retention)**:
  - `tasks`: `title_revision` (monotonic CAS counter for owner-confirmed `rename_thread` proposals), `attachments_mount_prefix`, `generated_mount_prefix`, `shared_mount_prefix` (collision-free per-task virtual roots defaulting to `/attachments`, `/generated`, and `/shared`), and `human_turn_epoch` (monotonic preemption fence cancelling staged and unclaimed queued autonomous handoffs on new human turns).
  - `task_agents(task, agent_id)`: Thread Agent roster pinning `(version, handle, role_in_task, active, added_by, created)` with unique collision-proof `@handle`s per thread (`role_in_task` reserving `'lead'` and `'teammate'` alongside `'peer'`; enrollment deferred on unassigned `task_assign` routes until `bind_route`).
  - `task_work_items`: Multi-stage and autonomous handoff coordination records (`batch_id`, `stage_index`, `ordinal`, `assignee_agent`, acceptance-time `bound_model_snapshot`, `depends_on`, `status`, `cancel_reason`, `trigger_kind`, `hop_index`, `human_turn_epoch`, `snapshot_msg_seq`, `run_id`).
  - `store(prefix, key, value jsonb, created_at, updated_at)`: LangGraph `BaseStore` backing table provisioned inside the dedicated non-`public` schema for lease-fenced `/shared/` thread workspaces (`<= 5 MiB`/file, `<= 20 MiB`/thread, tombstone-safe revision CAS).
  - `pending_routes(run, task, candidates, route_scope, message_seq)`: Supports both initial unassigned task routing (`route_scope = 'task_assign'`, enforced unique per task via partial index `idx_pending_routes_task_assign`) and concurrent per-run multi-Agent thread routing (`route_scope = 'thread_turn'`).
  - `runs`: `agent_id`, `version`, `initiating_user`, `trigger_kind`, `triggered_by_agent`, `parent_run`, `hop_index`, `human_turn_epoch`, `batch_id`, `stage_index`, `work_item_id`, `snapshot_msg_seq`, `target_agents`, plus `'cancelled'` state, alongside `attempts`, `first_started_at`, `queued_at`, `trace_id`, `committed_lease`, `question_id`, `answered_interrupt_id`, `attachment_ids`, `included_in_run` (explicit FIFO supplement prefix target run ID), `active_checkpoint_ref`, `sleep_seconds_reserved` (durable cumulative `<= 15` integer wait budget across parent and delegates), `resume_payload`, `rubric`, `has_rubric`, `error_code`, `failed_checkpoint_ref`, `resumed_from_run`, `requests_logged`, and `watchdog_summary` (canonical winning/active attempt Watchdog metadata including `coverage`, `policy_version`, `worker_mode`, `mode`, `observed_count`, `action_count`, `highest_action`, `primary_reason`, `outcome`, `decision_id`, `paused`, and `last_event_at`, indexed by partial B-tree `idx_runs_ws_watchdog ON runs (ws, seq DESC) WHERE watchdog_summary IS NOT NULL` so 24-hour `/api/observability` / `/metrics` counters and Trace Explorer Watchdog filters survive `trace_spans` 90-day partition detachment while `metering.py` retains all validly recorded pre-takeover `model_calls` receipts across attempts; reset to `NULL` in `Store._start` on new attempt claim and written strictly under `_lock_and_check_lease` fencing).
  - `messages`: `kind` (`'message'` or nonblocking `'progress'`, excluded from `model_history` and draft/question matching), `consumed_by_run`, `speaker_agent`, `speaker_user`, `visibility_scope` (`'public'`, reserving `'direct'` / `'team_internal'`), `recipient_agent`, and `handoff_targets`.
  - `tool_effects(run, effect_key)`: Lease-fenced local side-effect deduplication ledger (`send_update`, `export_file`, and `sleep` reservations keyed by `(run_id, "main", model_turn, call_id)` or `(run_id, parent_model_turn, parent_task_call_id, ordinal)`), committed atomically with `runs.active_checkpoint_ref` and sanitized `tool_calls` receipts.
  - `mcp_servers` & `mcp_server_resources`: `mcp_servers.supports_resources` and `mcp_servers.resource_identity_gen` bind endpoint-specific `builtin:mcp_resources:<server_id>:<identity_gen>` rows in `mcp_server_resources`, retired and incremented whenever `url`, `auth`, or OAuth client settings change or the server is deleted.
  - `version_reasoning_policy.watchdog_mode`: Per-Agent immutable version Watchdog ceiling (`inherit`, `observe`, `nudge`, `enforce`, default `inherit`), copied onto `task_delegate_versions` for pinned workspace specialists.
  - `model_cooldowns`: `scope`, `reason`, `until`, plus non-sensitive workspace attribution (`ws`, `revision`, `connection_id`, `connection_name`, `model`).
  - `worker_heartbeats(worker_id, instance)`: Universal `1`-row-per-Worker liveness table (`15s` `UPSERT`, `>45s` `stale`, `SIGTERM` `draining`, deleted on clean exit, pruned after `24h` stale, carrying active `watchdog_mode` for live rollout drift detection; `active_run TEXT` intentionally carries no FK to `runs` so periodic heartbeats never acquire `FOR KEY SHARE` locks on `runs`).
  - `thread_checkpoints(task, agent_id)`: Composite per-Agent checkpoint rows storing `checkpoint_ref` (including `branch_thread_id` supporting both legacy `thread_id:lease` and per-Agent `thread_id:agent_id:lease`), `input_seq`, `interrupt_id`, `question_id`, `question_options`, and `pending_questions` (retained across answer enqueue so out-of-order parallel SubAgent question resumption survives Worker crashes, updated only when `Store.finish` publishes the next checkpoint or clears an invalidated interrupt).
  - `task_delegate_versions(task, parent_agent, delegate)` & `mcp_waits(agent_id, run)` & `pending_tool_writes`: Scoped per participating Agent (`parent_agent`, `agent_id`, and `agent_id`-prefixed `call_key`s) so specialist pinning, OAuth/Channel wait reconciliation, and write-outcome rerun checks stay isolated across peers in a shared thread.
  - `run_model_requests(run, model, count)`: Durable per-run, per-model request counter incremented atomically in `Store.trace(..., 'model_request', ...)` so `metering.py` preserves exact request counts (including timed-out requests without receipts) and `requests_complete` even after old `run_events` partitions are pruned.
  - **NULL-Safe Cache Metering**: `metering.py` guards `LEAST` with `CASE WHEN m.input IS NOT NULL AND m.cached_input IS NOT NULL THEN LEAST(m.input, m.cached_input) END`, ensuring receipts with unreported cache counts (`cached_input IS NULL`) charge known input tokens at the ordinary `input_rate`.

## 4. Declarative Monthly Partitioning (`run_events`, `trace_spans`, `trace_payloads`)

`run_events`, `trace_spans` (OTel GenAI span tree metadata, default `90`-day minimum whole-month retention), and `trace_payloads` (redacted per-turn reasoning, incremental `input_delta`, and bounded tool I/O previews, default `30`-day minimum whole-month retention) are append-only high-volume timeline tables range-partitioned by UTC calendar month (`PARTITION BY RANGE (created)`) with **no `DEFAULT` partition**:

- **Why No `DEFAULT` Partition & No Incoming Partitioned FKs**: PostgreSQL 16–18 forbids `ALTER TABLE ... DETACH PARTITION ... CONCURRENTLY` whenever a `DEFAULT` partition exists or when another table holds a foreign key referencing the partitioned parent. Accordingly, `trace_spans` and `trace_payloads` carry outgoing `REFERENCES runs(id) ON DELETE CASCADE` constraints only (joining via `(created, span_id)` and `trace_spans.has_payload` with zero FK referencing `trace_spans`).
- **Per-Table Commit-Gated Partition Creation (`ensure_table_partitions_on_conn`)**: Rolling partitions (`[prev_month, current_month, next_month, month_after_next]`) are created on initialization across all three tables, and write paths dynamically provision `<table_name>_yYYYYmMM` under transaction-scoped `pg_advisory_xact_lock`. Newly created/verified `(table_name, year, month)` entries are staged on `TxConn._staged_table_partitions` and promoted into `Database.provisioned_table_months[table_name]` **only after the enclosing transaction commits**, preventing rolled-back transactions or cross-table pruning from poisoning partition caches.
- **Online Whole-UTC-Month Retention Pruning (`prune_run_events_partitions`, `prune_trace_partitions`)**:
  1. Enforces minimum retention windows at whole UTC calendar month boundaries (`bound_end <= now - retention_days * 86400`), skipping any month referenced by an active run (`r.state IN ('queued', 'running', 'awaiting_children')`), non-terminal task (`t.status NOT IN ('completed', 'failed')` or `t.question_id IS NOT NULL`), or unconsumed checkpoint interrupt (`thread_checkpoints.interrupt_id IS NOT NULL`). Historical `r.state = 'waiting'` rows on already-completed/failed tasks do **not** block pruning.
  2. Executes `ALTER TABLE <parent> DETACH PARTITION <part> CONCURRENTLY;` on an `autocommit=True` connection (zero `ACCESS EXCLUSIVE` stall on live current-month writes), followed by `DROP TABLE IF EXISTS <part>;`. When `trace_payloads` (`30d`) ages out before `trace_spans` (`90d`), `LEFT JOIN trace_payloads` surfaces `payload_pruned: true` while retaining the full span waterfall.

## 5. Concurrency Control and Wall-Clock Lease Fencing

- **Single-Step Multi-Worker Run Claiming**: `Store.claim()` locks both the parent task and candidate run together using `FOR UPDATE OF t, r SKIP LOCKED`, immediately skipping tasks locked by concurrent `enqueue`/`finish` mutations or sibling Workers without blocking.
- **Non-Blocking Channel Claiming**: `ChannelPoller._claim_channel()` claims due enabled Channels using `FOR UPDATE SKIP LOCKED`.
- **Concurrent Request Idempotency (`Store.enqueue`, `Store.rerun`)**: Serializes concurrent submissions sharing `(ws, author, request_id)` via transaction-scoped `pg_advisory_xact_lock` before inspecting existing runs or locking tasks, returning identical `200` idempotent responses (or `409 request_conflict` on payload mismatch) without `UniqueViolation` races.
- **Wall-Clock Lease-Expiry Fencing (Post-Lock & Pre-Commit)**:
  - Run state, renewal, message, checkpoint, saved-artifact, write-reservation, and router-assignment mutations (`Store._lock_and_check_lease`, `Store.renew`, `Store.finish`, `Store.saved_tool_result`, `Store.bind_route`, `pending_writes.*`) lock parent `tasks` and `runs` rows `FOR UPDATE` top-down **first**, re-evaluate `time.time()` **after** lock acquisition (and again immediately before commit), and roll back completely if the lease was replaced or expired while waiting on locks.
  - Physical tool callbacks (`Store.tool_call`) acquire `tasks` and `runs` `FOR UPDATE` before checking ownership and re-verify wall-clock expiry after inserting into `tool_calls`/`run_events`; stale or mid-write-expired callbacks downgrade the receipt to **at most one** deduplicated `(run, model_turn, call_id)` audit row with `status = 'superseded'` and return `False` so stale outputs never enter model context or rubric grading evidence.
  - Channel poll outcomes (`_commit_poll`, `_record_error`, `_backoff`) lock `event_channels FOR UPDATE` **before** measuring wall-clock `time.time()` and re-check expiry before commit, rolling back all cursor/event/dispatch writes if the lease expired, was reclaimed, or was invalidated by admin edits/PAT rotation.

## 6. Deadlock Prevention and Transient Error Recovery

All database transactions enforce five invariants:

1. **Zero External Network I/O Inside Open Transactions**: Never `await` model HTTP streams, MCP JSON-RPC calls, OAuth token exchanges, or GitHub REST requests while holding a pooled DB connection or open transaction.
2. **Canonical Top-Down Table Lock Hierarchy**: Multi-table write transactions acquire locks strictly top-down:
   `workspaces` → `agents` / `versions` / `model_connections` / `mcp_servers` / `mcp_server_resources` → `event_channels` → `tasks` → `runs` → `messages` → leaf tables (`thread_files` locked in ascending `id` order, `tool_effects`, `run_events`, `trace_spans`, `trace_payloads`, `tool_calls`, `model_calls`, `run_model_requests`, `thread_checkpoints`, `pending_tool_writes`, `mcp_waits`, `mcp_consents`, `channel_cursors`, `channel_events`). Standalone operational tables (`worker_heartbeats`, `observability_secrets`) and unbound staging upload pruning (`thread_files WHERE task IS NULL ... FOR UPDATE SKIP LOCKED`) run in independent single-table transactions.
3. **Ascending Multi-Row Batch Key Ordering**: Sort keys ascending (`sorted(...)`) before multi-row `INSERT` / `UPDATE` / `DELETE` statements.
4. **FK B-Tree Index Coverage & Bounded SQLSTATE Retry**: Every hot foreign key is indexed, and queue/lease boundaries retry up to 3 times with jitter (`25–120ms`) on transient PostgreSQL SQLSTATEs (`40P01` deadlock, `40001` serialization failure, `55P03` lock timeout, `53300` connection saturation, `08xxx`/`57Pxx` transient connection drops).
5. **Non-Snapshot Cold-Start Bootstrap Serialization (`Database.schema_init_lock`)**: Concurrent API and Worker startups serialize `schema.sql`, initial `run_events` partition creation, `PostgresSaver.setup()` (`CREATE INDEX CONCURRENTLY`), and initial seeding via `pg_try_advisory_lock` polling on an idle `autocommit=True` session so waiting peers hold no open virtual-transaction snapshot that would deadlock `CREATE INDEX CONCURRENTLY`.

## 7. Shared Stateless Checkpoints (`AsyncPostgresSaver`)

Each claimed run lease executes LangGraph against `AsyncPostgresSaver` (`durability="sync"`) under `configurable["thread_id"] = f"{thread_id}:{lease}"`. When resuming an interrupted turn, rerunning a failed checkpoint, or taking over an expired lease whose local side effect committed `runs.active_checkpoint_ref` (preserved in `Store._lease_is_referenced` even on Turn 1 before `Store.finish` publishes `thread_checkpoints`), the Worker clones all rows across `checkpoints`, `checkpoint_blobs`, and `checkpoint_writes` (including all nested `SubAgent` `checkpoint_ns` namespaces) from `f"{thread_id}:{prev_lease}"` to `f"{thread_id}:{lease}"` in a single server-side PostgreSQL transaction, rehydrates any same-turn virtual file mutations (`turn_overlay`) from `prior_snap.pending_writes` so an unfinished `export_file` delivers the post-patch working content without re-querying the model, and deduplicates already-committed local DB effects via `tool_effects`. Unreferenced superseded lease branches are pruned upon terminal task completion.

## 8. Legacy SQLite Workspace Migration (`agentos import-sqlite`)

```sh
uv run agentos import-sqlite /path/to/workspace.sqlite3
```

1. **Stop Legacy Services First**: Permanently stop all legacy SQLite API and Worker processes before final cutover (rehearsals with active Workers MUST use synthetic loopback fixtures only).
2. **Reuse the Original Master Key**: Export the exact `AGENTOS_CREDENTIAL_KEY` used by the source SQLite workspace. Pre-flight validates **every** active non-empty Fernet ciphertext across all 6 encrypted `BYTEA` columns (reporting only `(table, pk, column)` on failure without printing secrets).
3. **Schema-Only Initialization, Deep Checkpoint Verification & Conflict Detection**: The importer calls `Store.initialize_schema()` (never `agentos init`), pre-validates every reachable `.sqlite3.checkpoints/<thread_id>/<lease>.sqlite3` file (verifying the exact `thread_id`, root `checkpoint_id`, and msgpack payload integrity while permitting valid pre-graph/router queued reruns with `failed_checkpoint_ref IS NULL`), preserves JSON `'null'::jsonb` vs. SQL `NULL` across `tool_calls.result` and `pending_tool_writes.result_json`, transfers all tables + checkpoints in topological order (detecting any row or checkpoint/blob/write content conflict via savepoint comparison and rolling back), and synchronizes all 12 owned sequences transactionally via `LOCK TABLE ... IN EXCLUSIVE MODE` + `ALTER SEQUENCE ... RESTART WITH ...`.

## 9. Peer consultations and historical delegation

Persist the resumable graph and its quiescent cancellation branch before opening the publication transaction. A speculative checkpoint does not make work eligible. Take the request advisory lock first for member mutations, then the task lock, affected Runs, checkpoint, barrier and work items. Keep all graph, provider and network calls outside the transaction. Claimers use `FOR UPDATE SKIP LOCKED`. A lease check fences every progress debit and terminal publication.

- `peer_barriers.run` identifies one parked checkpoint. `peer_batches` associates each model turn and tool call with its graph interrupt ID. Only real member actions appear in `thread_checkpoints.pending_questions`. Keep `messages.consumed_by_run` on accepted public inputs through transfer and cancellation. Store answer sequences and ordered attachment references in the slot, with the staged uploads bound to the original message.
- `barrier_requests` records one response per workspace, author and request digest. Check access and the operation fingerprint on replay before consuming files or updating questions. A conflicting body is rejected even after the checkpoint advances.
- Freeze `task_work_items.peer_outcome` on the first terminal transition. An open barrier becomes sealed once all results and member decisions exist. The old Run becomes `continued`, the unique successor owns its outer item and only that successor may resume. A failed peer retry gets a separate batch. Closing a barrier cancels its remaining work and invalidates personal consent before deferred Channel promotion.
- Keep both leases while a barrier is open or its successor is queued or running. Keep selected, active and failed branches while referenced. Only prune an unreferenced branch. The cancellation branch retains completed sibling state and has no pending graph work.
- `runs.origin_run_id` spans linked answers, automatic segments and safe reruns. Peer work has a separate origin. `budget_owner` is shared only by automatic continuations. Physical usage belongs to its Run. Compute cumulative active time from confirmed monotonic deltas for the current lease and immutable prior segments. Never charge a suspended interval or a lost lease gap. Reserve sleep on the owner under lock and query write receipts by origin.
- Preserve old `version_delegates` rows for exact `task_delegate_versions` pins. No enrollment, routing, Channel, upgrade or new version save may synthesize a pin from a definition. Drain older Workers before deploying the matching schema, API, static assets and Workers.
