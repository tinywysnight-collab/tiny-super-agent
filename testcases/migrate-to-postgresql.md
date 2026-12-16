# Manual End-to-End Test Cases — `migrate-to-postgresql`

These cases verify the PostgreSQL storage cutover, three-tier database isolation (`agentos_test`, `agentos_dev`, `agentos_uat`), schema-vs-seed separation, `FOR UPDATE OF t, r SKIP LOCKED` concurrency and wall-clock lease fencing, `DEFAULT`-free UTC monthly `run_events` partitioning with online `DETACH CONCURRENTLY` and durable cross-month state preservation, shared stateless `AsyncPostgresSaver` checkpoint recovery, and lossless conflict-detecting `agentos import-sqlite` workspace + checkpoint migration.

## Shared Setup

1. Ensure PostgreSQL 16+ is running on `127.0.0.1:5432`, create the three isolated databases, and configure dedicated schema `agentos` as the default `search_path` on `agentos_dev` and `agentos_uat` (`public` is never used):
   ```sh
   createdb -h 127.0.0.1 -p 5432 agentos_test
   createdb -h 127.0.0.1 -p 5432 agentos_dev
   createdb -h 127.0.0.1 -p 5432 agentos_uat
   psql -h 127.0.0.1 -p 5432 -d agentos_dev -c "CREATE SCHEMA IF NOT EXISTS agentos; ALTER DATABASE agentos_dev SET search_path TO agentos;"
   psql -h 127.0.0.1 -p 5432 -d agentos_uat -c "CREATE SCHEMA IF NOT EXISTS agentos; ALTER DATABASE agentos_uat SET search_path TO agentos;"
   ```
2. For clean-slate tests (`PGM-01` through `PGM-04`), export a Fernet master key and PostgreSQL DSNs in your private shell (never commit credentials or record secret values in verification reports; for `PGM-05`, use the **existing** `AGENTOS_CREDENTIAL_KEY` of the source SQLite workspace):
   ```sh
   uv sync --locked
   export AGENTOS_CREDENTIAL_KEY="$(uv run python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
   export AGENTOS_TEST_DB_URL="postgresql://<user>:<password>@127.0.0.1:5432/agentos_test"
   export AGENTOS_DB="postgresql://<user>:<password>@127.0.0.1:5432/agentos_dev"
   export AGENTOS_USER="owner"
   export AGENTOS_PASSWORD="dev-only-password"
   ```
3. Consult `docs/DATABASE.md` for schema, lock-hierarchy, and partition maintenance reference commands.

---

## PGM-01 — PostgreSQL initialization, legacy SQLite path rejection, Fernet `BYTEA` storage, and `test`/`dev`/`uat` schema isolation

- **Spec scenarios**:
  - *Initialize idempotently and reject legacy SQLite file paths* (`postgresql-storage`)
  - *Run concurrent automated tests and acceptance scripts in isolated disposable schemas* and *Block destructive test fixture resets against non-test databases* (`postgresql-storage`)
  - *Use an encrypted credential from a replacement Worker* (`model-connections`)
- **Prerequisites & role**: Shared setup completed; acting as operator and workspace `owner`.
- **Actions**:
  1. Run `AGENTOS_DB=.agentos/workspace.sqlite3 uv run agentos init`, `AGENTOS_DB=.agentos/workspace.sqlite3 uv run agentos worker`, and `AGENTOS_DB_SCHEMA=public uv run agentos init` (as well as `AGENTOS_DB="${AGENTOS_DB}?options=-csearch_path%3Dpublic" uv run agentos init`).
  2. Restore `AGENTOS_DB` to the `agentos_dev` PostgreSQL DSN (leaving `AGENTOS_DB_SCHEMA` unset so it defaults to `agentos`) and run `uv run agentos init` twice in succession.
  3. Start `uv run agentos serve --port 5184`, sign in at `http://127.0.0.1:5184/` as `owner`, open **Platform → Models**, save a model connection `Primary Fixture` with endpoint `http://127.0.0.1:5190/v1`, model `glm-fixture`, API key `sk-pg-secret-test`, and rates (`1.40` / `0.26` / `4.40`), and run `SELECT current_schema(), (SELECT count(*) FROM pg_tables WHERE schemaname = 'public') AS public_tables, pg_typeof(secret), left(encode(secret, 'escape'), 8) FROM agentos.model_connection_revisions;` in `psql` against `agentos_dev`.
  4. Invoke the test safety guard with `AGENTOS_TEST_DB_URL` pointed at `agentos_dev` (`AGENTOS_TEST_DB_URL="$AGENTOS_DB" uv run pytest tests/test_postgresql_storage.py -k guard`).
  5. Restore `AGENTOS_TEST_DB_URL` to `agentos_test`, run two concurrent pytest/acceptance processes (`uv run python tests/acceptance_mcp_skills.py` and `uv run python tests/acceptance_delegation.py`) in parallel against `agentos_test`, then inspect `SELECT nspname FROM pg_namespace WHERE nspname LIKE 'test_%';` in `agentos_test` and confirm `Primary Fixture` remains intact in `agentos_dev`.
  6. *(Live-provider acceptance, separate from custom-snapshot `PGM-05`)* Against a **fresh seeded workspace** (e.g., an isolated schema on `agentos_dev` where `General Agent` retains its default seeded name and configuration, with a live model connection configured), start API + Worker on port `5184` and run `uv run python tests/acceptance.py http://127.0.0.1:5184`.
- **Expected results**:
  - Step 1 fails fast with a non-zero exit and an explicit configuration error both for `.sqlite3` paths (creating zero `.sqlite3` files) and for `public` schema configurations (`AGENTOS_DB_SCHEMA=public` or `-csearch_path=public`).
  - Step 2 automatically creates/uses dedicated schema `agentos` and succeeds on both runs idempotently while preserving `owner` and `General Agent` and keeping `public` completely empty (`public_tables = 0`).
  - Step 3 confirms `current_schema()` is `agentos`, `public_tables = 0`, and `secret` has PostgreSQL type `bytea` starting with Fernet prefix `gAAAA...` (never plaintext).
  - Step 4 aborts immediately before executing any `CREATE SCHEMA`, `DROP SCHEMA`, or `TRUNCATE`, leaving `agentos_dev` unmodified.
  - Step 5 passes both concurrent suites in isolated `test_<uid>` schemas and leaves zero `test_%` schemas behind in `agentos_test`.
  - Step 6 passes end-to-end live acceptance on the fresh seeded workspace without colliding with customized imported snapshots.
- **Evidence to record**: `.sqlite3` rejection message, `pg_typeof(secret)` (`bytea`), safety-guard abort output against `agentos_dev`, empty `test_%` namespace query after parallel `agentos_test` execution, and fresh-workspace `tests/acceptance.py` pass (or separate note if external provider credentials are offline).

---

## PGM-02 — `FOR UPDATE OF t, r SKIP LOCKED` non-blocking claim, wall-clock Run/Channel lease fencing, quota failover, and deadlock retry

- **Spec scenarios**:
  - *Multiple Workers claim distinct queued runs and channels concurrently* and *Fence out expired or replaced leases and survive transient lock contention* (`postgresql-storage`)
  - *SQLite contention during queue or lease operations* (`task-conversations`)
  - *Sibling Workers skip a quota-exhausted connection and use fallback* (`model-connections`)
- **Prerequisites & role**: Continuing on `agentos_dev` as `owner`. Start the deterministic local model/GitHub/MCP fixture in a separate terminal:
  ```sh
  uv run python tests/mcp_fixture.py --port 5190
  ```
  Configure two model connections in **Platform → Models**: `Primary Fixture` (`http://127.0.0.1:5190/v1/primary`, model `glm-primary`) and `Fallback Fixture` (`http://127.0.0.1:5190/v1/fallback`, model `glm-fallback`), so the OpenAI client posts to `/v1/primary/chat/completions` and `/v1/fallback/chat/completions` on `tests/mcp_fixture.py` (which also serves default `/v1/chat/completions`). Bind `General Agent` to `Primary Fixture` with `Fallback Fixture` selected under **Fallback model connection**, publish a test Skill (`demo-skill`) and bind it plus the OAuth MCP fixture server to `General Agent`.
- **Actions**:
  1. Configure a 3-second response delay and zero counters on `Primary Fixture` via `curl -sX POST http://127.0.0.1:5190/fixture/model/state -H 'content-type: application/json' -d '{"reset_counts": true, "primary": {"status": 200, "delay_ms": 3000, "reply": "ok"}}'`. Start 5 independent `AGENTOS_GITHUB_TEST_API=http://127.0.0.1:5190 uv run agentos worker` processes against `agentos_dev`.
  2. Configure 2 due GitHub Channels watching `demo/billing` and `demo/docs` against `http://127.0.0.1:5190`, and simultaneously open a `psql` session holding a `BEGIN; SELECT id FROM tasks WHERE id = '<oldest_task_id>' FOR UPDATE;` lock on one queued task while submitting 5 additional ready tasks (`POST /api/tasks`, verifying ordinary pre-request `model_recovery` cooldown lookup, `skills` `JSONB` file reading, and personal MCP OAuth callback resume via `mcp_oauth`). Verify the 5 Workers immediately skip the locked task and claim the 5 ready tasks in parallel without blocking; then `COMMIT;` the `psql` session and confirm the previously locked task is claimed and completed **exactly once**.
  3. During the 3-second model wait in Step 2, query `SELECT state, count(*) FROM pg_stat_activity WHERE datname = 'agentos_dev' GROUP BY state;` to confirm zero sessions sit in `idle in transaction` during external HTTP calls.
  4. Test **all four Channel lease-fencing cases** and **late Run tool-receipt fencing (`PG-18`)** (`tests/test_postgresql_storage.py` and `psql`):
     - For Channels: (a) lease expired by wall-clock (`lease_until < now`) **before** any other Worker reclaims and overwrites `lease`, (b) lease already reclaimed by Worker 2, (c) Channel paused/edited via `PUT /api/channels/{id}`, and (d) PAT rotated (`secret_revision` changed) while a `401` poll was in flight — verify `_commit_poll`, `_record_error`, and `_backoff` commit **zero** cursor, event, task, error, or `next_due` changes.
     - For Runs (`PG-18`): simulate a stale Worker delivering a late physical `Store.tool_call` callback (both immediately after wall-clock `lease_until < now` and after replacement Worker 2 has claimed the run), and repeat the duplicate `(run, model_turn, call_id)` callback; verify `Store.tool_call` returns `False`, commits **zero** run-state/message/checkpoint/file-evidence changes, and records **exactly one** deduplicated `tool_calls` audit receipt with `status = 'superseded'` that does not enter Worker 2's model context!
  5. **Reset fixture request counters** while switching `Primary Fixture` to quota-exhausted `429` (`curl -sX POST http://127.0.0.1:5190/fixture/model/state -H 'content-type: application/json' -d '{"reset_counts": true, "primary": {"status": 429, "body": {"error": {"message": "insufficient_quota"}}}, "fallback": {"status": 200, "delay_ms": 0, "reply": "served by fallback"}}'`), dispatch two consecutive tasks across the 5 Workers, inspect `GET http://127.0.0.1:5190/fixture/model/state` request counters, verify NULL-safe cache-discount metering (`PG-17`: `cached_input = NULL` vs `0` vs partial vs full hit against configured `input_rate = 2.00` / `cached_rate = 0.20`), and run the controlled PostgreSQL `40P01` (`DeadlockDetected`) / `40001` (`SerializationFailure`) retry test in `tests/test_postgresql_storage.py`.
- **Expected results**:
  - Workers skip locked parent `tasks` rows and locked sibling `runs` rows immediately (`FOR UPDATE OF t, r SKIP LOCKED`), executing each ready task and due Channel once with zero `idle in transaction` connections during HTTP I/O.
  - All four Channel lease-fencing cases (including expired-but-unreplaced `lease_until < now`) roll back cleanly with zero cursor/event/task/error/`next_due` mutations, while stale-lease `Store.tool_call` callbacks return `False` and persist exactly one deduplicated `status = 'superseded'` audit receipt without polluting replacement model context.
  - Worker 1 records `model_cooldowns` on `Primary Fixture` (`primary` request counter `= 1`) and fails over to `Fallback Fixture`; Task 2 on a sibling Worker skips `Primary Fixture` completely (`primary` counter remains `1`, `fallback` counter `= 2`, `model_cooldown` + `model_fallback` recorded). Receipts with `cached_input = NULL` charge `100%` of known `input` at ordinary `input_rate` (`$2.00` per 1M, never `$0.20` cached rate) and keep `cached_input` unreported. Injected `40P01` / `40001` errors recover cleanly on retry.
- **Evidence to record**: Skip-locked claim timing while oldest task is locked in `psql`, `pg_stat_activity` state counts, zero-mutation Channel lease assertions + single `superseded` late-tool receipt check, fixture request counters (`primary=1, fallback=2`), NULL-cache `$2.00` vs `$0.20` cost check, and `40P01`/`40001` retry test pass.

---

## PGM-03 — `DEFAULT`-free UTC monthly `run_events` partitioning, online `DETACH CONCURRENTLY`, and cross-month durable state preservation

- **Spec scenarios**:
  - *Route execution events across monthly partitions and support online detachment* and *Preserve cross-month waiting, rerun, and attempt-limit state across partition pruning* (`postgresql-storage`)
- **Prerequisites & role**: Continuing on `agentos_dev` (reset `Primary Fixture` to `{"delay_ms": 0, "reply": "ok"}`) as operator and `owner`.
- **Actions**:
  1. Compute exact UTC months for **three** and **two** months prior to current UTC (`PREV3_TAG`/`PREV3_EPOCH` and `PREV2_TAG`/`PREV2_EPOCH`) and inspect attached partitions of `run_events` in `psql` (`pg_inherits`). Confirm **no `DEFAULT` partition exists** and `pg_get_serial_sequence('run_events', 'seq')` returns the owned sequence.
  2. Populate **two distinct historical UTC monthly partitions** to verify active-vs-historical `waiting` pruning (`PG-12`) without contradiction:
     - In **`PREV3_TAG` (3 UTC months ago — all tasks now terminal)**:
       - **Task C**: A thread that previously paused on two parallel questions (`Q2` answered first, then `Q1`), leaving two historical `runs` rows with `state = 'waiting'` followed by a final `state = 'completed'` run (`tasks.status = 'completed'`, `tasks.question_id = NULL`, `thread_checkpoints.interrupt_id = NULL`), where the final run experienced **one model timeout without a receipt followed by one successful retry receipt** (`2` model requests, `1` receipt, `13` total tokens, `requests_complete = true` — `PG-16`);
       - **Task R**: Failed at the rubric/model node with a saved `runs.failed_checkpoint_ref` (`tasks.status = 'failed'`, `can_rerun: true`);
       - **Task A**: Terminal/expired run holding `runs.attempts = 2` (2 of 3 claimed attempts consumed).
     - In **`PREV2_TAG` (2 UTC months ago — contains an active wait)**:
       - **Task W**: Currently `tasks.status = 'waiting'` simultaneously on **two parallel SubAgent questions** (`Q1 -> I1`, `Q2 -> I2`).
  3. Run `prune_run_events_partitions` for a 30-day retention cutoff while a current-month run actively writes `run_events`:
     - Verify **`PREV3_TAG` detaches (`DETACH PARTITION ... CONCURRENTLY`) and drops cleanly** without blocking concurrent current-month writes—proving Task C's historical answered `runs.state = 'waiting'` rows do **not** block monthly pruning!
     - Query workspace usage (`GET /api/usage`), Task C thread usage (`GET /api/threads/{thread}`), and per-model usage **after `PREV3_TAG` is dropped** (`PG-16`): verify all three views **still report exact `model_requests = 2`, `model_calls = 1`, `total = 13`, and `requests_complete = true`** via durable `run_model_requests` and `runs.requests_logged`!
     - Verify **`PREV2_TAG` is skipped** because Task W still has an active unconsumed interrupt.
  4. Verify durable recovery state (`PG-03`) across Worker crashes and pruned partitions:
     - On **Task W**, submit the answer to **`Q2` first**; verify that both before Worker claim and after simulated Worker crash/lease-reclaim mid-turn, replacement Worker resumption targets `I2` (`Command(resume={I2: ...})`), duplicate submission of `Q2` returns `409 stale_question`, and `Q1` remains answerable once the updated checkpoint publishes. Then answer **`Q1`** so Task W completes, re-run `prune_run_events_partitions`, and verify **`PREV2_TAG` now detaches cleanly** too!
     - On **Task R** (whose `PREV3_TAG` `run_events` partition was already dropped in Step 3!), click **Rerun** and verify it resumes via `runs.failed_checkpoint_ref` without repeating completed tools.
     - On **Task A** (whose `PREV3_TAG` `run_events` partition was already dropped in Step 3!), trigger lease reclaim and verify `runs.attempts >= 3` enforces `run_attempts_exhausted`.
- **Expected results**:
  - `pg_get_serial_sequence('run_events', 'seq')` is non-null; dynamic monthly partition creation is idempotent; `ALTER TABLE run_events DETACH PARTITION ... CONCURRENTLY` detaches `PREV3_TAG` online (despite historical `runs.state = 'waiting'` rows on completed Task C) while skipping `PREV2_TAG` until Task W completes.
  - Durable columns on `runs` (`answered_interrupt_id`, `failed_checkpoint_ref`, `attempts`) and `thread_checkpoints` (`pending_questions` retained across enqueue until new checkpoint publish) preserve crash-safe reverse-order parallel question resumption, checkpoint rerun, and the 3-attempt limit even after historical `run_events` partitions are dropped.
- **Evidence to record**: `pg_get_serial_sequence` output, `pg_inherits` listing showing zero `DEFAULT` partition, `PREV3_TAG` online detach + `PREV2_TAG` active-wait skip log, `Q2` crash/reclaim + `Q1` completion + `PREV2_TAG` post-completion detach log, and Task R `Rerun` + Task A `run_attempts_exhausted` receipts after `PREV3_TAG` drop.

---

## PGM-04 — Stateless cross-directory Worker checkpoint resume and failed-node `Rerun` via `AsyncPostgresSaver`

- **Spec scenarios**:
  - *Resume and rerun checkpoints across Workers without shared local files* (`postgresql-storage`)
- **Prerequisites & role**: Three isolated empty working directories (`/tmp/pg-worker-a`, `/tmp/pg-worker-b`, `/tmp/pg-worker-c`) with **zero** shared filesystem directories, all pointing `AGENTOS_DB` to `agentos_dev`.
- **Actions**:
  1. Start Worker A from `/tmp/pg-worker-a`. Dispatch a task with two parallel SubAgents where SubAgent 1 completes its read-only tool call (`call_sub1`) while SubAgent 2 pauses on personal MCP OAuth / `ask_user`.
  2. Stop Worker A and `rm -rf /tmp/pg-worker-a`. Confirm no `.sqlite3.checkpoints` directory exists anywhere.
  3. Start Worker B from `/tmp/pg-worker-b`, authorize/answer SubAgent 2 in the browser, and confirm completion.
  4. Dispatch a `/verify` rubric task on Worker B that completes main-agent tool calls and produces a candidate report before failing at the grader node (`run_turn_limit` or simulated `503`). Stop Worker B (`rm -rf /tmp/pg-worker-b`), start Worker C from `/tmp/pg-worker-c`, and trigger **Rerun** (`POST /api/tasks/{task}/rerun`).
- **Expected results**:
  - Worker B resumes directly from PostgreSQL `checkpoints` / `checkpoint_blobs` / `checkpoint_writes` without re-executing `call_sub1`.
  - Worker C resumes directly from `RubricMiddleware.after_agent` (`ainvoke(None)`) without re-executing main-agent tool calls and delivers the verified report.
- **Evidence to record**: `tool_calls` receipts proving single execution of `call_sub1` and main-agent tools across deleted Worker directories, and verified final report on Worker C.

---

## PGM-05 — Lossless, conflict-detecting `agentos import-sqlite` migration (accounts, routes, waits, parallel checkpoints, reruns, and sequence sync)

- **Spec scenarios**:
  - *Migrate a populated SQLite workspace with active waits, routes, and rerunnable checkpoints* (`postgresql-storage`)
- **Prerequisites & role**:
  - **Synthetic-fixture rehearsal vs. live-cutover isolation (`PG-15`)**:
    - For this executable rehearsal (`PGM-05`), generate `$SOURCE_SQLITE_COPY` (plus `$SOURCE_SQLITE_COPY.checkpoints/`) **strictly as a synthetic SQLite fixture workspace** whose model connections, MCP servers, and GitHub Channels point **exclusively** to the local loopback `tests/mcp_fixture.py` server (`http://127.0.0.1:5190`) using a synthetic fixture `AGENTOS_CREDENTIAL_KEY`—**never** copy a live production/dev workspace containing real external URLs or real API tokens into a rehearsal schema where `agentos worker` will be started!
    - For a pre-cutover dry-run of a real local workspace snapshot, run **only** `agentos import-sqlite` and read-only SQL/UI checks with **zero `agentos worker` processes started**; for actual one-way cutover into empty `agentos_uat` / `agentos_dev`, permanently stop all legacy SQLite API and Worker processes and move the legacy SQLite database offline **before** importing and starting the PostgreSQL Worker, ensuring external endpoints receive zero duplicate requests and each queued task runs at most once.
  - Populate the synthetic `$SOURCE_SQLITE_COPY` fixture with:
    1. Customized `owner` username/password/locale and customized `General Agent` (`general` v1) display name & instructions;
    2. Loopback-pointed (`http://127.0.0.1:5190`) encrypted model connections (with multiple revisions), Skills, MCP servers (`client_secret` + `shared_secret`), user `mcp_credentials`, an active `mcp_consents.verifier` plus an invalidated empty `X''` `mcp_consents.verifier`, GitHub Channels, and a completed thread with `2` model requests / `1` receipt (`PG-16`);
    3. Six in-progress/recoverable threads created before cutover (with `0` active `running` leases): (a) a failed automatic route (`tasks.status = 'failed'`) with 2 candidate Agents in `pending_routes`, (b) **an already-queued pre-graph router `Rerun`** (`PG-02`: initial automatic route failed with HTTP `503` before graph startup so `failed_checkpoint_ref` is `NULL` and `thread_checkpoints` has `0` rows for this task, and **Rerun** was clicked before snapshot so `tasks.status = 'queued'`, `runs.mode = 'rerun'`, and `pending_routes` holds the 2 candidates), (c) a thread waiting on 2 parallel SubAgent `ask_user` questions, (d) a thread waiting on personal MCP authorization (`mcp_waits`), (e) a failed thread (`tasks.status = 'failed'`) with a saved `failed_checkpoint_ref`, and (f) **an already-queued mid-graph checkpoint `Rerun`** (`PG-02`: Turn 1 succeeded at checkpoint A, Turn 2 completed a tool call and failed mid-graph at checkpoint B so `thread_checkpoints` points to A while `failed_checkpoint_ref` holds B, and **Rerun** was clicked before snapshot).
  - **Environment protection rule (`PG-10`)**: **Never** run `dropdb` against `agentos_dev`, `agentos_test`, or `agentos_uat`! Record a pre-test sentinel count in `agentos_dev` (`psql "$AGENTOS_DB" -Atc "SELECT count(*), max(id) FROM tasks;"`), run all conflict/clean import rehearsals inside uniquely named disposable schemas in `agentos_test` (cleaning up only those schemas afterwards), and run real snapshot cutover only against an already-empty `agentos_uat` / `agentos_dev` target (aborting if non-empty).
- **Actions**:
  1. **Pre-flight & conflict-protection checks (in disposable schema `import_conflict_<uid>` inside `agentos_test`)**:
     - Create `SCHEMA_CONFLICT="import_conflict_$(date +%s)"` in `agentos_test` (`psql "$AGENTOS_TEST_DB_URL" -v ON_ERROR_STOP=1 -c "CREATE SCHEMA $SCHEMA_CONFLICT;"`) and export `IMPORT_CONFLICT_DSN="${AGENTOS_TEST_DB_URL}?options=-csearch_path%3D${SCHEMA_CONFLICT}"`.
     - Test mixed/corrupted key rejection (`PG-13`): run `AGENTOS_DB="$IMPORT_CONFLICT_DSN"` with a mismatched `AGENTOS_CREDENTIAL_KEY` (or a fixture copy containing one second-key encrypted row alongside one valid row); confirm `agentos import-sqlite "$SOURCE_SQLITE_COPY"` aborts pre-flight reporting only `(table, pk, column)` without printing keys or ciphertexts.
     - Test missing referenced checkpoint rejection (`PG-02`): on a scratch copy of `$SOURCE_SQLITE_COPY.checkpoints` where thread `(f)`'s non-null failed checkpoint B `.sqlite3` file is deleted, confirm `agentos import-sqlite` aborts pre-flight with zero PostgreSQL rows written.
     - Check the identity of a paused thread's root checkpoint (`PG-02`). Use a fresh synthetic copy for each attempt. Find the row for the referenced checkpoint ID and empty namespace in the lease file. Move that row to namespace `child:1`, change its thread ID to `other`, or replace its serialized checkpoint with an earlier checkpoint from the same thread. Leave the workspace reference unchanged. Run the import into the empty conflict schema after each edit. Record the rejected checkpoint ID and confirm both `tasks` and `checkpoints` remain empty. The automated equivalent is `uv run pytest tests/test_postgresql_storage.py -k mismatched_wait_checkpoint`.
     - Pre-seed `$IMPORT_CONFLICT_DSN` with `AGENTOS_DB="$IMPORT_CONFLICT_DSN" AGENTOS_PASSWORD=wrong-pass uv run agentos init`, then run `AGENTOS_DB="$IMPORT_CONFLICT_DSN" uv run agentos import-sqlite "$SOURCE_SQLITE_COPY"` with the valid fixture `AGENTOS_CREDENTIAL_KEY`. Confirm it aborts with `ImportConflictError` and rolls back cleanly. Also run the mid-sequence-sync failure injection test in `tests/test_postgresql_storage.py` (`PG-14`) to confirm transactional `ALTER SEQUENCE ... RESTART WITH ...` rolls back both rows and sequence watermarks.
  2. **Clean lossless import (in disposable schema `import_clean_<uid>` inside `agentos_test`, without running `agentos init` first)**:
     ```sh
     SCHEMA_CLEAN="import_clean_$(date +%s)"
     psql "$AGENTOS_TEST_DB_URL" -v ON_ERROR_STOP=1 -c "CREATE SCHEMA $SCHEMA_CLEAN;"
     export IMPORT_CLEAN_DSN="${AGENTOS_TEST_DB_URL}?options=-csearch_path%3D${SCHEMA_CLEAN}"
     AGENTOS_DB="$IMPORT_CLEAN_DSN" uv run agentos import-sqlite "$SOURCE_SQLITE_COPY"
     AGENTOS_DB="$IMPORT_CLEAN_DSN" uv run agentos import-sqlite "$SOURCE_SQLITE_COPY"
     ```
  3. **Remove access to the old SQLite files** (`mv "$SOURCE_SQLITE_COPY" "$SOURCE_SQLITE_COPY.off" && mv "$SOURCE_SQLITE_COPY.checkpoints" "$SOURCE_SQLITE_COPY.checkpoints.off"`), reset loopback fixture counters (`POST http://127.0.0.1:5190/fixture/model/state` `{"reset_counts": true}`), start `AGENTOS_DB="$IMPORT_CLEAN_DSN" uv run agentos serve --port 5185` and `AGENTOS_DB="$IMPORT_CLEAN_DSN" AGENTOS_GITHUB_TEST_API=http://127.0.0.1:5190 uv run agentos worker`, and verify:
     - Sign in with the **source** account credentials (and verify `wrong-pass` fails), confirm user locale, `General Agent` customized display name & v1 instructions, decrypted model/MCP/Channel credentials, imported `2` model requests / `1` receipt metering parity (`run_model_requests`), and zero external non-loopback requests (`PG-15`);
     - **Already-queued pre-graph router Rerun (`PG-02` thread `(b)`)**: Confirm the Worker automatically claims thread `(b)` (`failed_checkpoint_ref = NULL`, `pending_routes` preserved), routes across the 2 candidates, and completes the run **exactly once**!
     - **Already-queued mid-graph checkpoint Rerun (`PG-02` thread `(f)`)**: Confirm the Worker automatically claims thread `(f)` (`mode = 'rerun'`) and resumes directly from Turn 2's failed checkpoint B without re-executing Turn 2's pre-failure tool call!
     - Retry thread `(a)` (`pending_routes`), answer thread `(c)` (2 parallel SubAgent questions), complete/decline thread `(d)` (`mcp_waits`), and click **Rerun** on thread `(e)` (`status = 'failed'`);
     - **Model connection revision watermark (`PG-09`)**: In **Platform → Models**, edit an imported model connection and create a new model connection; confirm `model_connection_revisions.revision` allocates strictly increasing IDs above `MAX(imported_revision)` without PK collision while historical `run_model_bindings` preserve their original revision and pricing;
     - Append a new message on an imported thread and verify `runs.seq`, `messages.seq`, `tool_calls.seq`, `run_events.seq`, and `model_connection_revisions.revision` are all strictly greater than imported maximums;
     - Clean up **only** the two disposable schemas (`psql "$AGENTOS_TEST_DB_URL" -c "DROP SCHEMA IF EXISTS $SCHEMA_CONFLICT, $SCHEMA_CLEAN CASCADE;"`) and re-run the `agentos_dev` sentinel query (`SELECT count(*), max(id) FROM tasks;`) to confirm `agentos_dev` was completely untouched!
- **Expected results**:
  - Step 1 rejects mixed/wrong encryption keys (without leaking secrets), rejects missing non-null failed checkpoint files, rejects conflicting pre-seeded rows, and rolls back both table rows and sequence watermarks atomically on failure; Step 2 succeeds (allowing valid checkpointless pre-graph router queued reruns) and produces zero duplicate writes on the second run.
  - Step 3 succeeds against loopback fixtures with the SQLite directory offline and zero external requests: source login/locale/`general` v1 instructions, `run_model_requests` metering, pre-graph router queued `Rerun` `(b)`, mid-graph checkpoint queued `Rerun` `(f)`, `pending_routes` `(a)`, parallel `ask_user` `(c)`, `mcp_waits` `(d)`, failed-task `Rerun` `(e)`, and post-import model-connection edits (`model_connection_revisions.revision`) all work losslessly, each task executes at most once, all sequence watermarks advance monotonically, and `agentos_dev` sentinel data remains intact.
- **Evidence to record**: Redacted `(table, pk, column)` key-mismatch error, missing-checkpoint pre-flight abort, conflict & mid-sequence-sync rollback verification, row-count parity after 1st/2nd import, loopback-only continuation receipts for all 6 stateful threads (including pre-graph router rerun `(b)` and mid-graph checkpoint rerun `(f)`) with SQLite directory offline, post-import `model_connection_revisions.revision` + `run_events.seq` watermark checks, and unchanged `agentos_dev` sentinel query.
