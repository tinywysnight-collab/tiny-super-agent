# postgresql-storage Specification Delta

## MODIFIED Requirements

### Requirement: Isolate per-Agent thread checkpoints and claim parallel peer runs safely

Schema bootstrap and `agentos import-sqlite` SHALL provision `task_agents` (skipping unassigned `task_assign` routes), `task_work_items`, per-run `pending_routes`, LangGraph's `store` table (in the non-`public` schema), and composite `thread_checkpoints(task, agent_id)`, preserving historical specialist rows without runtime specialist execution. Workers SHALL claim peers concurrently across earlier-stage barriers via `FOR UPDATE SKIP LOCKED` while serializing same-`(task, agent_id)` runs.

#### Scenario: Upgrade pre-existing threads and initialize shared store tables in non-public schemas

- **WHEN** `Store.initialize_schema()` runs against a fresh schema and an upgraded schema (containing waiting tasks, historical specialist rows, failed reruns, and an unassigned `pending_routes` task), and `agentos import-sqlite` runs twice against a legacy SQLite workspace containing active waits, historical specialist records, a pending route, and a failed rerunnable checkpoint
- **THEN** bootstrap and import keep `public` empty, upgrade/import composite `(task, agent_id)` checkpoints and historical speaker/agent attribution losslessly and idempotently on the second pass without enabling runtime workspace specialist execution, leave unassigned `pending_routes` tasks out of `task_agents` until `bind_route` selects the winning Agent, and resume legacy `thread_id:lease` and per-Agent `thread_id:agent_id:lease` checkpoints cleanly.

#### Scenario: Claim parallel peer Agent runs concurrently while serializing same-Agent turns

- **WHEN** a multi-Agent thread commits a Stage-0 parallel batch for `(task_1, agent_a)` (`seq 101`) and `(task_1, agent_b)` (`seq 102`), an expired-lease takeover or pending interrupt answer plus a newer queued run for `(task_1, agent_a)`, and a Stage-1 dependent work item for `(task_1, agent_c)`, while three Workers poll simultaneously
- **THEN** `(task_1, agent_a)` and `(task_1, agent_b)` claim concurrently (higher `seq` within Stage 0 is never blocked by lower `seq` in the same stage), same-`(task, agent_a)` runs prioritize lease takeover and matching interrupt answers ahead of newer queued `(task_1, agent_a)` runs in FIFO order, Stage-1 `agent_c` waits strictly on `stage_index < 1` completion, and expired leases commit zero state, checkpoint, or `/shared/` `store` writes.
