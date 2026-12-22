# postgresql-storage Specification

## Purpose

Persist all AgentOS workspace configuration, task queues, durable recovery state, execution receipts, partitioned event logs, and resumable graph checkpoints in PostgreSQL with row-level concurrency fencing, deadlock prevention, isolated `test`/`dev`/`uat` database lifecycles, and lossless one-time migration from legacy SQLite workspaces.

## Requirements

### Requirement: Persist workspace and checkpoint state in PostgreSQL

The platform SHALL require a PostgreSQL DSN for the API, Workers, and CLI, rejecting SQLite paths and PostgreSQL's `public` schema with explicit configuration errors. Connections without an explicit DSN `search_path` SHALL default to dedicated schema `agentos` (or `AGENTOS_DB_SCHEMA`) without `public` fallback and create it on initialization. Schema creation SHALL be separate from seeding, storing all tables and graph checkpoints in PostgreSQL for stateless cross-host recovery.

#### Scenario: Initialize idempotently and reject legacy SQLite file paths

- **WHEN** an operator runs workspace initialization twice against a PostgreSQL database (targeting the default dedicated `agentos` schema or a configured non-`public` schema), starts the API or Worker with `AGENTOS_DB` pointing to a `.sqlite3` file path instead of a `postgresql://` DSN, or configures `public` via `AGENTOS_DB_SCHEMA=public` or DSN `search_path`
- **THEN** the first initialization creates the dedicated non-`public` schema (`CREATE SCHEMA IF NOT EXISTS`), its tables/partitions/checkpoints, and seeds the initial account and default Agent while leaving `public` empty, the second initialization succeeds idempotently while preserving existing accounts, Agent versions, and thread history, and a legacy SQLite path or `public` schema configuration fails fast at startup with a clear configuration error.

#### Scenario: Resume and rerun checkpoints across Workers without shared local files

- **WHEN** Worker A runs in an isolated working directory with zero shared local checkpoint files, pauses a thread on `ask_user` or personal MCP authorization (or fails mid-graph after completing tool calls), and Worker B on a separate working directory claims the resumed reply or rerun
- **THEN** Worker B loads the persisted graph checkpoint directly from PostgreSQL and completes the turn or rerun without re-executing completed tool calls or accessing Worker A's filesystem.

### Requirement: Isolate test, development, and UAT database environments

The deployment and test harness SHALL separate `agentos_test` (automated `pytest` and acceptance subprocesses using disposable per-run schemas), `agentos_dev` (pre-archive development and verification), and `agentos_uat` (post-archive stable validation), and automated test fixtures SHALL refuse to create or drop test schemas when pointed at any database not designated for testing.

#### Scenario: Run concurrent automated tests and acceptance scripts in isolated disposable schemas

- **WHEN** two automated test workers or standalone acceptance scripts (`acceptance_mcp_skills.py`, `acceptance_delegation.py`) execute against `agentos_test` concurrently
- **THEN** each test or script provisions and tears down its own isolated PostgreSQL schema (`search_path`) across its API and Worker processes without colliding on rows, sequences, or checkpoints, leaving zero leftover test schemas on clean exit.

#### Scenario: Block destructive test fixture resets against non-test databases

- **WHEN** an automated test suite or acceptance fixture is invoked with the test database URL pointing to `agentos_dev` or `agentos_uat` (without a `_test` database suffix)
- **THEN** the test harness aborts before executing any `CREATE SCHEMA`, `DROP SCHEMA`, or `TRUNCATE` statement, leaving `agentos_dev` and `agentos_uat` untouched.

### Requirement: Claim concurrent work without blocking or deadlocking Workers

Workers and Channel pollers SHALL claim eligible queued runs and due polling channels using non-blocking row-level locking (`FOR UPDATE SKIP LOCKED`), acquire multi-table locks in a deterministic parent-before-child order under bounded lock timeouts, release database transactions before awaiting external network calls, and fence all run and Channel commits (including cursor, error, and backoff updates) on active non-expired lease ownership.

#### Scenario: Multiple Workers claim distinct queued runs and channels concurrently

- **WHEN** five Workers simultaneously poll a PostgreSQL queue containing five ready tasks (plus a locked task undergoing an enqueue mutation) and two due GitHub Channels
- **THEN** Workers skip locked parent tasks and busy sibling rows without blocking, each ready run and due Channel is claimed by at most one Worker, zero duplicate runs or duplicate GitHub polls execute, and database sessions remain idle while model and MCP HTTP requests are in flight.

#### Scenario: Fence out expired or replaced leases and survive transient lock contention

- **WHEN** a run or Channel poller lease expires by wall-clock time (even before another Worker claims it), is replaced by another Worker, or is cleared by an administrator Channel edit or PAT rotation before commit—including when a late physical tool result arrives on the expired or replaced run lease—or two transactions hit a transient PostgreSQL deadlock (`40P01`) or serialization conflict (`40001`)
- **THEN** the expired or stale lease holder commits zero task/run state, message, checkpoint, cursor, Channel event, error, or backoff changes, any late physical tool result is recorded at most once as a deduplicated `superseded` audit receipt without entering model context or deliverable evidence, and transient deadlock or serialization errors roll back cleanly and recover on bounded retry without crashing the Worker.

### Requirement: Partition high-volume append-only event storage by time range

The schema SHALL partition `run_events` by UTC month (`RANGE (created)`) without a `DEFAULT` partition so online `DETACH PARTITION ... CONCURRENTLY` works, creating target partitions automatically before writes. Runtime recovery state and per-model request metering SHALL live in durable non-partitioned tables/columns, and pruning SHALL skip partitions referenced by active tasks, active runs, or unconsumed interrupts while detaching terminal history.

#### Scenario: Route execution events across monthly partitions and support online detachment

- **WHEN** runs record `run_events` across multiple UTC monthly boundaries (including a completed task where one model request timed out without a receipt before a retry succeeded) and an operator detaches an expired historical partition (`DETACH PARTITION ... CONCURRENTLY`) whose tasks are all terminal while current-month runs are actively executing
- **THEN** target monthly partitions are created automatically before writes, online detachment succeeds without locking active current-month writes, and workspace, task, and per-model usage continue to report exact recorded model-request counts, `requests_complete` coverage, and NULL-safe ordinary-vs-cached input cost estimates after the historical event partition is dropped.

#### Scenario: Preserve cross-month waiting, rerun, and attempt-limit state across partition pruning

- **WHEN** a thread entered `waiting` (including multiple parallel subagent questions answered out of order across Worker restarts), failed with a rerunnable checkpoint, or consumed two of three run attempts in a prior month—alongside another prior-month thread that asked questions and then completed—and the partition cleaner runs in the current month
- **THEN** the partition cleaner detaches expired partitions containing only terminal tasks (ignoring historical `waiting` runs whose interrupts were already consumed) while skipping any partition still referenced by an active task or unconsumed interrupt, and durable task/run/checkpoint columns preserve parallel question interrupt mappings, failed-checkpoint rerun capability, and the three-attempt ceiling without regression.

### Requirement: Import an existing SQLite workspace into PostgreSQL

The CLI SHALL provide an atomic, idempotent `agentos import-sqlite <sqlite-path>` command that initializes only the PostgreSQL schema without pre-seeding rows, validates every active non-empty Fernet ciphertext (reporting only record locations on failure), rejects active leases or missing reachable checkpoints (including queued reruns), migrates all workspace, wait/route, history, and checkpoint data, rolls back on row conflicts, and transactionally synchronizes all owned sequences.

#### Scenario: Migrate a populated SQLite workspace with active waits, routes, and rerunnable checkpoints

- **WHEN** an operator runs `agentos import-sqlite` (using the source workspace's `AGENTOS_CREDENTIAL_KEY`) against an empty PostgreSQL database from a SQLite snapshot containing a customized `owner` login and `general` v1 Agent, encrypted credentials, skills, Channels, timeout-plus-retry metering history, a pre-graph router failure already queued for rerun (`failed_checkpoint_ref` null), a parallel-question wait, a personal MCP wait, a failed rerunnable checkpoint, and an already-queued mid-graph rerun (`failed_checkpoint_ref` non-null)—and then repeats the import, edits an imported model connection, or tests a missing referenced checkpoint file, mismatched key, or conflicting pre-seeded target
- **THEN** the first import transfers all rows, durable request counts, and reachable checkpoints so source accounts log in and waiting, pre-graph router-rerun, and mid-graph checkpoint-rerun threads resume in PostgreSQL without accessing the old SQLite directory; subsequent model connection edits and new events/messages/runs allocate revision and sequence numbers strictly above imported maximums; the identical second run produces zero duplicate writes; and missing referenced checkpoint files, mismatched keys, mid-sync errors, or conflicting target rows abort and roll back both table rows and sequence values cleanly without leaking secrets.

### Requirement: Isolate per-Agent thread checkpoints and claim parallel peer runs safely

Schema bootstrap and `agentos import-sqlite` SHALL provision `task_agents` (skipping unassigned `task_assign` routes), `task_work_items`, per-run `pending_routes`, LangGraph's `store` table (in the non-`public` schema), and composite `thread_checkpoints(task, agent_id)`, preserving historical specialist rows without runtime specialist execution. Workers SHALL claim peers concurrently across earlier-stage barriers via `FOR UPDATE SKIP LOCKED` while serializing same-`(task, agent_id)` runs.

#### Scenario: Upgrade pre-existing threads and initialize shared store tables in non-public schemas

- **WHEN** `Store.initialize_schema()` runs against a fresh schema and an upgraded schema (containing waiting tasks, historical specialist rows, failed reruns, and an unassigned `pending_routes` task), and `agentos import-sqlite` runs twice against a legacy SQLite workspace containing active waits, historical specialist records, a pending route, and a failed rerunnable checkpoint
- **THEN** bootstrap and import keep `public` empty, upgrade/import composite `(task, agent_id)` checkpoints and historical speaker/agent attribution losslessly and idempotently on the second pass without enabling runtime workspace specialist execution, leave unassigned `pending_routes` tasks out of `task_agents` until `bind_route` selects the winning Agent, and resume legacy `thread_id:lease` and per-Agent `thread_id:agent_id:lease` checkpoints cleanly.

#### Scenario: Claim parallel peer Agent runs concurrently while serializing same-Agent turns

- **WHEN** a multi-Agent thread commits a Stage-0 parallel batch for `(task_1, agent_a)` (`seq 101`) and `(task_1, agent_b)` (`seq 102`), an expired-lease takeover or pending interrupt answer plus a newer queued run for `(task_1, agent_a)`, and a Stage-1 dependent work item for `(task_1, agent_c)`, while three Workers poll simultaneously
- **THEN** `(task_1, agent_a)` and `(task_1, agent_b)` claim concurrently (higher `seq` within Stage 0 is never blocked by lower `seq` in the same stage), same-`(task, agent_a)` runs prioritize lease takeover and matching interrupt answers ahead of newer queued `(task_1, agent_a)` runs in FIFO order, Stage-1 `agent_c` waits strictly on `stage_index < 1` completion, and expired leases commit zero state, checkpoint, or `/shared/` `store` writes.
