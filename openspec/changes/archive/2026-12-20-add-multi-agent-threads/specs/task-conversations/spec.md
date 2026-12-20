# task-conversations Specification

## MODIFIED Requirements

### Requirement: Rerun a failed task from its latest safe checkpoint

An authorized thread member SHALL be able to rerun a failed task or a specific failed Agent (`agent_id`) except on `tool_outcome_unknown` or an uncertain write for that Agent. Rerun SHALL allocate a new run linked to the failed `task_work_items` entry without duplicating user messages, resume from that `(task, agent_id)` checkpoint without repeating completed tools, subagents, or peer Agents, and reconcile any pending Watchdog decision against the current mode.

#### Scenario: Rerun from a failed model or subagent checkpoint without repeating completed tools

- **WHEN** a run completes one or more authorized tool calls, sibling subagents, or a candidate report and then fails mid-graph or at the rubric grader node (such as `model_timeout`, `model_http_503`, `run_turn_limit`, `run_input_budget`, or `step_limit`), and an authorized member triggers **Rerun** (`POST /api/tasks/{task}/rerun`)
- **THEN** the platform queues one rerun using a fresh per-run budget, current primary and fallback model connections, and the task's pinned Agent and specialist versions, resumes LangGraph directly from the failed checkpoint node (`ainvoke(None)`) without re-executing previously completed tool calls or main-agent collection, and delivers the final verified reply.

#### Scenario: Block automatic rerun when a write tool outcome is unknown

- **WHEN** a run fails with `tool_outcome_unknown` after an in-flight non-read-only tool timeout or transport drop
- **THEN** the thread hides or disables automatic checkpoint rerun with a localized notice to verify external state first, and `POST /api/tasks/{task}/rerun` rejects replay with HTTP 409 (`rerun_write_outcome_unknown`) while still allowing normal follow-up conversation messages.

#### Scenario: Reject duplicate, stale, or unauthorized rerun requests

- **WHEN** a client retries `POST /api/tasks/{task}/rerun` with the same `request_id`, submits a second rerun after another action already queued or resumed the task, or an unauthorized user attempts to rerun an approved PR-scoped or private thread run
- **THEN** the matching `request_id` returns the same queued run idempotently, stale reruns fail with HTTP 409 without creating a second run, and unauthorized callers receive HTTP 403 or 404.

#### Scenario: Reconcile a checkpointed Watchdog pending decision across rerun or mode downgrade

- **WHEN** an enforcing run settles its tool batch and commits a pre-model pending `wrap_up` decision (after T5) or pending `pause` decision (after T6) into checkpointed graph state, then fails in the pre-dispatch consumption step before consuming that decision (such as hitting `run_turn_limit` at 5 or 6 calls), and an authorized member triggers `POST /api/tasks/{task}/rerun` in `enforce`, `nudge`, or `observe`
- **THEN** the failed checkpoint's persisted pending decision is re-evaluated against the current effective Watchdog mode and fresh rerun state: `observe` and `nudge` clear unpermitted `wrap_up` or `pause` actions, a fresh `enforce` rerun resets the checkpointed `pause` marker so at least one new provider turn executes under the fresh budget rather than immediately suspending into `waiting`, and previously settled tool calls are not re-executed.

#### Scenario: Rerun one failed Agent in a multi-Agent thread without repeating a completed peer

- **WHEN** Stage 0 fails on `@perf-reviewer` (either while higher-`seq` peer `@security-reviewer` succeeds, or when both Stage-0 peers fail simultaneously), leaving Stage-1 `@architect` cancelled as `dependency_failed`, and an authorized member calls `POST /api/tasks/{task}/rerun` (omitting `agent_id` when two peers failed, then specifying `agent_id` for each failed peer)
- **THEN** omitting `agent_id` when multiple peers are failed returns HTTP 409 (`ambiguous_failed_agent`), specifying `agent_id` reruns only that failed `(task, agent_id)` checkpoint and rebinds its `task_work_items` entry without re-running completed peers, and once all Stage-0 items reach `completed` under the active `human_turn_epoch`, Stage-1 `@architect` reactivates and completes synthesis once.

### Requirement: Post an update without suspending work

An authorized main Agent SHALL use `send_update` to publish a short progress note or optional question in its current thread without ending the run. Active runs and interrupt answers merge only the leading contiguous queued FIFO prefix matching their target `agent_id`, author, and model bindings, stopping at the first other-Agent, cross-author, or rebound barrier without skipping unconsumed inputs. Required answers MUST use `ask_user`, and progress sends no external notice.

#### Scenario: Continue after an optional question

- **WHEN** an Agent posts "I found two sources. Do you prefer a table?" while continuing its research and a member replies "Use a table"
- **THEN** both windows see the same progress message once, the task stays running and the supplement reaches the next eligible model turn. A later required question enters waiting with its own question ID.

#### Scenario: Keep supplements addressed to another thread Agent out of the active Agent's merge prefix

- **WHEN** `@architect` is running and the same member posts `"@architect Use a Markdown table"` followed by `"@perf-reviewer Check read replicas"`, and in a second run posts `"@perf-reviewer Check replicas"` first followed by `"@architect Add rate limits"`
- **THEN** in the first run `@architect` merges only the leading `"@architect Use a Markdown table"` supplement and stops at the `"@perf-reviewer ..."` barrier; in the second run the leading `"@perf-reviewer ..."` barrier prevents `@architect` from jumping ahead to absorb `"@architect Add rate limits"`, so `@perf-reviewer` and the subsequent `@architect` run execute in FIFO order without dropping or misdelivering any input.
