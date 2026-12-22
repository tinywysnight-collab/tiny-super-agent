# task-conversations Specification Delta

## MODIFIED Requirements

### Requirement: Independent waits and resumptions

When an Agent explicitly calls `ask_user` (directly or from an active `general-purpose` subagent), requires personal MCP connection consent, or reaches a safe Watchdog pause, the platform MUST save the pending question, end the current run and release the execution slot. Plain-text assistant replies, including replies ending with `?` or `？`, MUST complete normally without suspending the thread. An answer can resume only the target thread, and inputs in the same thread are processed in order.

#### Scenario: Two tasks make independent progress with one execution slot

- **WHEN** task A pauses via `ask_user` waiting for user clarification, the same Router assigns task B to another Agent, and the user replies with "Shanghai" in A after B delivers its answer
- **THEN** B finishes first. A starts a new run in its original thread with the user's answer and completes its lookup. The Router contains exactly two tasks, each with its own messages and results.

#### Scenario: Plain-text reply ending with a question mark completes normally

- **WHEN** the model returns a final text answer ending with `?` or `？` without calling `ask_user`
- **THEN** the run finishes in the `completed` state rather than transitioning to `waiting`.

#### Scenario: A supplement arrives during execution before the Agent asks a question

- **WHEN** the user sends the Simplified Chinese message meaning "Please reply in English" in a thread during a run, and the assistant then calls `ask_user`
- **THEN** the task shows as running throughout the first run. When the question appears, the original thread saves the pending question and its ID and releases the execution slot. Other tasks can continue. When the user answers that question with "Shanghai", the resumed run receives both the earlier language preference and the answer. The earlier supplement leaves the question pending until an answer arrives.

#### Scenario: The Worker continues after the user leaves the page

- **WHEN** the user submits a request, closes the page and later reopens the thread
- **THEN** the user sees the result or pending question produced on the server. Refreshing does not dispatch the task again.

#### Scenario: Ask about previously collected evidence in the same thread

- **WHEN** the user asks a follow-up question in the same thread about a previously recorded tool result
- **THEN** the Worker resumes from the thread checkpoint (or reconstructs messages and tool receipts if no checkpoint exists) so the model can answer from recorded context without repeating the external tool call, while a request for fresh data can invoke the authorized tool again.

#### Scenario: A replaced Worker receives a late tool result

- **WHEN** a Worker loses its lease while reading from an external tool and a replacement Worker has taken over the same run
- **THEN** the late tool receipt remains traceable and only calls that actually occurred are counted. The write distinguishes valid evidence from a superseded result. Subsequent model context and delivery use only valid results.

#### Scenario: Two concurrent subagents ask questions in the same run

- **WHEN** a parent Agent invokes two `general-purpose` subagent `task` calls concurrently in one turn and both call `ask_user`
- **THEN** the thread enters `waiting` with both pending questions persisted by interrupt ID; answering the first question resumes that subagent while keeping the second question pending in `waiting`, and answering the second finishes the run with one synthesized parent reply.

#### Scenario: Resume a subagent waiting on OAuth after sibling completion and Worker restart

- **WHEN** one parallel `general-purpose` subagent completes its authorized tool call while a sibling `general-purpose` subagent pauses waiting for personal MCP OAuth consent, the Worker restarts, and the initiating member completes OAuth
- **THEN** the replacement Worker resumes from the thread checkpoint without re-executing the already-completed sibling subagent's tool call, completes the newly authorized subagent call under the task's pinned Agent version, and delivers the final parent reply.

#### Scenario: Persist and resume a Watchdog question once

- **WHEN** the main Agent repeats the same confirmed blocker after the wrap-up opportunity and the next model call is still eligible
- **THEN** the Worker saves a distinct Watchdog interruption, explanation, related evidence references and checkpoint together with the existing `waiting` state before releasing the slot. Another task may run immediately.
- **AND** after refresh or Worker restart the same question offers Continue, Finish with available evidence, and a custom reply. One authorized answer creates one new run on the same thread and pinned version, with fresh per-run limits, separate supplements and the selected instruction delivered once.
- **AND** completed work is retained, the previous escalation cannot immediately re-pause the resumed run, and the original wait remains historical once resolved.

#### Scenario: Reject invalid answers and preserve independent interrupts

- **WHEN** a member retries the identical reply request, submits a new request for a consumed Watchdog question, or tries to answer another thread's question
- **THEN** the identical retry returns the accepted run, stale or mismatched questions are rejected, and an unauthorized caller cannot read or answer the wait
- **AND** pending ordinary questions, personal consent, deferred Channel mentions and completed sibling work keep their own identities. No Watchdog action can grant consent, bypass tool permissions or replay a write with unknown outcome.

### Requirement: Rerun a failed task from its latest safe checkpoint

An authorized thread member SHALL be able to rerun a failed task or a specific failed Agent (`agent_id`) except on `tool_outcome_unknown` or an uncertain write for that Agent. Rerun SHALL allocate a new run linked to the failed `task_work_items` entry without duplicating user messages, resume from that `(task, agent_id)` checkpoint without repeating completed tools, subagents, or peer Agents, and reconcile any pending Watchdog decision against the Worker's active supervision mode.

#### Scenario: Rerun from a failed model or subagent checkpoint without repeating completed tools

- **WHEN** a run completes one or more authorized tool calls, sibling `general-purpose` subagents, or a candidate report and then fails mid-graph or at the rubric grader node (such as `model_timeout`, `model_http_503`, `run_turn_limit`, `run_input_budget`, or `step_limit`), and an authorized member triggers **Rerun** (`POST /api/tasks/{task}/rerun`)
- **THEN** the platform queues one rerun using a fresh per-run budget, current primary and fallback model connections, and the task's pinned Agent version, resumes LangGraph directly from the failed checkpoint node (`ainvoke(None)`) without re-executing previously completed tool calls or main-agent collection, and delivers the final verified reply.

#### Scenario: Block automatic rerun when a write tool outcome is unknown

- **WHEN** a run fails with `tool_outcome_unknown` after an in-flight non-read-only tool timeout or transport drop
- **THEN** the thread hides or disables automatic checkpoint rerun with a localized notice to verify external state first, and `POST /api/tasks/{task}/rerun` rejects replay with HTTP 409 (`rerun_write_outcome_unknown`) while still allowing normal follow-up conversation messages.

#### Scenario: Reject duplicate, stale, or unauthorized rerun requests

- **WHEN** a client retries `POST /api/tasks/{task}/rerun` with the same `request_id`, submits a second rerun after another action already queued or resumed the task, or an unauthorized user attempts to rerun an approved PR-scoped or private thread run
- **THEN** the matching `request_id` returns the same queued run idempotently, stale reruns fail with HTTP 409 without creating a second run, and unauthorized callers receive HTTP 403 or 404.

#### Scenario: Reconcile a checkpointed Watchdog pending decision across rerun or mode downgrade

- **WHEN** an active-supervision run settles its tool batch and commits a pre-model pending `wrap_up` decision or pending `pause` decision into checkpointed graph state, then fails in the pre-dispatch consumption step before consuming that decision (such as hitting `run_turn_limit`), and an authorized member triggers `POST /api/tasks/{task}/rerun` on a default active-supervision Worker or an `AGENTOS_WATCHDOG_MODE=observe` Worker
- **THEN** the failed checkpoint's persisted pending decision is re-evaluated against the Worker's active supervision setting and fresh rerun state: `observe` clears unpermitted `wrap_up` or `pause` actions, a fresh active-supervision rerun resets the checkpointed `pause` marker so at least one new provider turn executes under the fresh budget rather than immediately suspending into `waiting`, and previously settled tool calls are not re-executed.

#### Scenario: Rerun one failed Agent in a multi-Agent thread without repeating a completed peer

- **WHEN** Stage 0 fails on `@perf-reviewer` (either while higher-`seq` peer `@security-reviewer` succeeds, or when both Stage-0 peers fail simultaneously), leaving Stage-1 `@architect` cancelled as `dependency_failed`, and an authorized member calls `POST /api/tasks/{task}/rerun` (omitting `agent_id` when two peers failed, then specifying `agent_id` for each failed peer)
- **THEN** omitting `agent_id` when multiple peers are failed returns HTTP 409 (`ambiguous_failed_agent`), specifying `agent_id` reruns only that failed `(task, agent_id)` checkpoint and rebinds its `task_work_items` entry without re-running completed peers, and once all Stage-0 items reach `completed` under the active `human_turn_epoch`, Stage-1 `@architect` reactivates and completes synthesis once.
