# Design

## Context

See `proposal.md` for motivation and `specs/postgresql-storage/spec.md`, `specs/task-conversations/spec.md`, and `specs/model-connections/spec.md` for behavioral requirements.

Currently, 16 Python modules in `src/agentos/` (`store.py`, `channels.py`, `channel_api.py`, `deep_execution.py`, `deep_model.py`, `model_recovery.py`, `mcp_oauth.py`, `skills.py`, `execution_log.py`, `mcp_api.py`, `mcp_connections.py`, `metering.py`, `model_connections.py`, `pending_writes.py`, `rollouts.py`, `runtime.py`) and `src/agentos/schema.sql` target `sqlite3` directly using file-level `BEGIN IMMEDIATE` write locks, `?` and `:named` placeholders, implicit `rowid` ordering, positional tuple indexing on aggregates, `json_extract` / `json_group_array` / `json.loads()` on JSON text columns, 2-argument scalar `MIN()`, `INSERT OR IGNORE` / `INSERT OR REPLACE`, `X''` hex blobs, and local `.sqlite3.checkpoints/<thread_id>/<lease>.sqlite3` backup copies via `sqlite3.Connection.backup`. In addition, several runtime recovery paths (`_active_pending_questions`, `starts >= 3`, `failed_checkpoint_ref`, queued `question_id`/`rubric`) currently query historical JSON payloads in `run_events`, and `ChannelPoller` commit/error/backoff transactions check `(id, lease, enabled=1)` without verifying `lease_until > now`. Local PostgreSQL 18 (`127.0.0.1:5432`) is available for development, automated testing, and UAT migration.

## Goals / Non-Goals

**Goals:**
- Cut over cleanly to PostgreSQL 16+ as the sole persistence engine (zero dual-dialect SQLite/PostgreSQL runtime shim).
- Codify a complete, production-ready PostgreSQL database specification in both this design and permanent repository documentation (`docs/DATABASE.md`), covering three-tier `test`/`dev`/`uat` environment isolation, schema-vs-seed separation, durable control-state columns decoupled from partitioned event logs, online-detachable UTC monthly table partitioning, row-level `FOR UPDATE SKIP LOCKED` and wall-clock lease fencing, canonical lock ordering and deadlock prevention, lease-isolated `AsyncPostgresSaver` checkpoints, and lossless conflict-detecting SQLite workspace + checkpoint migration.
- Keep all backend tests, browser UI tests, and standalone multi-process acceptance scripts deterministic, fast, and schema-isolated inside `agentos_test` without touching `agentos_dev` or `agentos_uat`.

**Non-Goals:**
- Introducing an ORM (SQLAlchemy/Prisma) or external migration daemon (Alembic); keep raw parameterized SQL in `schema.sql` and a thin `src/agentos/db.py` pool wrapper.
- Building the upcoming OTel `trace_spans` / `trace_payloads` tables, `worker_heartbeats`, or Watchdog in this change (scheduled as the next sequential changes directly atop this PostgreSQL foundation).

## Decisions

### 1. Three-Database Topology, Dedicated Non-`public` Schema Enforcement, Schema/Seed Separation, and Per-Test Schema Isolation

**Choice:**
- Standardize three separate PostgreSQL databases, strictly forbidding PostgreSQL's `public` schema across all environments:
  1. **`agentos_test`** (`AGENTOS_TEST_DB_URL`, e.g. `postgresql://.../agentos_test`): Exclusively for automated `pytest` and standalone acceptance scripts (`tests/acceptance_mcp_skills.py`, `tests/acceptance_delegation.py`), using disposable per-test schemas `test_<12-hex>`.
  2. **`agentos_dev`** (`AGENTOS_DB=postgresql://.../agentos_dev`): Active feature development and pre-archive manual/integration verification (including `tests/acceptance.py` against a fresh workspace), storing all operational, partition, and checkpoint tables inside dedicated schema **`agentos`** (`public` remains empty and unused).
  3. **`agentos_uat`** (`AGENTOS_DB=postgresql://.../agentos_uat`): Post-archive stable runtime environment populated via `agentos import-sqlite` inside dedicated schema **`agentos`** (`public` remains empty and unused).
- **Dedicated non-`public` schema defaulting and hard `public` rejection (`resolve_scoped_dsn` / `Database` / `Settings`):**
  - When `AGENTOS_DB` does not carry an explicit `-csearch_path=<schema>` option, `Settings` and `Database` resolve the target schema from `AGENTOS_DB_SCHEMA` (defaulting to **`agentos`**) and rewrite the connection DSN with `-csearch_path=<schema>` (**without** `,public` fallback, preventing silent fallback into `public`).
  - Any configuration specifying `public` (via `AGENTOS_DB_SCHEMA=public`, `Settings(..., schema="public")`, `with_search_path(..., "public")`, or any `-csearch_path` containing `public`) fails fast with `ValueError`, and pooled/autocommit connection hooks abort with `RuntimeError` if `current_schema()` ever resolves to `'public'`.
  - During `Store.initialize_schema()` (inside `Database.schema_init_lock()`, keyed on `hashtext(self.schema)` so advisory locking succeeds before the schema exists), the bootstrap connection executes `CREATE SCHEMA IF NOT EXISTS <schema>` before running `schema.sql`, initial partitions, and `PostgresSaver.setup()`.
- **Hard safety guard in test and acceptance fixtures:** Before executing any `CREATE SCHEMA` or `DROP SCHEMA`, parse the target `dbname` via `psycopg.conninfo.conninfo_to_dict`. Abort with `RuntimeError` unless `dbname == "agentos_test"` or `dbname.endswith("_test")`, making accidental `dev`/`uat` mutation impossible.
- **Per-test and per-acceptance-script `SCHEMA` isolation:** Each pytest fixture—and each standalone multi-process acceptance script (`acceptance_mcp_skills.py`, `acceptance_delegation.py`)—creates a unique disposable schema `test_<12-hex>` in `agentos_test`, passes a DSN scoped via `options=-csearch_path=test_<12-hex>` (no `,public`) to its `Store`, API, and Worker processes, initializes `schema.sql` + `AsyncPostgresSaver` inside that schema, and runs `DROP SCHEMA IF EXISTS test_<12-hex> CASCADE` on teardown (`finally`).
- **Separate `Store.initialize_schema()` from `Store.initialize()` (`PG-01` fix):**
  - `Store.initialize_schema()` runs idempotent DDL only: tables, sequences (`OWNED BY`), indexes, initial UTC monthly `run_events` partitions, and `AsyncPostgresSaver.setup()`. It inserts **zero** workspace/account/Agent seed rows.
  - `Store.initialize()` (`agentos init`) calls `initialize_schema()` and then seeds `workspaces('workspace')`, `users('owner')`, `routers('main')`, `agents('general')`, and `versions('general', 1)` **only** when `SELECT 1 FROM workspaces LIMIT 1` is empty.
  - `agentos import-sqlite` calls `initialize_schema()` directly (never `Store.initialize()`), preventing default `owner` / `general` v1 seed rows from colliding with or shadowing imported source workspace records.
- **Fail-fast DSN validation (`Settings.environment`):** `AGENTOS_DB` MUST start with `postgresql://` or `postgres://`; `.sqlite3` file paths fail fast at startup with an explicit configuration error.

**Alternatives considered:**
- *Running `agentos init` before `import-sqlite` with `ON CONFLICT DO NOTHING`:* Rejected (`PG-01`) because fixed primary keys `'owner'` and `('general', 1)` silently retain target seed credentials/instructions instead of the source workspace's customized login and Agent definition.

### 2. Unified `psycopg 3` Pool Wrapper and Session Timeouts (`src/agentos/db.py`)

**Choice:**
- Use **`psycopg[binary,pool]>=3.2`** (`ConnectionPool` and `AsyncConnectionPool`) alongside official **`langgraph-checkpoint-postgres>=3.0`**, sharing one driver stack across operational SQL and LangGraph checkpoints.
- Wrap `psycopg.Connection` in a thin typed adapter (`Database` / `TxConn`) with `row_factory=dict_row` supporting `db.execute(sql, params).fetchone()` / `.fetchall()` / `.rowcount` and `db.executemany(sql, seq)`.
- Configure every pooled connection with defensive session guardrails:
  - `SET TIME ZONE 'UTC'`
  - `SET lock_timeout = '5s'`
  - `SET statement_timeout = '60s'`
  - `SET idle_in_transaction_session_timeout = '30s'`
- Size pools conservatively (`API`: `min_size=2, max_size=16`; `Worker`: `min_size=1, max_size=8`, configurable via `AGENTOS_DB_POOL_MAX`).

### 3. PostgreSQL Schema Types, Sequence Ownership, and Durable Control-State Columns (`src/agentos/schema.sql`)

**Choice:**
- **Eliminate implicit `rowid` and SQLite integer-PK auto-increment with 12 owned sequences (`PG-04` & `PG-09` fix):**
  - Auto-increment primary keys: `runs.seq BIGSERIAL PRIMARY KEY`, `messages.seq BIGSERIAL PRIMARY KEY`, `tool_calls.seq BIGSERIAL PRIMARY KEY`, and **`model_connection_revisions.revision BIGSERIAL PRIMARY KEY`** (with foreign-key columns `model_connections.current_revision`, `run_model_bindings.revision`, and `model_revision_prices.revision` typed as `BIGINT`, so `INSERT INTO model_connection_revisions (...) VALUES (...) RETURNING revision` auto-allocates monotonically increasing revision IDs).
  - Partitioned event sequence: `run_events.seq BIGINT NOT NULL DEFAULT nextval('run_events_seq_seq')` with explicit ownership (`ALTER SEQUENCE run_events_seq_seq OWNED BY run_events.seq`) so `pg_get_serial_sequence('run_events', 'seq')` always resolves non-null across schema-isolated tests and `import-sqlite`.
  - Explicit insertion-order columns replacing every SQLite `rowid` query in the codebase: `users.seq BIGSERIAL UNIQUE NOT NULL` (`channels.py`), `agents.seq BIGSERIAL UNIQUE NOT NULL` (`store.py`), `model_calls.seq BIGSERIAL UNIQUE NOT NULL` (`execution_log.py`), `plugin_wheels.seq BIGSERIAL UNIQUE NOT NULL` (`rollouts.py`), `plugin_installs.seq BIGSERIAL UNIQUE NOT NULL` (`rollouts.py`), `channel_events.seq BIGSERIAL UNIQUE NOT NULL` (`channels.py` and `store.py`, rewriting `SELECT DISTINCT deferred_task ... ORDER BY created, rowid` as valid PostgreSQL `GROUP BY deferred_task ORDER BY MIN(created) ASC, MIN(seq) ASC`), and `mcp_waits.seq BIGSERIAL UNIQUE NOT NULL` (`store.py`).
- **Promote runtime recovery state and model-request metering out of `run_events` into durable structures (`PG-02`, `PG-03` & `PG-16` fix):**
  - On **`runs`**: add `attempts INTEGER NOT NULL DEFAULT 0` (incremented atomically in `Store._start`), `first_started_at DOUBLE PRECISION`, `question_id TEXT`, **`answered_interrupt_id TEXT`** (resolved from `thread_checkpoints.pending_questions` / `interrupt_id` and pinned onto the reply `runs` row at enqueue time), `rubric TEXT`, `has_rubric BOOLEAN NOT NULL DEFAULT FALSE`, `error_code TEXT`, `failed_checkpoint_ref JSONB`, **`resumed_from_run TEXT REFERENCES runs(id)`** (pinned at `Store.rerun` time so an already-queued `mode = 'rerun'` run links deterministically to its source failed run), and **`requests_logged BOOLEAN NOT NULL DEFAULT TRUE`** (distinguishing runs created with request logging enabled—even when `0` requests fired—from legacy runs predating request logging, which backfill as `FALSE` and display an em dash `—`).
  - Add durable non-partitioned **`run_model_requests(run TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE, model TEXT NOT NULL, count INTEGER NOT NULL DEFAULT 0 CHECK (count >= 0), PRIMARY KEY (run, model))` (`PG-16` fix):** `Store.trace(run, "model_request", data)` atomically increments `run_model_requests(run, model)` in the same transaction as `execution_log.record`, and `src/agentos/metering.py` reads per-run/per-model request totals and `runs.requests_logged` directly from `run_model_requests` and `runs` rather than scanning `run_events`! Consequently, detaching or dropping historical `run_events` partitions never loses recorded model-request counts (such as a timed-out request with no `model_calls` receipt followed by a retry receipt: `2` requests, `1` receipt) or flips `requests_complete` to false.
  - On **`thread_checkpoints`**: add `question_id TEXT`, `question_options JSONB`, and `pending_questions JSONB` (storing the full active multi-interrupt list alongside `interrupt_id` and `checkpoint_ref`).
  - **Parallel-question answer lifecycle (`PG-03`):** When a user answers one question (`Q2`) out of a parallel batch (`[Q1 -> I1, Q2 -> I2]`), `Store.enqueue` sets `tasks.question_id = NULL` and `tasks.status = 'queued'` (which immediately rejects duplicate/concurrent answers with `409 stale_question` while the answer run is queued or running) and pins `(question_id = Q2, answered_interrupt_id = I2)` on the queued `runs` row, **without** clearing `thread_checkpoints.pending_questions`! `deep_execution.graph_input(run)` resolves `Command(resume={interrupt_id: text})` from `run["answered_interrupt_id"]` (falling back to `pending_questions[question_id]`), so even if a Worker crashes after claiming `Q2` and a replacement Worker reclaims the expired lease, `Q2 -> I2` resumes cleanly. `thread_checkpoints` updates `pending_questions` / `question_id` / `question_options` **only** in `Store.finish` / `_save_checkpoint` when the resumed run publishes a new checkpoint (e.g., remaining `[Q1 -> I1]` on `waiting`, or `NULL` on `completed`) or clears an invalidated interrupt (`checkpoint_answer_missing` / `_clear_consumed_mcp_interrupt`).
  - Runtime control and metering logic (`Store.claim` `attempts >= 3`, `Store.enqueue` idempotency, `Store._start` pending-question/rubric/rerun loading, `Store._clear_consumed_mcp_interrupt`, `Store.thread` `can_rerun` / active question projection, `Store.rerun` eligibility, and `metering.measure`) reads directly from these non-partitioned `runs`, `thread_checkpoints`, and `run_model_requests` structures rather than scanning historical `run_events` rows. `run_events` remains the append-only audit and UI execution-log timeline.
- **Native `JSONB`, exact `BYTEA` inventory, NULL-safe cache metering, and `dict_row` conversions (`PG-11`, `PG-13` & `PG-17` fix):**
  - Convert JSON text columns (`versions.tools`, `pending_routes.candidates`, `thread_checkpoints.checkpoint_ref` / `question_options` / `pending_questions`, `runs.failed_checkpoint_ref`, `tool_calls.args` / `result`, `run_events.data`, `event_channels.events` / `repositories`, `skill_releases.files`, `pending_tool_writes.result_json`, `plugin_tools.definition`, `mcp_tools.schema`) to `JSONB` (`->>`, `->`, `?`, `COALESCE(jsonb_agg(...), '[]'::jsonb)`), reading native Python `dict`/`list` objects directly in `skills.py` (`row["files"].get(path)`) and `execution_log.py` (`e["data"]`) without double `json.loads()`.
  - Convert the 6 Fernet-encrypted secret columns (`model_connection_revisions.secret`, `event_channels.secret`, `mcp_servers.client_secret`, `mcp_servers.shared_secret`, `mcp_credentials.secret`, and `mcp_consents.verifier`, where `'\x'::bytea` / empty `bytes` marks an invalidated consent verifier) plus the unencrypted binary archive column (`plugin_wheels.content`) to `BYTEA`.
  - **NULL-safe cache-hit pricing (`PG-17`):** Unlike SQLite's two-argument `MIN(a, b)` (which returns `NULL` if either operand is `NULL`), PostgreSQL's `LEAST(a, b)` ignores `NULL` operands and would misclassify `100%` of `m.input` as cached hits whenever `m.cached_input IS NULL`! Therefore, `src/agentos/metering.py` MUST compute `hits` as:
    ```sql
    CASE
        WHEN m.input IS NOT NULL AND m.cached_input IS NOT NULL
        THEN LEAST(m.input, m.cached_input)
    END AS hits
    ```
    so unreported cache usage (`cached_input IS NULL`) keeps `hits = NULL` (`COUNT(hits) = 0`) and prices all known `m.input` tokens at the ordinary `input_rate`, matching `task-conversations` (`Historical receipts and cache discounts`).
  - Convert all `dict_row` aggregate queries (`skills.py` `MAX(version)`, `model_connections.py` `RETURNING revision`, `metering.py` `COUNT(*)`, and `deep_model.py` budget sums) to named column aliases (`row["alias"]`) and `%s` / `%(name)s` placeholders, including `model_recovery.py` pre-request cooldown checks and `mcp_oauth.py` consent/callback/refresh queries.
  - Retain `DOUBLE PRECISION` Unix epoch timestamps for wire/cursor parity.

### 4. Declarative Table Partitioning Strategy

**Choice:**
- Keep low-volume OLTP state/configuration tables unpartitioned so primary-key point lookups and incoming foreign keys remain direct B-tree operations.
- Partition append-only **`run_events` by UTC calendar month (`PARTITION BY RANGE (created)`) WITHOUT a `DEFAULT` partition (`PG-04` & `PG-06` fix):**
  ```sql
  CREATE SEQUENCE IF NOT EXISTS run_events_seq_seq;
  CREATE TABLE IF NOT EXISTS run_events (
      seq BIGINT NOT NULL DEFAULT nextval('run_events_seq_seq'),
      run TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
      created DOUBLE PRECISION NOT NULL,
      kind TEXT NOT NULL,
      data JSONB NOT NULL,
      PRIMARY KEY (created, seq)
  ) PARTITION BY RANGE (created);
  ALTER SEQUENCE run_events_seq_seq OWNED BY run_events.seq;
  CREATE INDEX IF NOT EXISTS idx_run_events_run_seq ON run_events (run, seq);
  CREATE INDEX IF NOT EXISTS idx_run_events_run_kind_seq ON run_events (run, kind, seq);
  ```
- **Why no `DEFAULT` partition:** PostgreSQL 16–18 rejects `ALTER TABLE run_events DETACH PARTITION ... CONCURRENTLY` whenever a `DEFAULT` partition exists (`cannot detach partitions concurrently when a default partition exists`), and any stray row in a `DEFAULT` partition blocks subsequent `CREATE TABLE ... PARTITION OF` for that month.
- **Dynamic UTC monthly partition provisioning (`ensure_run_events_partitions`):**
  - Compute exact UTC month boundaries `[start_epoch, next_month_start_epoch)` for any target epoch timestamp(s).
  - On `Store.initialize_schema()` and daily Worker housekeeping, pre-create partitions for `[prev_month, current_month, next_month, month_after_next]` (`run_events_yYYYYmMM`).
  - In `execution_log.record(db, run, kind, data, *, created=None)`, check an in-process set of provisioned `(schema, YYYY, MM)` keys; if `created` falls in an unprovisioned month, execute `CREATE TABLE IF NOT EXISTS run_events_yYYYYmMM PARTITION OF run_events FOR VALUES FROM (...) TO (...)` before inserting. During `import-sqlite`, pre-create all UTC monthly partitions spanning `MIN(created)..MAX(created)` from the source SQLite `run_events` table.
- **Safe online partition pruning (`prune_run_events_partitions`, `PG-03`, `PG-06` & `PG-12` fix):**
  - Historical `runs` rows that finished by asking a question retain `r.state = 'waiting'` permanently even after subsequent reply runs finish the task (`tasks.status = 'completed'` or `'failed'`). Therefore, before detaching any historical partition `[bound_start, bound_end)` older than the retention cutoff, check only **genuinely active runs, non-terminal tasks, or unconsumed checkpoint interrupts**:
    ```sql
    SELECT 1
    FROM run_events e
    JOIN runs r ON r.id = e.run
    JOIN tasks t ON t.id = r.task
    WHERE e.created >= %s AND e.created < %s
      AND (
          r.state IN ('queued', 'running', 'awaiting_children')
          OR t.status NOT IN ('completed', 'failed')
          OR t.question_id IS NOT NULL
          OR EXISTS (
              SELECT 1 FROM thread_checkpoints tc
              WHERE tc.task = t.id AND tc.interrupt_id IS NOT NULL
          )
      )
    LIMIT 1
    ```
  - Skip any partition where an active task, in-flight run, or unconsumed interrupt still has events (preserving active `RunBudget` lease-reclaim events and live execution logs), while allowing completed/failed tasks with historical answered `r.state = 'waiting'` runs to detach normally! For eligible historical partitions, execute `ALTER TABLE run_events DETACH PARTITION run_events_yYYYYmMM CONCURRENTLY;` (outside an explicit transaction block, as required by PostgreSQL `CONCURRENTLY`) followed by `DROP TABLE`. Because durable recovery columns live on `runs` and `thread_checkpoints`, even cross-month `waiting`, rerunnable `failed`, and 2-of-3-attempt runs remain 100% intact across partition pruning.

**Alternatives considered:**
- *Keeping `run_events_default` and using blocking non-concurrent `DETACH PARTITION`:* Rejected because `ACCESS EXCLUSIVE` detach locks stall active Worker event writes, and pre-creating exact UTC monthly partitions on demand is deterministic and trivial.

### 5. Concurrency Control and Fencing

**Choice:**
- **Single-step non-blocking multi-Worker task claiming (`FOR UPDATE OF t, r SKIP LOCKED`, `PG-07` fix):**
  ```sql
  SELECT r.*, t.thread_id, t.model, t.owner, t.agent_id, t.version, t.rubric AS task_rubric,
         v.instructions, v.tools,
         COALESCE(p.api_compatibility, 'openai') AS api_compatibility,
         COALESCE(p.reasoning_enabled, 0) AS reasoning_enabled,
         COALESCE(p.reasoning_effort, 'medium') AS default_reasoning_effort,
         p.fallback_connection AS fallback_model_connection,
         COALESCE(p.max_input_tokens, 2000000) AS max_input_tokens,
         COALESCE(p.max_model_calls, 80) AS max_model_calls,
         COALESCE(p.max_run_seconds, 1800) AS max_run_seconds,
         (SELECT locale FROM users WHERE id = r.author) AS locale
  FROM runs r
  JOIN tasks t ON r.task = t.id
  JOIN versions v ON v.agent = t.agent_id AND v.version = t.version
  LEFT JOIN version_reasoning_policy p ON p.agent = v.agent AND p.version = v.version
  WHERE (r.state = 'queued' OR (r.state = 'running' AND r.lease_until < %s))
    AND t.question_id IS NULL
    AND NOT EXISTS (
        SELECT 1 FROM runs prior
        WHERE prior.task = r.task
          AND prior.seq < r.seq
          AND prior.state IN ('queued', 'running')
    )
  ORDER BY r.seq ASC
  FOR UPDATE OF t, r SKIP LOCKED
  LIMIT 1
  ```
  Locking `FOR UPDATE OF t, r SKIP LOCKED` together means if **either** the parent `tasks` row (`t`) is locked by an in-flight `enqueue`/`finish` transaction **or** the `runs` row (`r`) is locked by a sibling Worker, PostgreSQL immediately skips that task without waiting and claims the next ready task! Under the acquired `(t, r)` lock, re-verify `t.question_id IS NULL` and `NOT EXISTS (prior queued/running)` (in case a concurrent transaction committed right before lock acquisition), check `r.attempts >= 3` (`run_attempts_exhausted`), or increment `attempts = attempts + 1` and issue the 120s lease.
- **Non-blocking Channel poller claiming:** `ChannelPoller._claim_channel()` uses `FOR UPDATE SKIP LOCKED` on `event_channels` (`WHERE enabled = 1 AND error IS NULL AND next_due <= %s AND (lease IS NULL OR lease_until < %s) ORDER BY next_due ASC, created ASC, id ASC FOR UPDATE SKIP LOCKED LIMIT 1`).
- **Strict wall-clock lease-expiry fencing on Runs and Channels, with deduplicated `superseded` late-tool audit receipts (`PG-05` & `PG-18` fix):**
  - `Store._holds_lease(db, run)` checks `WHERE id = %s AND state = 'running' AND lease = %s AND lease_until > %s` against current wall-clock time (`time.time()`).
  - Run state, message, checkpoint, saved-artifact, and router-assignment mutations (`Store.renew`, `Store.finish`, `Store.saved_tool_result`, `Store.assign`) require active lease ownership (`_holds_lease == True` / `rowcount == 1`), committing **zero** state, message, or checkpoint changes once a lease expires or is replaced.
  - **Late physical tool receipts (`Store.tool_call`, `PG-18`):** Per `task-conversations` (`Scenario: A replaced Worker receives a late tool result`), every physical external tool call that actually executed before or across lease loss MUST remain traceable and counted once while being excluded from model context and delivery! Therefore, when `_holds_lease` is `False` on a non-reused physical tool callback, `Store.tool_call` persists **at most one** deduplicated audit receipt (`UNIQUE (run, model_turn, call_id) WHERE model_turn IS NOT NULL AND call_id IS NOT NULL`) with `status = 'superseded'` (attaching zero deliverable `file_evidence`) plus the matching `superseded` `tool_result` audit event, and returns `False` so the stale Worker aborts without feeding the late result into subsequent model reasoning or checkpoints.
  - Channel poll outcomes (`_commit_poll`, `_record_error`, `_backoff`) open a single transaction, immediately lock and fence the Channel row against wall-clock time (`wall_now = time.time()`):
    ```sql
    SELECT secret_revision, enabled
    FROM event_channels
    WHERE id = %s AND lease = %s AND enabled = 1 AND lease_until > %s
    FOR UPDATE
    ```
    (additionally verifying `secret_revision == channel["secret_revision"]` in `_record_error`), apply all cursor/event/thread/dispatch updates, and verify the final `UPDATE event_channels ... WHERE id = %s AND lease = %s AND enabled = 1 AND lease_until > %s` updates `1` row—rolling back the entire transaction with **zero** committed side effects if the lease expired (even before another Worker reclaims the Channel!), was replaced, or was cleared by admin `PUT`/`DELETE`.
- **Per-thread and workspace serialization:** Thread lifecycle mutations (`Store.enqueue`, `Store.rerun`, `Store.finish`, `enqueue_channel_run`, `promote_next_deferred_channel_event`, `reconcile_revoked_channel_waits`, MCP wait resume/skip) lock `tasks WHERE id = %s FOR UPDATE` first; Channel repository-uniqueness checks on `POST`/`PUT /api/channels` lock `workspaces WHERE id = %s FOR UPDATE` first.

### 6. Deadlock Prevention and Contention Recovery

**Choice:**
Enforce four mandatory rules across all database code (codified in `docs/DATABASE.md`):
1. **Zero External I/O Inside Open Transactions:** Never `await` model HTTP streams, MCP JSON-RPC calls, OAuth exchanges, or GitHub REST requests while holding a DB connection or open transaction.
2. **Canonical Global Table Lock Hierarchy:** Any multi-table mutating transaction MUST acquire row locks top-down:
   `workspaces` → `agents` / `versions` / `model_connections` / `mcp_servers` → `event_channels` → `tasks` → `runs` → leaf tables (`messages`, `run_events`, `tool_calls`, `model_calls`, `thread_checkpoints`, `pending_tool_writes`, `mcp_waits`, `mcp_consents`, `channel_cursors`, `channel_events`). `Store.claim`'s `FOR UPDATE OF t, r SKIP LOCKED` honors `tasks` (`t`) → `runs` (`r`) and never blocks on locked rows.
3. **Deterministic Ascending Multi-Row Key Ordering:** Sort batch keys ascending (`sorted(...)`) before multi-row `INSERT` / `UPDATE` / `DELETE` (`channel_cursors`, `channel_events`, `version_skills`, `version_delegates`, `task_delegate_versions`).
4. **Foreign-Key Index Coverage + Bounded SQLSTATE Retry:** Index all hot FK columns (`runs(task, seq)`, `messages(task, seq)`, `messages(run)`, `tool_calls(run, seq)`, `model_calls(run)`, `run_events(run, seq)`, `channel_cursors(channel)`, `channel_events(deferred_task) WHERE deferred_prompt IS NOT NULL`, `mcp_waits(task)`, `pending_tool_writes(task)`), and wrap queue/lease boundaries in bounded jittered retries (3 attempts, `25–120ms`) on PostgreSQL transient SQLSTATEs `40P01` (`DeadlockDetected`), `40001` (`SerializationFailure`), `55P03` (`LockNotAvailable`), `53300` (`TooManyConnections`), and transient connection drops.

### 7. Lease-Isolated Shared PostgreSQL Checkpointing (`AsyncPostgresSaver`)

**Choice:**
- Replace `AsyncSqliteSaver` and local `branch_file` `.sqlite3` copies (`src/agentos/deep_execution.py:78-90`) with **`AsyncPostgresSaver`** (`langgraph.checkpoint.postgres.aio.AsyncPostgresSaver`) over an `AsyncConnectionPool` (`autocommit=True, prepare_threshold=0, row_factory=dict_row`).
- Scope each execution lease's LangGraph `configurable["thread_id"]` to `f"{run['thread_id']}:{run['lease']}"`. When `previous = run["checkpoint_ref"]` is present (`src_tid = f"{run['thread_id']}:{previous['lease']}"`), clone all rows for `src_tid` across `checkpoints`, `checkpoint_blobs`, and `checkpoint_writes` (preserving all nested parallel `SubAgent` `checkpoint_ns` namespaces and `pending_writes`) to `dst_tid` in one server-side PostgreSQL transaction before invoking the graph.
- When `Store.finish` commits a new accepted terminal checkpoint on an idle thread (and no `failed_checkpoint_ref` points to the superseded lease), prune unreferenced older `thread_id:<old_lease>` branches from `checkpoints`, `checkpoint_blobs`, and `checkpoint_writes`.

### 8. Lossless, Conflict-Detecting SQLite Importer (`agentos import-sqlite`) and `docs/DATABASE.md`

**Choice:**
- Implement `src/agentos/sqlite_import.py` (`uv run agentos import-sqlite <sqlite-file>`):
  1. **Schema-only preparation (`PG-01`):** Call `Store.initialize_schema()` (never `Store.initialize()`), leaving an unseeded target database empty prior to import.
  2. **Pre-flight integrity, encryption-key, & completeness validation (`PG-01`, `PG-02` & `PG-13`):** Open `<sqlite-file>` read-only (`?mode=ro`) and check **before writing any PostgreSQL rows**:
     - Reject if any source `runs` row is actively `state = 'running'` or any `event_channels` row holds an active `lease IS NOT NULL` (require stopping legacy Workers cleanly before cutover).
     - Validate **every** active non-empty Fernet ciphertext across all 6 encrypted columns (`model_connection_revisions.secret`, `event_channels.secret` where `error IS DISTINCT FROM 'channel_secret_invalid'`, `mcp_servers.client_secret`, `mcp_servers.shared_secret`, `mcp_credentials.secret`, and `mcp_consents.verifier` where `length(verifier) > 0`, excluding invalidated empty `X''` consent markers) with the configured `AGENTOS_CREDENTIAL_KEY`. If any row fails decryption (mixed keys, wrong key, or corrupted ciphertext), abort pre-flight reporting **only** `(table, primary_key, column)`—never logging keys or ciphertexts!
     - Discover all reachable checkpoint references across **all three live dependency roots**: (a) every `thread_checkpoints.checkpoint_ref`, (b) every latest-failed-run `failed_checkpoint_ref` for tasks currently in `tasks.status = 'failed'` where `failed_checkpoint_ref IS NOT NULL`, and (c) **every already-queued rerun** (`runs.mode = 'rerun'` and `runs.state = 'queued'`): first verify the queued rerun resolves to an existing prior `state = 'failed'` source run on the same task (`$.resumed_from_run` in the rerun's `queued` event or the latest prior `state = 'failed'` run with `seq < rerun.seq`; abort if no prior failed source run exists). If that source failed run failed **before** graph execution (e.g., a pre-graph router `503` failure preserving `pending_routes`, or an initial pre-checkpoint model failure) so its `failed_checkpoint_ref` is `NULL`, **permit** it without requiring a failed-run `.sqlite3` checkpoint file; if its `failed_checkpoint_ref` is **non-NULL**, add that `(thread_id, lease)` to the required checkpoint set! Verify every required `<sqlite-dir>/<sqlite-name>.checkpoints/<thread_id>/<lease>.sqlite3` file exists and is readable; if any required checkpoint file is missing, list all affected `(task_id, thread_id, lease)` and abort without modifying PostgreSQL!
     - Pre-verify `pg_get_serial_sequence(table, col)` returns non-null for all 12 sequence-backed columns (`PG-04`, `PG-09`, `PG-14`).
     - Pre-scan `SELECT MIN(created), MAX(created) FROM run_events` and provision all required UTC monthly `run_events_yYYYYmMM` partitions (`PG-06`).
  3. **Atomic full-table transfer with row-value conflict detection (`PG-01`, `PG-02`, `PG-03` & `PG-16`):** Inside a single PostgreSQL transaction, migrate **all** tables in topological FK order—explicitly including `pending_routes`, `mcp_waits`, `mcp_consents`, `mcp_view_choices`, `thread_checkpoints`, `pending_tool_writes`, `model_cooldowns`, and historical `delegation_batches` / `delegation_questions` / `delegated_tasks` alongside core workspace/model/skill/agent/MCP/channel/task/run/message/receipt/event tables—preserving SQLite `rowid` insertion order on explicit `seq` columns and backfilling the new durable `runs` (`attempts`, `first_started_at`, `question_id`, `answered_interrupt_id`, `rubric`, `has_rubric`, `error_code`, `failed_checkpoint_ref`, `resumed_from_run`, `requests_logged`), `thread_checkpoints` (`question_id`, `question_options`, `pending_questions`), and **`run_model_requests(run, model, count)`** structures from the source SQLite `run_events`:
     - On primary-key match in PostgreSQL, compare every normalized column against the existing PostgreSQL row: if identical (exact idempotent re-run of the same source snapshot), skip; if **any** column differs (e.g., target DB was pre-seeded with a different `owner` account/password or modified `general` v1 instructions), raise `ImportConflictError(table, pk)` and roll back the entire transaction! Also reject if target `workspaces`/`users` already contain extra conflicting workspace accounts not in the source.
  4. **Lossless checkpoint migration into `AsyncPostgresSaver` (`PG-02`):** For every reachable `(thread_id, lease)` `.sqlite3` checkpoint file (including source failed checkpoints of already-queued reruns), read all namespaces (`checkpoint_ns`), checkpoints, channel blobs, metadata, and `pending_writes` from the SQLite checkpoint database and persist them into PostgreSQL's `checkpoints`, `checkpoint_blobs`, and `checkpoint_writes` tables under `thread_id = f"{thread_id}:{lease}"` (verifying idempotency on re-run) so interrupted `ask_user`, parallel `SubAgent` questions, personal MCP `mcp_waits`, failed-node `Rerun`, and pre-queued `Rerun` resume seamlessly after the old SQLite directory is removed!
  5. **Transactional sequence watermark synchronization (`PG-04`, `PG-09` & `PG-14`):** Unlike `setval()`—which modifies sequence heap pages non-transactionally and cannot be undone by `ROLLBACK`—synchronize all 12 owned sequences (`runs.seq`, `messages.seq`, `tool_calls.seq`, `run_events.seq`, `model_connection_revisions.revision`, `users.seq`, `agents.seq`, `model_calls.seq`, `plugin_wheels.seq`, `plugin_installs.seq`, `channel_events.seq`, `mcp_waits.seq`) at the end of the single import transaction by pre-computing target watermarks after all row checks pass, acquiring `LOCK TABLE <table> IN EXCLUSIVE MODE`, and executing transactional `ALTER SEQUENCE <seq> RESTART WITH <max_val + 1>` whenever `MAX(col) IS NOT NULL` (never decreasing an already higher watermark). Because `ALTER SEQUENCE ... RESTART WITH ...` is transactional in PostgreSQL, any failure mid-way through sequence synchronization rolls back **both** business rows and every sequence's next allocated value atomically!
- Publish **`docs/DATABASE.md`** (in English, linked from `README.md` and `AGENTS.md`) documenting the complete schema, durable recovery columns, UTC monthly partitioning and online `DETACH CONCURRENTLY` runbook, `FOR UPDATE OF t, r SKIP LOCKED` and lease-expiry fencing, canonical lock hierarchy and deadlock prevention rules, pool sizing, `agentos_test` / `agentos_dev` / `agentos_uat` isolation, and `agentos import-sqlite` procedure.

## Risks / Trade-offs

- **[Risk] Test suite speed across 240+ backend tests, 72 UI tests, and subprocess acceptance scripts** → **Mitigation:** Per-test disposable schemas inside `agentos_test` on localhost avoid `CREATE DATABASE` overhead while isolating every test and subprocess acceptance script cleanly.
- **[Risk] Importing a workspace with a mismatched or mixed `AGENTOS_CREDENTIAL_KEY`** → **Mitigation:** `agentos import-sqlite` validates **every** active non-empty Fernet ciphertext across `model_connection_revisions.secret`, `event_channels.secret`, `mcp_servers.client_secret`, `mcp_servers.shared_secret`, `mcp_credentials.secret`, and `mcp_consents.verifier` (skipping invalidated empty `X''` consent markers) before writing to PostgreSQL, reporting only `(table, primary_key, column)` on `credential_key_mismatch` and never printing secret keys or ciphertexts (`PG-13`).
- **[Risk] Rehearsal Worker replaying queued runs or Channel polls against real external services (`PG-15`)** → **Mitigation:** Executable migration rehearsals (`PGM-05`) MUST run exclusively against synthetic SQLite fixture snapshots pointing to loopback `tests/mcp_fixture.py` endpoints; any pre-cutover check on a real workspace copy runs `import-sqlite` and read-only SQL/UI inspection **without** starting `agentos worker`, and final `agentos_uat` / `agentos_dev` cutover requires permanently stopping all legacy SQLite API and Worker processes before importing and starting the PostgreSQL Worker so every task and Channel poll runs at most once.
- **[Risk] Unbounded growth of historical lease-branched rows in `checkpoints` / `checkpoint_blobs` / `checkpoint_writes`** → **Mitigation:** Prune superseded unreferenced `thread_id:<old_lease>` branches upon clean terminal completion.

## Migration Plan

1. Provision `agentos_test`, `agentos_dev`, and `agentos_uat` on PostgreSQL (`127.0.0.1:5432`).
2. Update `pyproject.toml` / `uv.lock`, implement `src/agentos/db.py` and PostgreSQL `src/agentos/schema.sql` (with durable control columns, `run_model_requests`, all 12 owned sequences including `model_connection_revisions.revision` and `run_events.seq`, and `DEFAULT`-free UTC monthly partitions), port all 16 runtime modules (preserving NULL-safe cache pricing and deduplicated `superseded` late-tool audit receipts) + `AsyncPostgresSaver` lease branching, implement `agentos import-sqlite` (supporting both pre-graph checkpointless queued reruns and mid-graph checkpoint queued reruns, exhaustive ciphertext pre-check, and transactional `ALTER SEQUENCE ... RESTART WITH ...` sync), and write `docs/DATABASE.md`.
3. Update `tests/conftest.py`, `tests/mcp_fixture.py` (adding `/v1/chat/completions`, `/v1/primary/chat/completions`, and `/v1/fallback/chat/completions` plus `reset_counts: true` on `/fixture/model/state`), `tests/acceptance_mcp_skills.py`, and `tests/acceptance_delegation.py` for per-run `agentos_test` schema isolation.
4. Run full automated verification on `agentos_test`, verify fresh-workspace `tests/acceptance.py` on a clean seeded workspace, verify `agentos import-sqlite` + Worker resumption strictly against synthetic loopback fixture snapshots in isolated `agentos_test` schemas (never starting a Worker against a duplicate copy of a live external workspace, and never running `dropdb` against `agentos_dev`), and perform one-way final cutover into empty `agentos_uat` only after stopping legacy SQLite Workers permanently.
