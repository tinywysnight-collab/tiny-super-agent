## MODIFIED Requirements

### Requirement: Per-task execution log

The platform MUST persist timestamped, observed execution events scoped to the task and grouped by run. The interface shows the routing method, actual selection, a summary of model actions, tool requests, receipts, Watchdog early child returns or pauses, and the reason execution ended. Store only the fields needed for display. Exclude private model reasoning, authorization headers and raw response bodies.

#### Scenario: Inspect a failed multi-tool request

- **WHEN** the model requests multiple tools and the arguments for one of them cannot be parsed
- **THEN** even if no tool starts execution, the original thread's log lists the name, call ID and known business arguments for each request, along with the reason validation failed.

#### Scenario: Historical tasks and multiple runs

- **WHEN** the user opens an old task or continues execution in the same thread
- **THEN** the old run indicates the scope of available evidence and shows existing receipts and its terminal state. Events from the new run appear separately and remain visible after refresh.

#### Scenario: Task diagnostics are collapsed by default

- **WHEN** the user opens the task page
- **THEN** Tool calls and Execution log appear below usage, in that order, both collapsed by default. The log control in the heading opens the log. Clicking a receipt in the log expands the corresponding tool record. Real-time updates to the same task preserve the expanded or collapsed state.

#### Scenario: Reply by keyboard in the task thread

- **WHEN** the user types a reply in the task thread
- **THEN** Enter sends the reply and Shift+Enter inserts a line break. Confirming a candidate in an input method preserves the draft. The user can also send with the same icon button used in Router.

#### Scenario: Scroll the task thread and open the new-task page

- **WHEN** the user scrolls a long conversation or expands the details at the bottom
- **THEN** messages, usage and diagnostic details scroll above the composer. The reply box stays visible on desktop and mobile.
- **WHEN** the user clicks + New Task in the workspace
- **THEN** a separate new-task page opens with focus in its composer. The original conversation keeps its draft. The user can use automatic selection or @mention an Agent. The first submission creates the task and opens its thread.

#### Scenario: Record Watchdog pause and child early-return end reasons in the execution log

- **WHEN** an enforced run returns a blocked `general-purpose` helper early (`child_returned`) or ends in `waiting` at a safe Watchdog pause
- **THEN** the thread's `Execution log` displays localized summary entries identifying the Watchdog child return or Watchdog pause reason alongside `Turn trace` without exposing raw tool payloads or private reasoning.

### Requirement: Reconcile engine execution with platform receipts

The platform MUST record model requests, actual receipts and tool evidence against their task and run, including calls made during delegation. A duplicate notification for the same call counts once. Available counts appear directly without a partial-report label, missing values display an em dash, and reported zeros remain numeric.

#### Scenario: Duplicate events and superseded execution

- **WHEN** the same model or tool completion event arrives more than once, or an old Worker returns a result after its lease has transferred
- **THEN** each call ID counts once in its run. Each independent retry's request remains traceable. Superseded tool results also remain traceable. Their content cannot enter the current checkpoint's resumable evidence or overwrite a delivered result.

#### Scenario: Inspect framework file tools and actual subagent execution

- **WHEN** the parent Agent or a delegated subagent runs a virtual file tool, or the delegation tool returns an execution result
- **THEN** the thread detail shows the actual completed or failed receipts by run, model call and tool call ID. Usage totals count unique executed calls.
- **AND** tool receipts contain only metadata. They exclude file contents, delegation instructions and the subagent's full answer.

### Requirement: Recover progress after a Worker interruption

The platform SHALL allow at most three claimed executions of one run. Its Workers SHALL tolerate transient PostgreSQL lock-timeout, deadlock, serialization, and connection-pool contention conditions at the queue and lease boundaries, and preserve the association between answers and their interrupt when a member resumes a thread after a mismatch.

#### Scenario: Process loss repeatedly expires a run's lease

- **WHEN** three Workers in succession claim the same run and each disappears before committing a terminal result
- **THEN** after the third lease expires the queue records a single terminal failure, offers subsequent work, and each subsequent user request receives its own attempt budget
- **AND** a late result from any previous lease cannot replace the terminal failure

#### Scenario: PostgreSQL contention during queue or lease operations

- **WHEN** PostgreSQL reports a transient lock timeout, deadlock, serialization failure, or temporary connection interruption during claim, lease renewal, or terminal publication
- **THEN** the Worker rolls back the failed transaction, survives, and resumes polling after contention clears, with actual committed run state and valid lease ownership determining whether work is reclaimable

#### Scenario: Continue the original conversation after a checkpoint-answer mismatch

- **WHEN** the run failed because a saved question had no matching answer and a member returns to the thread
- **THEN** the member can continue through the normal conversation interface, including when the mismatch predates the upgrade
- **AND** recovery retains accepted messages, tool receipts and the failed attempt's reason, and a retry cannot apply the same reply twice

### Requirement: Resolve the effective model for each conversation turn

Each new member turn (or ordinary `waiting` reply without an open peer wait) SHALL bind the assigned Agent's explicit connection or the workspace default when inherited. Resuming a caller parked on `mention_agent(wait=true)` or a pre-snapshotted stage item SHALL preserve its recorded model binding. Router uses the workspace default, `general-purpose` shares its caller's bound connection, and a newly dispatched `mention_agent` peer resolves its own connection at dispatch.

#### Scenario: Continue a reviewed PR with another model

- **WHEN** Qwen completes a review, the author changes the Agent to GLM, and a member asks to merge the PR in the same thread
- **THEN** GLM receives the earlier review in context. The original tool grants and applicable GitHub execution identity govern the requested operation. The two turns show their respective model calls and actual tool outcomes.

#### Scenario: Change the model while a turn is active

- **WHEN** an administrator changes an Agent's model from connection v1 to v2 after a turn is accepted—including while queued, running, recovered, pre-snapshotted for a later stage, or parked on `mention_agent(wait=true)` alongside an `ask_user` question answered either before or after the peers finish
- **THEN** all provider requests and the single resumed continuation for that active or parked turn use the recorded v1 connection and model, and only the next independent user turn after completion resolves v2.

#### Scenario: Change the inherited default

- **WHEN** the administrator changes the default and users send new messages to an inheriting Agent and an explicitly configured Agent
- **THEN** only the inheriting Agent follows the new default. A Router model call uses the new default, the built-in `general-purpose` helper shares its caller's bound connection, and a peer Agent dispatched via `mention_agent` uses its own effective connection.

### Requirement: Evaluate optional task rubrics in-graph

A task submission MAY include one standalone `/verify <criteria>` line outside fenced code blocks. The platform SHALL strip that directive before routing, persist the criteria, and run the in-graph rubric grader (`max_iterations=2`) with read-only access to thread virtual files, recorded business `/tool_receipts/`, and `/final_answer.md`. Fatal run errors (`superseded`, budget limits, `tool_outcome_unknown`) SHALL propagate instead of completing as `grader_error`.

#### Scenario: Revise an incomplete draft using authorized tools

- **WHEN** a user submits a task containing `/verify Cite the exact tool value for every claim` and the Agent's first draft omits a required value
- **THEN** the in-graph rubric evaluation returns `needs_revision` feedback into the active graph, the Agent invokes its authorized tool to obtain the missing value and produces a revised reply, and the execution log records the rubric evaluations and final `satisfied` verdict.

#### Scenario: Inspect offloaded evidence, early small tool receipts, and long outputs

- **WHEN** a task with `/verify` invokes a business tool (directly or in a `general-purpose` subagent) returning a 200-character receipt on turn 1, runs more than 30 subsequent messages without triggering large-result eviction or summarization, and produces a final report longer than 4,000 characters
- **THEN** the rubric grader reads `/tool_receipts/`, `/large_tool_results/`, `/conversation_history/`, and `/final_answer.md` via its read-only virtual file tools (`ls`, `read_file`, `grep`, `glob`) to verify all evidence without write access to thread files.

#### Scenario: Deliver the latest response on ordinary grader failure or exhausted iterations

- **WHEN** a task with `/verify` reaches `max_iterations` without a `satisfied` verdict or encounters an ordinary non-budget grader error (such as malformed grader output or grader endpoint error)
- **THEN** the run completes with the Agent's latest response instead of discarding completed work, and the execution log records `max_iterations_reached` or `grader_error`.

#### Scenario: Budget exhaustion or lease loss during grading is not swallowed as grader_error

- **WHEN** the rubric grader encounters `run_turn_limit`, `run_input_budget`, `run_deadline`, or Worker lease loss (`superseded`)
- **THEN** `superseded` halts immediately without committing terminal state, and budget or deadline exhaustion fails the run at the grader checkpoint while preserving the Agent's generated candidate report visibly labeled as unverified.

#### Scenario: Ordinary tasks run without rubric overhead

- **WHEN** a user submits a task without a `/verify` directive
- **THEN** the Worker completes the run with zero rubric evaluation model requests.

### Requirement: Enforce unified run resource budgets

The Worker SHALL atomically pre-reserve model calls and estimated input tokens before each HTTP dispatch and settle with reported usage across the parent Agent, parallel subagents, summarization, and rubric grading. Outgoing agent and grader requests SHALL append remaining call, input, context-window, and time cues ephemerally to the tail message without modifying stable prefixes, and failures SHALL preserve any candidate report labeled unverified.

#### Scenario: Atomic reservation prevents concurrent subagents from overshooting run limits

- **WHEN** a run with `max_model_calls=80` has consumed 79 model calls and three concurrent subagents request a model turn simultaneously
- **THEN** atomic pre-reservation admits at most one call (`80` total) and blocks the other concurrent calls with `run_turn_limit` before sending provider HTTP requests, settling token balances from actual usage receipts.

#### Scenario: Ephemeral tail budget and context-window notice leaves stable prefix unmodified

- **WHEN** an Agent, `general-purpose` subagent, or rubric grader executes turns within a run and remaining calls, cumulative input tokens, single-request context window space, or seconds change across turns
- **THEN** each outgoing model request appends the remaining call, input-budget, available context-window, and time cues (plus progressive wrap-up guidance near limits) only to an ephemeral copy of the final message, leaving `SystemMessage`, `messages[:-1]`, and saved checkpoint messages unmodified.

#### Scenario: Preserve unverified candidate report when budget expires during grading

- **WHEN** the main Agent finishes generating a full report and budget or time expires before `/verify` grading completes
- **THEN** the run transitions to `failed` with the budget reason code, displays the preserved Markdown report clearly labeled as unverified alongside the failure reason, and keeps recorded usage receipts.

### Requirement: Rename the current ordinary thread on owner request

A main Agent with `rename_thread` SHALL be able to rename only its current ordinary task, following an explicit request by the authenticated creator and confirmation of the exact title. The operation MUST leave the first message, task identity, activity history and Agent binding intact. Channel titles remain source-managed.

#### Scenario: Confirm or decline a new title

- **WHEN** the creator requests the title "Source comparison" and confirms the proposed change in the original conversation
- **THEN** the thread heading, Router card, task list and conversation tree show the title after refresh. A declined proposal, stale confirmation, invitee, built-in `general-purpose` subagent or Channel task cannot rename a thread.
