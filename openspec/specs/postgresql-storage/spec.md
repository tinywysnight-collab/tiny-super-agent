# postgresql-storage Specification

## Purpose

Persist all AgentOS workspace configuration, task queues, durable recovery state, execution receipts, partitioned event logs, and resumable graph checkpoints in PostgreSQL with row-level concurrency fencing, deadlock prevention, isolated `test`/`dev`/`uat` database lifecycles, and non-destructive compatibility with previously imported workspace schemas.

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

Workers and Channel pollers SHALL claim eligible queued runs and due polling channels using `FOR UPDATE SKIP LOCKED`, acquire multi-table locks top-down under bounded lock timeouts, release database transactions before awaiting external network calls, and fence all run, graph checkpoint, and Channel commits on active non-expired lease ownership without cloning checkpoint history across leases.

#### Scenario: Multiple Workers claim distinct queued runs and channels concurrently

- **WHEN** five Workers simultaneously poll a PostgreSQL queue containing five ready tasks (plus a locked task undergoing an enqueue mutation) and two due GitHub Channels
- **THEN** Workers skip locked parent tasks and busy sibling rows without blocking, each ready run and due Channel is claimed by at most one Worker, zero duplicate runs or duplicate GitHub polls execute, and database sessions remain idle while model and MCP HTTP requests are in flight.

#### Scenario: Fence out expired or replaced leases and survive transient lock contention

- **WHEN** a run or Channel poller lease expires by wall-clock time (even before another Worker claims it), is replaced by another Worker, or is cleared by an administrator Channel edit or PAT rotation before commit—including when a late LangGraph checkpoint/write flush or late physical tool result arrives on the expired or replaced run lease, or when a failed attempt mutates pending checkpoint writes before a subsequent turn or answer resumes an earlier baseline checkpoint—or two transactions hit a transient PostgreSQL deadlock (`40P01`) or serialization conflict (`40001`)
- **THEN** the expired or stale lease holder commits zero task/run state, message, checkpoint, checkpoint blob/write, cursor, Channel event, error, or backoff changes, any uncommitted checkpoint or `checkpoint_writes` mutation from an aborted attempt is rolled back cleanly so the next turn or retried answer resumes the exact committed baseline without copying prior checkpoint history, any late physical tool result is recorded at most once as a deduplicated `superseded` audit receipt without entering model context or deliverable evidence, and transient deadlock or serialization errors roll back cleanly and recover on bounded retry without crashing the Worker.

### Requirement: Partition high-volume append-only event storage by time range

The schema SHALL partition `run_events` by UTC month (`RANGE (created)`) without a `DEFAULT` partition so online `DETACH PARTITION ... CONCURRENTLY` works, creating target partitions automatically before writes. Runtime recovery state and per-model request metering SHALL live in durable non-partitioned tables/columns, and pruning SHALL skip partitions referenced by active tasks, active runs, or unconsumed interrupts while detaching terminal history.

#### Scenario: Route execution events across monthly partitions and support online detachment

- **WHEN** runs record `run_events` across multiple UTC monthly boundaries (including a completed task where one model request timed out without a receipt before a retry succeeded) and an operator detaches an expired historical partition (`DETACH PARTITION ... CONCURRENTLY`) whose tasks are all terminal while current-month runs are actively executing
- **THEN** target monthly partitions are created automatically before writes, online detachment succeeds without locking active current-month writes, and workspace, task, and per-model usage continue to report exact recorded model-request counts, `requests_complete` coverage, and NULL-safe ordinary-vs-cached input cost estimates after the historical event partition is dropped.

#### Scenario: Preserve cross-month waiting, rerun, and attempt-limit state across partition pruning

- **WHEN** a thread entered `waiting` (including multiple parallel subagent questions answered out of order across Worker restarts), failed with a rerunnable checkpoint, or consumed two of three run attempts in a prior month—alongside another prior-month thread that asked questions and then completed—and the partition cleaner runs in the current month
- **THEN** the partition cleaner detaches expired partitions containing only terminal tasks (ignoring historical `waiting` runs whose interrupts were already consumed) while skipping any partition still referenced by an active task or unconsumed interrupt, and durable task/run/checkpoint columns preserve parallel question interrupt mappings, failed-checkpoint rerun capability, and the three-attempt ceiling without regression.

### Requirement: Isolate per-Agent thread checkpoints and claim parallel peer runs safely

Schema bootstrap SHALL provision `task_agents` (skipping unassigned `task_assign` routes), `task_work_items`, `pending_routes`, LangGraph's `store` table (in the non-`public` schema), `checkpoint_write_journal`, and composite `thread_checkpoints(task, agent_id)`, preserving historical specialist rows without runtime execution. Workers SHALL claim peers concurrently via `FOR UPDATE SKIP LOCKED` while serializing same-`(task, agent_id)` runs.

#### Scenario: Upgrade pre-existing threads and initialize shared store tables in non-public schemas

- **WHEN** `Store.initialize_schema()` runs twice against a fresh schema and an upgraded schema (containing waiting tasks, historical specialist rows, failed reruns, and an unassigned `pending_routes` task)
- **THEN** bootstrap keeps `public` empty, upgrades composite `(task, agent_id)` checkpoints and historical speaker/agent attribution losslessly and idempotently on the second pass without enabling runtime workspace specialist execution, leaves unassigned `pending_routes` tasks out of `task_agents` until `bind_route` selects the winning Agent, and resumes both stable `thread_id:agent_id` streams and legacy `thread_id:lease` or `thread_id:agent_id:lease` checkpoints cleanly without per-lease table cloning.

#### Scenario: Claim parallel peer Agent runs concurrently while serializing same-Agent turns

- **WHEN** a multi-Agent thread commits a Stage-0 parallel batch for `(task_1, agent_a)` (`seq 101`) and `(task_1, agent_b)` (`seq 102`), an expired-lease takeover or pending interrupt answer plus a newer queued run for `(task_1, agent_a)`, and a Stage-1 dependent work item for `(task_1, agent_c)`, while three Workers poll simultaneously
- **THEN** `(task_1, agent_a)` and `(task_1, agent_b)` claim and persist fenced checkpoints concurrently without blocking each other on parent task locks (higher `seq` within Stage 0 is never blocked by lower `seq` in the same stage), same-`(task, agent_a)` runs prioritize lease takeover and matching interrupt answers ahead of newer queued `(task_1, agent_a)` runs in FIFO order, Stage-1 `agent_c` waits strictly on `stage_index < 1` completion, and expired leases commit zero state, checkpoint, or `/shared/` `store` writes.

### Requirement: Persist tenant-scoped project ownership and execution fences

Durable state SHALL enforce a single active assignment per thread participant, one active instance generation and one foreground owner per project. It MUST scope every assignment, operation, lease, revision and receipt to its owner. Existing threads and versions SHALL migrate without new privileges or allocations.

#### Scenario: Upgrade with occupied virtual paths
- **WHEN** the schema is upgraded twice with legacy versions, active threads and colliding virtual roots
- **THEN** existing authorization, files, checkpoints and receipts survive, no project access is granted implicitly and the resolved project prefix remains stable across restarts.

#### Scenario: Race creation and receipt publication
- **WHEN** two Workers compete to create an instance or acquire a project, and an expired holder later submits a result
- **THEN** a single current generation and owner win. The stale write is rejected. A committed operation retains one logical receipt, attribution and outcome after replacement. A foreign tenant or thread cannot bind or retrieve it.

#### Scenario: Preserve queue progress during slow provider calls
- **WHEN** a provider request stalls while another Worker claims work for a separate project
- **THEN** unrelated work proceeds without waiting on the provider call or a transaction held by its caller. Concurrent operations follow the documented lock order and recover without duplicate effects.

### Requirement: Preserve sandbox dispatch requirements across Worker changes

At first admission for a resolved participant the store SHALL persist the same-task project target only when deployment, profile, pinned grant and assignment enable sandbox work. A Skill alone MUST NOT set this target. New turns admitted while disabled have no target. A retry or resumption MUST retain the original requirement. Only a compatible sandbox Worker may claim targeted work. Normal ordering, leases and access checks still apply.

#### Scenario: Skip held work without consuming an attempt
- **WHEN** a disabled generation-2 Worker encounters a targeted queued Run before an independently eligible ordinary Run
- **THEN** it skips the first before claiming, changing attempts or reserving a lease, and processes the second. No provider request is made. A later capable Worker cannot redirect the held Run to another project.

### Requirement: Bind each sandbox call slot to one request

A sandbox operation SHALL have a unique logical slot independent of arguments and Worker attempts. Its stored request digest MUST distinguish a matching replay from conflicting arguments. An unresolved effect MUST retain the failed Run identity even after project recovery.

#### Scenario: Reuse a call ID across attempts and nested calls
- **WHEN** a replacement Worker sees the same logical call with identical input, and later sees changed input at the same slot
- **THEN** it reuses a completed outcome once or preserves the block on uncertainty, and rejects changed input without dispatch. Separate model turns or distinct helper invocations reusing the call ID remain independent.

### Requirement: Account for project and temporary volumes

The platform SHALL durably track ownership, generation, immutable identity, purpose and cleanup state of each managed volume and its temporary users. Cleanup MUST preserve unrelated and unverified volumes.

#### Scenario: Reconcile temporary claims after a failed setup
- **WHEN** preparation crashes after provisioning a Skill or review volume and cleanup encounters a claim with the same name but a different UID
- **THEN** the replacement is left untouched, the mismatch is reported and the operation stays pending. Verified orphan claims are reclaimed after detachment. Recycling preserves the primary claim. Confirmed project deletion leaves no owned volume behind.

### Requirement: Upgrade model connection protocol metadata idempotently

`Store.initialize_schema()` SHALL detect and add `model_connection_revisions.protocol` (`openai`, `anthropic`, or `gemini`, defaulting to `openai`) idempotently on existing and fresh non-`public` PostgreSQL schemas without altering historical call receipts or in-flight `run_model_bindings`.

#### Scenario: Add protocol column to existing connection revisions without mutating active bindings

- **WHEN** `Store.initialize_schema()` runs twice against an upgraded workspace schema containing existing `model_connection_revisions`, historical `model_calls`, and an active Run pinned in `run_model_bindings`
- **THEN** both initialization passes complete idempotently, existing revisions resolve `protocol="openai"`, historical receipts remain intact, and the pinned Run retains its bound revision even after an administrator publishes a newer revision with a different `protocol`.

### Requirement: Pin image model bindings and deduplicate generated thread images safely

`Store.initialize_schema()` SHALL idempotently enforce role-aware `thread_files.size_bytes` limits (`<= 5 MiB` upload, `<= 15 MiB` generated/export), persist `model_connection_revisions.kind`, `version_reasoning_policy.image_connection` / `max_image_calls`, `runs.image_calls_reserved`, and `run_model_bindings(stage='image_gen')`, keep DB sessions idle during Gemini HTTP waits, and commit image artifacts with `runs.active_checkpoint_ref` under pre-commit lease fencing.

#### Scenario: Upgrade thread_files size checks idempotently and keep database sessions idle during Gemini image calls

- **WHEN** `Store.initialize_schema()` runs twice on an existing workspace schema containing `upload`, `generated`, and `export` rows, and a Worker executes a held `generate_image` call while concurrent tasks poll the queue and an administrator edits the image connection's rates mid-run
- **THEN** both schema initialization passes succeed without rewriting existing rows, `upload` inserts over `5 MiB` fail constraint checks while `generated`/`export` inserts up to `15 MiB` succeed, `run_model_bindings` preserves the Run's pinned `stage = 'image_gen'` revision across mid-run edits, and zero pooled PostgreSQL sessions remain `idle in transaction` while the Gemini HTTP request is in flight.

### Requirement: Supervise lease heartbeats and preserve continuation state across takeovers and reruns

Workers SHALL treat client-side PostgreSQL connection interface errors as transient, cancel foreground run execution immediately if lease heartbeat renewal terminates unexpectedly, preserve monotonic message watermarks on run completion, retain pending interrupt or peer-resume continuation payloads across failed-run reruns and thread-rename confirmations, and anchor helper sandbox slots to parent delegation ordinals.

#### Scenario: Cancel foreground execution when lease renewal fails and preserve watermarks and reruns

- **WHEN** a Worker experiences a transient connection interface drop or sustained heartbeat failure, finishes a peer-resumed run without an explicit checkpoint watermark override, confirms a thread rename while a peer barrier wait is active, reruns a failed interrupt or peer-resume continuation before its tool node advances, or searches shared namespace prefixes containing `_` or `%` with metadata filters
- **THEN** transient interface drops retry cleanly while fatal heartbeat exit cancels foreground execution without crashing sibling Worker loops, `input_seq` watermarks never regress on finish, rename confirmation links `resumed_from_run` and clears stale `interrupt_id` values, rerun preserves continuation payloads without `checkpoint_answer_missing`, helper sandbox replays match parent ordinals, and shared store searches escape SQL wildcards while enforcing metadata filters.

### Requirement: Push workspace revision wakeups via database notifications and reuse async checkpoint pools

Workspace event subscriptions SHALL deliver an immediate initial revision snapshot upon connection, wake reactively via schema-scoped PostgreSQL commit notifications rather than sub-second idle polling, batch active sandbox-operation checks, verify live trace frame authorization in a consolidated query, and reuse loop-scoped asynchronous checkpoint connection pools across consecutive runs until database close.

#### Scenario: Deliver cross-process Worker updates via push notification and reuse the Worker async pool

- **WHEN** two browser windows subscribe to `/api/events`, an independent Worker commits a run transition in PostgreSQL, and the same Worker executes two consecutive runs before closing its store
- **THEN** each window receives its initial revision immediately on connect and receives the Worker's committed revision wakeup without waiting for a sub-second polling timer, active sandbox operations resolve in a single batched query, live frame delivery enforces immediate logout revocation, and both runs share one open asynchronous checkpoint pool.
