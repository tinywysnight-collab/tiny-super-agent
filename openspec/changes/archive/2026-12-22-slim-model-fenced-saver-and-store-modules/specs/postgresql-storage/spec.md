## MODIFIED Requirements

### Requirement: Claim concurrent work without blocking or deadlocking Workers

Workers and Channel pollers SHALL claim eligible queued runs and due polling channels using `FOR UPDATE SKIP LOCKED`, acquire multi-table locks top-down under bounded lock timeouts, release database transactions before awaiting external network calls, and fence all run, graph checkpoint, and Channel commits on active non-expired lease ownership without cloning checkpoint history across leases.

#### Scenario: Multiple Workers claim distinct queued runs and channels concurrently

- **WHEN** five Workers simultaneously poll a PostgreSQL queue containing five ready tasks (plus a locked task undergoing an enqueue mutation) and two due GitHub Channels
- **THEN** Workers skip locked parent tasks and busy sibling rows without blocking, each ready run and due Channel is claimed by at most one Worker, zero duplicate runs or duplicate GitHub polls execute, and database sessions remain idle while model and MCP HTTP requests are in flight.

#### Scenario: Fence out expired or replaced leases and survive transient lock contention

- **WHEN** a run or Channel poller lease expires by wall-clock time (even before another Worker claims it), is replaced by another Worker, or is cleared by an administrator Channel edit or PAT rotation before commit—including when a late LangGraph checkpoint/write flush or late physical tool result arrives on the expired or replaced run lease, or when a failed attempt mutates pending checkpoint writes before a subsequent turn or answer resumes an earlier baseline checkpoint—or two transactions hit a transient PostgreSQL deadlock (`40P01`) or serialization conflict (`40001`)
- **THEN** the expired or stale lease holder commits zero task/run state, message, checkpoint, checkpoint blob/write, cursor, Channel event, error, or backoff changes, any uncommitted checkpoint or `checkpoint_writes` mutation from an aborted attempt is rolled back cleanly so the next turn or retried answer resumes the exact committed baseline without copying prior checkpoint history, any late physical tool result is recorded at most once as a deduplicated `superseded` audit receipt without entering model context or deliverable evidence, and transient deadlock or serialization errors roll back cleanly and recover on bounded retry without crashing the Worker.

### Requirement: Isolate per-Agent thread checkpoints and claim parallel peer runs safely

Schema bootstrap SHALL provision `task_agents` (skipping unassigned `task_assign` routes), `task_work_items`, `pending_routes`, LangGraph's `store` table (in the non-`public` schema), `checkpoint_write_journal`, and composite `thread_checkpoints(task, agent_id)`, preserving historical specialist rows without runtime execution. Workers SHALL claim peers concurrently via `FOR UPDATE SKIP LOCKED` while serializing same-`(task, agent_id)` runs.

#### Scenario: Upgrade pre-existing threads and initialize shared store tables in non-public schemas

- **WHEN** `Store.initialize_schema()` runs twice against a fresh schema and an upgraded schema (containing waiting tasks, historical specialist rows, failed reruns, and an unassigned `pending_routes` task)
- **THEN** bootstrap keeps `public` empty, upgrades composite `(task, agent_id)` checkpoints and historical speaker/agent attribution losslessly and idempotently on the second pass without enabling runtime workspace specialist execution, leaves unassigned `pending_routes` tasks out of `task_agents` until `bind_route` selects the winning Agent, and resumes both stable `thread_id:agent_id` streams and legacy `thread_id:lease` or `thread_id:agent_id:lease` checkpoints cleanly without per-lease table cloning.

#### Scenario: Claim parallel peer Agent runs concurrently while serializing same-Agent turns

- **WHEN** a multi-Agent thread commits a Stage-0 parallel batch for `(task_1, agent_a)` (`seq 101`) and `(task_1, agent_b)` (`seq 102`), an expired-lease takeover or pending interrupt answer plus a newer queued run for `(task_1, agent_a)`, and a Stage-1 dependent work item for `(task_1, agent_c)`, while three Workers poll simultaneously
- **THEN** `(task_1, agent_a)` and `(task_1, agent_b)` claim and persist fenced checkpoints concurrently without blocking each other on parent task locks (higher `seq` within Stage 0 is never blocked by lower `seq` in the same stage), same-`(task, agent_a)` runs prioritize lease takeover and matching interrupt answers ahead of newer queued `(task_1, agent_a)` runs in FIFO order, Stage-1 `agent_c` waits strictly on `stage_index < 1` completion, and expired leases commit zero state, checkpoint, or `/shared/` `store` writes.

## REMOVED Requirements

### Requirement: Import an existing SQLite workspace into PostgreSQL

**Reason**: One-time SQLite-to-PostgreSQL workspace cutover is complete across environments; retiring `src/agentos/sqlite_import.py` and `agentos import-sqlite` removes ~2,100 lines of legacy SQLite migration code while PostgreSQL remains the sole supported persistence engine.
**Migration**: Initialize fresh workspaces with `agentos init` against a PostgreSQL DSN (`postgresql://...`). Existing PostgreSQL schemas that were previously populated via `agentos import-sqlite` (including `agentos_schema_version.origin = 'import'`) remain fully supported without re-importing.
