# task-conversations Specification

## ADDED Requirements

### Requirement: Evaluate optional task rubrics in-graph

A task submission MAY include one standalone `/verify <criteria>` line outside fenced code blocks. The platform SHALL strip that directive before routing, persist the criteria, and run the in-graph rubric grader (`max_iterations=2`) with read-only access to thread virtual files, recorded business `/tool_receipts/`, and `/final_answer.md`. Fatal run errors (`superseded`, budget limits, `tool_outcome_unknown`) SHALL propagate instead of completing as `grader_error`.

#### Scenario: Revise an incomplete draft using authorized tools

- **WHEN** a user submits a task containing `/verify Cite the exact tool value for every claim` and the Agent's first draft omits a required value
- **THEN** the in-graph rubric evaluation returns `needs_revision` feedback into the active graph, the Agent invokes its authorized tool to obtain the missing value and produces a revised reply, and the execution log records the rubric evaluations and final `satisfied` verdict.

#### Scenario: Inspect offloaded evidence, early small tool receipts, and long outputs

- **WHEN** a task with `/verify` invokes a business tool (directly or in a specialist subagent) returning a 200-character receipt on turn 1, runs more than 30 subsequent messages without triggering large-result eviction or summarization, and produces a final report longer than 4,000 characters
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

- **WHEN** an Agent, specialist subagent, or rubric grader executes turns within a run and remaining calls, cumulative input tokens, single-request context window space, or seconds change across turns
- **THEN** each outgoing model request appends the remaining call, input-budget, available context-window, and time cues (plus progressive wrap-up guidance near limits) only to an ephemeral copy of the final message, leaving `SystemMessage`, `messages[:-1]`, and saved checkpoint messages unmodified.

#### Scenario: Preserve unverified candidate report when budget expires during grading

- **WHEN** the main Agent finishes generating a full report and budget or time expires before `/verify` grading completes
- **THEN** the run transitions to `failed` with the budget reason code, displays the preserved Markdown report clearly labeled as unverified alongside the failure reason, and keeps recorded usage receipts.

### Requirement: Rerun a failed task from its latest safe checkpoint

An authorized thread member SHALL be able to rerun a task whose latest run ended in `failed`, except when the failure reason is `tool_outcome_unknown` (or has an uncertain write reservation). Rerun SHALL allocate a new run with fresh per-run limits and current effective model connections without duplicating user messages, and SHALL resume from the failed LangGraph checkpoint node without re-executing completed tool calls or subagents.

#### Scenario: Rerun from a failed model or subagent checkpoint without repeating completed tools

- **WHEN** a run completes one or more authorized tool calls, sibling subagents, or a candidate report and then fails mid-graph or at the rubric grader node (such as `model_timeout`, `model_http_503`, `run_turn_limit`, `run_input_budget`, or `step_limit`), and an authorized member triggers **Rerun** (`POST /api/tasks/{task}/rerun`)
- **THEN** the platform queues one rerun using a fresh per-run budget, current primary and fallback model connections, and the task's pinned Agent and specialist versions, resumes LangGraph directly from the failed checkpoint node (`ainvoke(None)`) without re-executing previously completed tool calls or main-agent collection, and delivers the final verified reply.

#### Scenario: Block automatic rerun when a write tool outcome is unknown

- **WHEN** a run fails with `tool_outcome_unknown` after an in-flight non-read-only tool timeout or transport drop
- **THEN** the thread hides or disables automatic checkpoint rerun with a localized notice to verify external state first, and `POST /api/tasks/{task}/rerun` rejects replay with HTTP 409 (`rerun_write_outcome_unknown`) while still allowing normal follow-up conversation messages.

#### Scenario: Reject duplicate, stale, or unauthorized rerun requests

- **WHEN** a client retries `POST /api/tasks/{task}/rerun` with the same `request_id`, submits a second rerun after another action already queued or resumed the task, or an unauthorized user attempts to rerun an approved PR-scoped or private thread run
- **THEN** the matching `request_id` returns the same queued run idempotently, stale reruns fail with HTTP 409 without creating a second run, and unauthorized callers receive HTTP 403 or 404.

### Requirement: Stream model responses with reasoning progress

The Worker SHALL consume OpenAI-compatible streamed responses, resetting idle progress timers on nonblank answer text, reasoning deltas, or tool-call fragments, and SHALL fall back to non-streaming mode if an endpoint rejects `stream=true` with HTTP 400 or 422. Provider `reasoning_content` returned with tool calls SHALL be retained in graph messages for subsequent provider turns and excluded from public logs.

#### Scenario: Preserve reasoning across multi-turn tool calls

- **WHEN** a reasoning-capable OpenAI-compatible model streams `reasoning_content` before emitting a tool call
- **THEN** the Worker keeps the stream alive while reasoning tokens arrive, executes the tool, echoes `reasoning_content` on that assistant turn in the next provider request, and omits raw reasoning text from `run_events` and public receipts.

#### Scenario: Fall back cleanly when streaming is unsupported

- **WHEN** a configured OpenAI-compatible endpoint rejects `stream=true` with HTTP 400 or 422
- **THEN** the Worker retries the request with `stream=false` and completes the run while recording reported token usage.

### Requirement: Render safe Markdown in conversation replies

The browser interface SHALL render Markdown headings, lists, tables, fenced code blocks, and HTTP/HTTPS links in assistant replies while keeping raw HTML tags, embedded scripts, and non-web link schemes inert.

#### Scenario: Display structured Markdown safely

- **WHEN** an assistant reply contains Markdown headings, a table, fenced code, an HTTPS link, and raw `<script>` or `<img onerror=...>` HTML
- **THEN** the thread renders the structured Markdown elements and safe link while escaping the raw HTML as inert text without executing scripts or loading external images.

## MODIFIED Requirements

### Requirement: Independent waits and resumptions

When an Agent explicitly calls `ask_user` (directly or from an active subagent) or requires personal MCP connection consent, the platform MUST save the pending question, end the current run and release the execution slot. Plain-text assistant replies, including replies ending with `?` or `？`, MUST complete normally without suspending the thread. An answer can resume only the target thread, and inputs in the same thread are processed in order.

#### Scenario: Two tasks make independent progress with one execution slot

- **WHEN** task A pauses via `ask_user` waiting for user clarification, the same Router assigns task B to another Agent, and the user replies with “Shanghai” in A after B delivers its answer
- **THEN** B finishes first. A starts a new run in its original thread with the user's answer and completes its lookup. The Router contains exactly two tasks, each with its own messages and results.

#### Scenario: Plain-text reply ending with a question mark completes normally

- **WHEN** the model returns a final text answer ending with `?` or `？` without calling `ask_user`
- **THEN** the run finishes in the `completed` state rather than transitioning to `waiting`.

#### Scenario: A supplement arrives during execution before the Agent asks a question

- **WHEN** the user sends the Simplified Chinese message meaning “Please reply in English” in a thread during a run, and the assistant then calls `ask_user`
- **THEN** the task shows as running throughout the first run. When the question appears, the original thread saves the pending question and its ID and releases the execution slot. Other tasks can continue. When the user answers that question with “Shanghai”, the resumed run receives both the earlier language preference and the answer. The earlier supplement leaves the question pending until an answer arrives.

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

- **WHEN** a parent Agent invokes two specialist subagents concurrently in one turn and both call `ask_user`
- **THEN** the thread enters `waiting` with both pending questions persisted by interrupt ID; answering the first question resumes that subagent while keeping the second question pending in `waiting`, and answering the second finishes the run with one synthesized parent reply.

#### Scenario: Resume a subagent waiting on OAuth after sibling completion and Worker restart

- **WHEN** one parallel subagent completes its authorized tool call while a sibling subagent pauses waiting for personal MCP OAuth consent, the Worker restarts, and the initiating member completes OAuth
- **THEN** the replacement Worker resumes from the thread checkpoint without re-executing the already-completed sibling subagent's tool call, completes the newly authorized subagent call under its pinned specialist version, and delivers the final parent reply.

## REMOVED Requirements

### Requirement: Coordinate asynchronous child tasks in one top-level conversation

**Reason**: Cross-queue child tasks, SQLite delegation batches, and secondary question-routing LLM calls duplicated `deepagents` native subagent execution and added fragile orchestration glue.
**Migration**: Select specialist Agents under `delegate_ids` on the parent Agent; the parent delegates to them in-process via the built-in `task` tool within the active run, and any `ask_user` interrupt inside a subagent pauses and resumes on the parent thread checkpoint directly.

### Requirement: Attribute delegation evidence and usage to the executing Agent

**Reason**: Delegated specialists now execute as in-process `deepagents` subagents inside the parent run rather than spawning separate child tasks and child runs.
**Migration**: Inspect subagent model calls (with their own configured connection and model) and business tool receipts directly in the task's execution log, tool call list, and per-model usage breakdown.
