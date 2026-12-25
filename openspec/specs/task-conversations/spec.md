# task-conversations Specification

## Purpose

Users can assign tasks to different Agents, follow each task's progress in the main conversation and supply additional information in its thread. Messages, tool calls and model usage from each run are traceable to the original task.

## Requirements

### Requirement: Two entry points for assigning tasks

The platform MUST support starting a conversation from an Agent's detail page and sending a task directly from the main Router conversation, including selecting a workspace Agent by @name. Each new assignment creates a task under its Router session and a thread bound to the assigned Agent version.

#### Scenario: Open the same conversation from different entry points

- **WHEN** the user assigns a task from an Agent's detail page, then opens it from the task list or from its card in the parent Router
- **THEN** each entry point opens the same thread with the same history and bound version.

#### Scenario: Explicitly select an Agent

- **WHEN** the user selects a previously created GitHub assistant in Router and provides a repository link
- **THEN** Router acknowledges the task and dispatches it to that version. The detail page and candidate menu use the workspace Agent ID, so selecting an Agent still dispatches to it when another Agent's display name matches that ID. The user can continue assigning other tasks in the main conversation.

#### Scenario: Automatic dispatch from the main conversation with access to the task thread

- **WHEN** the user enters a task directly in the main conversation
- **THEN** the user stays in the main conversation and can send more messages. The main timeline shows the original message and a task card that opens the thread. The sidebar filters threads by status. Router dispatches directly when there is one candidate. With multiple candidates, the Worker asynchronously asks the model to select a valid version based on responsibilities and enabled tools. The original task accounts for the routing call. Subsequent replies use the bound version.

#### Scenario: Retry failed automatic selection in the original thread

- **WHEN** an Agent selection request fails before an Agent is bound and the user continues in the original thread
- **THEN** the page displays the selection failure and retains the same task and assignment. The next run selects again from the original candidate versions. Execution begins once the selected Agent is bound.

#### Scenario: Mention an existing Agent with @

- **WHEN** the user types @ and selects a workspace Agent, or enters a unique @name directly
- **THEN** the platform dispatches directly to that Agent. Unknown or ambiguous typed mentions prompt the user to correct the selection. Starting a conversation from the Agent detail page preselects that Agent.

#### Scenario: The browser loses the response to a successful initial submission

- **WHEN** the server has persisted a POST that creates a task or replies to a thread, the response is interrupted, and the user retries the submission in the same browser tab
- **THEN** the browser reuses the original request ID, target and content. Retrying after a refresh also returns the same run. An intentional submission of new content or another assignment after a confirmed success uses a new request ID. Conversations keep separate drafts and requests when the user switches between them.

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

### Requirement: Reconcile task status and usage

The task list and thread MUST show status and usage. The thread exposes tool records and input and output token totals by model. Usage accumulates from actual call reports.

#### Scenario: Multiple runs and duplicate or incomplete reports

- **WHEN** a thread spans multiple runs and some call reports arrive more than once or have missing fields
- **THEN** each call counts once. Available counts appear as numbers without a partial-report label. Missing values display an em dash. Reported zeros remain numeric. Waiting and refreshing preserve the counts.

### Requirement: Workspace call metering and cost

The platform MUST display model request counts, deduplicated receipts received, priceable receipt counts, tool call counts aggregated by task, input and output tokens, and estimated USD cost for tasks visible to the current account in the workspace, by task and by model. The estimate must show its basis and be distinguishable from the subscription bill. The interface displays an em dash for a cost without a known amount. Mixed results show how many calls the estimate covers.

#### Scenario: Model timeout, retry and historical metering

- **WHEN** a model request receives no valid receipt and a subsequent retry receives one, or the user inspects a historical task that predates request logging
- **THEN** the two recorded requests and one receipt are counted separately. Pricing uses reported usage and known rates. Users can identify these counts in workspace, task and model details. An absent historical request count appears as an em dash, distinct from a known zero.

#### Scenario: Only some requests report usage after a retry in the same thread

- **WHEN** the first model request times out and the retry's receipt reports 11 input tokens and 2 output tokens
- **THEN** the task list, task thread and workspace totals include the 13 known tokens contributed by this task without a partial-report label. They show an em dash when no token counts are known. Each receipt covers only requests in its own run.

#### Scenario: Historical receipts and cache discounts

- **WHEN** the workspace has receipts with configured connection rates, receipts from a model with unknown pricing, and some calls that report cache hits
- **THEN** each deduplicated receipt counts once. Known cached input uses the cached rate. Receipts without cache details use any configured ordinary input rate for the estimate. Receipts predating rate attribution remain unpriced. Calls with unknown rates are excluded from the priced subtotal.

#### Scenario: Look up weather for multiple cities in one message

- **WHEN** the user asks for the weather in Shanghai and New York and the model requests two calls to the authorized weather tool in the same turn
- **THEN** the Worker executes both calls, saves two receipts and returns the results together to the model with their respective call IDs. The reply appears in the original thread. Each tool call counts separately and the model response counts once.

#### Scenario: Inspect cache coverage and historical costs

- **WHEN** a thread contains calls made across a rate change and some receipts omit cache counts
- **THEN** each receipt uses its original bound connection rates. Workspace, thread and per-model totals expose known cache-hit and cache-miss input tokens without partial-report captions. Missing data is distinct from reported zero. Cost labels identify estimates and use provider-neutral text in both languages.

### Requirement: Workspace navigation consistent with the prototype

The workspace MUST provide a persistent sidebar, a conversation entry point, a table of task status and usage, access to Agent management and a task panel within the conversation.

#### Scenario: Check costs from the task list

- **WHEN** the user opens the task list and then enters a specific thread
- **THEN** the task list loads and refreshes the workspace totals, and the thread shows its breakdown by model. Both views support English and Simplified Chinese. Router refreshes task status. Only the task list requests workspace totals.

#### Scenario: Task status changes while the user remains in a thread

- **WHEN** the user stays in a task thread and the background task changes from queued or running to waiting, completed or failed
- **THEN** after the page receives the real-time update, the thread heading and the card for the same task on the right show the latest status together. The user can see the change without reopening the page.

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

### Requirement: Share published messages across windows

The platform MUST deliver successfully submitted user messages and the Worker's questions and results in real time to every window authorized to open the thread. Each message identifies the user who posted or replied, or the Agent that produced it. Each window retains its own unsent draft.

#### Scenario: Two accounts take turns posting

- **WHEN** user A submits a task and invites user B, who sees the Agent's question and replies
- **THEN** both users see the same ordered history without a manual refresh. The initial assignment is attributed to A, the answer to B, and the Agent replies in the original thread. Each user submission creates one corresponding user message.

#### Scenario: Two windows for the same account

- **WHEN** user A submits a task from Router in one window, opens it in another and then replies from either window
- **THEN** both windows show the newly published task, sent messages and final result. The other window retains its unsent draft.

#### Scenario: Restore history after a disconnect

- **WHEN** a window temporarily disconnects, another window posts a message or the Worker returns a result, and the disconnected window reconnects or refreshes
- **THEN** the reconnected window shows the latest persisted history and status. Messages appear in the same order and each appears once.

### Requirement: Expand and collapse conversation panels independently

The workspace MUST allow users to expand or collapse the members, task threads and conversation tree panels independently in the current view. On phones the Task threads button reveals the panels. Within the visible panel area, section headings remain accessible while collapsed, support keyboard operation and expose their expanded state to assistive technology.

#### Scenario: Open Router or a task thread for the first time

- **WHEN** the user first opens Router or a thread in this window and has not changed the panel state
- **THEN** Within the panel area, Router expands only Task threads, and the thread expands only its members panel. Collapsing Task threads hides its filters and task cards together.

#### Scenario: Toggle panels independently

- **WHEN** the user clicks a panel heading or activates its heading control with the keyboard
- **THEN** that panel toggles while the other panels retain their states. On a narrow thread view with all three panels collapsed, their three compact heading controls remain visible inside the open panel area and the user can reopen each panel individually.

#### Scenario: Preserve panel choices when the conversation redraws

- **WHEN** the user adjusts a panel and the open conversation redraws because of a new message, a membership update or a change of interface language
- **THEN** each panel retains its expanded or collapsed state. Reopening it shows its latest content.

#### Scenario: Open Router panels on a narrow screen

- **WHEN** the user opens Router directly in a narrow window or returns to Router from a task thread
- **THEN** at phone widths the panel area starts hidden until the user activates Task threads. Above 640 CSS pixels the panel area is visible immediately. Inside it the localized Task threads and Conversation tree headings are both visible. Task threads starts expanded with its filters and existing cards. Conversation tree starts collapsed. Each heading toggles only its own panel and remains available to reopen it.

#### Scenario: Read the conversation tree beside a long task list

- **WHEN** a user expands the conversation tree while the task index is open on a narrow Router or thread with multiple tasks
- **THEN** the first linked conversation is fully visible on expansion and the user can scroll within the tree to select later links while the index stays expanded and the composer remains in view

#### Scenario: Scroll cards beneath the task heading

- **WHEN** the user scrolls the narrow task index with the conversation tree open or closed
- **THEN** cards pass beneath the readable task heading, and tapping the heading toggles the index while keeping the current conversation open

#### Scenario: View an empty task index or status filter

- **WHEN** the expanded task index has no tasks to display
- **THEN** it shows a compact bordered message with a decorative icon and localized text distinguishing an empty task list from an empty waiting or completed filter
- **AND** returning to a filter with matching tasks replaces the message with their task cards

### Requirement: Routing and historical records after an Agent rename

The platform MUST dispatch tasks with a selected target by workspace Agent ID and resume them with their bound ID and configuration version. The current interface uses the latest display name. Published message bodies and execution events retain the content recorded at the time.

#### Scenario: Resume a waiting task after renaming its Agent

- **WHEN** an Agent waiting for a city is renamed and the user reopens the original thread from its Router card or the task list and replies with “Shanghai”
- **THEN** the task list, the card in the parent conversation and the task thread heading show the new name. The reply continues with the same task, thread, Agent ID and bound version. The previously posted mention, the question text and the names in existing logs retain their original wording.

#### Scenario: Select a candidate before a rename and submit after it

- **WHEN** the user selects Agent A from the candidate menu, A is renamed before submission and Agent B then adopts A's old name
- **THEN** the selected assignment still submits A's ID. A newly opened candidate menu shows current names. A unique @name typed without selecting a candidate resolves to the current display name. If it is unknown or ambiguous, the user is prompted to select again.

#### Scenario: Rename during automatic dispatch or a retry

- **WHEN** Router has recorded the candidate versions and an Agent is renamed during selection, or an already selected task is retried after a rename
- **THEN** dispatch or retry still uses the original candidate IDs and the determined version. The rename creates no second task. An authorized member opening the task sees the current display name of the same Agent.

### Requirement: Resume the original thread's question on a new Worker

The platform MUST associate the engine session with the task thread. When the Agent needs user input, it saves the resumable execution state and pending question before releasing the execution slot. A valid answer to a question resumes it only once. Recovery enforces thread access and the bound Agent version.

#### Scenario: Restart the Worker while waiting

- **WHEN** the user asks for weather, the Agent asks for a city, the Worker is stopped after the page shows the task waiting, and the user replies with “Shanghai” in the original thread after a new Worker starts
- **THEN** the question has the same ID before and after restart, and appears once on the page. The original task starts one new run for the answer. The Agent looks up the weather in Shanghai once, delivers the result in the same thread and shows the tool receipt. No new task is created.
- **AND** waiting, restarting and restoring history do not themselves add model usage. Requests and receipts are recorded against the original and resumed runs according to the actual model calls.

#### Scenario: Multiple questions await answers in the same workspace

- **WHEN** two threads each have a pending question, an invited member answers one of them and the client retries with the same request ID
- **THEN** only the targeted thread resumes, once. The other question stays pending. Submitting the same question ID from an uninvited account does not trigger resumption.

#### Scenario: Continue a task created before the upgrade

- **WHEN** an existing thread has a valid README receipt but no checkpoint for the new engine and the user asks about the original text after upgrading, or a task that was waiting for a city before upgrading receives its answer
- **THEN** the Worker continues in the original thread using the original version, accessible messages and valid tool evidence. Reusing material requires no extra repository read. The Agent does not repeat a city question that the user already answered. Subsequent continuations append only new inputs, without duplicating earlier history.

#### Scenario: Choose a suggested answer or type a custom reply in the original conversation

- **WHEN** the Agent asks a question with options and a member opens or refreshes the thread
- **THEN** the page shows the question, clickable options and a custom reply box. Clicking an option submits its original text as the answer to that question. Typing an answer can also resume the same task. Switching the interface language preserves the original option text.
- **AND** each question consumes only one answer. Once an answer is accepted, all windows remove the options for that question. Lists in ordinary replies and historical text-only questions continue to appear as message text.

#### Scenario: Deliver a queued supplement separately from the answer

- **WHEN** the user sends “Please use Celsius” while the Agent is running, then selects “Shanghai” for the pending city question or types a custom city such as “Singapore”
- **THEN** the engine resumes by pending question ID. The question tool receives only the exact text of the selected or typed answer. The model also receives the original request “Please use Celsius” as a separate user message.
- **AND** retrying the same answer or continuing from an accepted checkpoint keeps one copy of the supplement and one copy of the answer in message history.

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

### Requirement: Isolate a failed run on a shared Worker

The platform SHALL record a safe terminal reason for an unexpected execution error in a claimed run and keep the Worker available for subsequent tasks. Only the current lease holder may change that run's terminal state.

#### Scenario: The next task completes after an unexpected execution failure

- **WHEN** one Worker claims two independent tasks in succession and execution of the first raises an unexpected exception
- **THEN** the first run is marked failed once with a public reason in its own thread, and the same Worker completes the second task
- **AND** the public reason omits the exception text and the failed run is no longer eligible for lease recovery

#### Scenario: A resumed checkpoint has no answer for its pending question

- **WHEN** a claimed run resumes an interrupted checkpoint but its pending inputs contain only supplements or answers for other questions
- **THEN** the run fails with a distinct checkpoint-answer reason before dispatching model or business tool calls
- **AND** neither a supplement nor another question's answer is consumed as the missing reply

#### Scenario: Worker shutdown during an in-flight run

- **WHEN** the Worker is cancelled before terminal state is committed
- **THEN** a replacement Worker can reclaim the run under the existing lease rules and reuse previously accepted evidence

### Requirement: Choose a Router mention with the keyboard

The Router composer SHALL support keyboard navigation of the visible, filtered Agent suggestions.

#### Scenario: Select or dismiss a mention without dispatching

- **WHEN** a user types an Agent mention and presses Down or Up
- **THEN** focus moves to the first or last matching Agent respectively, and subsequent arrow keys move through the matches, wrapping at either end
- **AND** Enter on a focused candidate inserts that Agent into the draft while Escape dismisses suggestions without changing the draft. Both return focus to the composer. Sending the completed draft dispatches it to the selected Agent.

#### Scenario: Identify Agents in the candidate list

- **WHEN** the user opens mention suggestions
- **THEN** each row shows a decorative initial before the Agent name, omits tool names, and exposes the full Agent name for selection even when the visible name is truncated

### Requirement: Show task publication and thread activity on a timeline

Task cards and the task list SHALL display an immutable local publication time. The conversation tree SHALL list visible top-level threads in descending order of their latest persisted activity, including delegated work shown in that thread. A thread without dated events uses its publication time.

#### Scenario: Activity moves an older thread to the top

- **WHEN** a user publishes two tasks and later sends a follow-up in the older thread, or a Worker records progress in it
- **THEN** the tree updates its activity time and moves the thread above less recently active conversations without changing publication times or the Router feed order
- **AND** reloading preserves the ordering, and opening a conversation without a new event leaves its activity time unchanged

#### Scenario: Read timestamps on individual conversation turns

- **WHEN** a user reads a Router exchange, a thread message, or a delegated conversation
- **THEN** each turn displays its local date and time. Newly stored user and Agent messages retain their individual server timestamps across refreshes, language changes, and repeat submissions.
- **AND** historical messages with a reconstructed run time carry an estimate label. If only the task publication time is known, the interface identifies it as the task publication time.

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

### Requirement: Preserve model attribution across a switch

The platform SHALL associate requests and receipts with the executing turn, its connection and its model across `openai`, `anthropic`, and `gemini` protocols. Usage and estimated costs SHALL derive once from raw transport receipts—keeping unreported output or cache counts as `NULL` rather than `0`—and configured pricing under existing coverage rules.

#### Scenario: Inspect a thread that used two models

- **WHEN** a member reopens a thread that received responses from two connections
- **THEN** the execution log distinguishes the two turns and their models. The usage breakdown and totals include their respective reported tokens exactly once, retaining existing unknown-price and missing-receipt indications.

#### Scenario: Normalize token and cache usage across OpenAI, Anthropic, and Gemini receipts

- **WHEN** streaming and non-streaming JSON turns execute against priced `openai`, `anthropic` (`input_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens`, `output_tokens`), and `gemini` (`promptTokenCount`, `cachedContentTokenCount`, `candidatesTokenCount`, `thoughtsTokenCount`) connections—including responses omitting cache keys, reporting `0` cache hits, omitting output token keys on a tool-only Gemini receipt versus reporting explicit `0`, or retrying pre-usage errors
- **THEN** `extract_usage` normalizes raw wire receipts once without double-adding SDK `UsageMetadata` or summing cumulative Gemini stream chunks, preserves `cached_input IS NULL` (`cache_partial=true`) when cache keys are omitted versus `0` (`cache_partial=false`) when explicitly zero, preserves `output IS NULL` (`partial=true`, excluded from `priced_calls`) when Gemini omits both output token keys versus `output=0` (`partial=false`) when explicitly zero, and reports exact totals on `GET /api/usage` and thread details.

### Requirement: Follow web addresses from conversation text
The workspace SHALL render explicit HTTP and HTTPS addresses in displayed member and Agent text as accessible links. It SHALL preserve the surrounding text, punctuation, keyboard access and the original message. Each external link SHALL safely open the intended destination. User-provided markup and non-web schemes SHALL remain inert.

#### Scenario: Open a URL from a task conversation

- **WHEN** a member reads a prompt, an assistant response, a synchronized comment or a delegated result containing a web address
- **THEN** the displayed URL is actionable, surrounding punctuation stays outside its destination, and original content remains safely escaped

#### Scenario: Inspect a connected server or summary

- **WHEN** a member views a connection endpoint or expands text with a web address
- **THEN** an HTTP or HTTPS URL remains reachable by keyboard and an unsafe scheme cannot create an executable link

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

### Requirement: Post an update without suspending work

An authorized main Agent SHALL use `send_update` to publish a short progress note or optional question in its current thread without ending the run. Active runs and interrupt answers merge only the leading contiguous queued FIFO prefix matching their target `agent_id`, author, and model bindings, stopping at the first other-Agent, cross-author, or rebound barrier without skipping unconsumed inputs. Required answers MUST use `ask_user`, and progress sends no external notice.

#### Scenario: Continue after an optional question

- **WHEN** an Agent posts "I found two sources. Do you prefer a table?" while continuing its research and a member replies "Use a table"
- **THEN** both windows see the same progress message once, the task stays running and the supplement reaches the next eligible model turn. A later required question enters waiting with its own question ID.

#### Scenario: Keep supplements addressed to another thread Agent out of the active Agent's merge prefix

- **WHEN** `@architect` is running and the same member posts `"@architect Use a Markdown table"` followed by `"@perf-reviewer Check read replicas"`, and in a second run posts `"@perf-reviewer Check replicas"` first followed by `"@architect Add rate limits"`
- **THEN** in the first run `@architect` merges only the leading `"@architect Use a Markdown table"` supplement and stops at the `"@perf-reviewer ..."` barrier; in the second run the leading `"@perf-reviewer ..."` barrier prevents `@architect` from jumping ahead to absorb `"@architect Add rate limits"`, so `@perf-reviewer` and the subsequent `@architect` run execute in FIFO order without dropping or misdelivering any input.

### Requirement: Bound short waits inside the active run

An Agent with `sleep` SHALL be able to delay for 1 to 5 seconds at a time, at most 15 requested seconds per run shared across delegates. Waiting MUST remain asynchronous, count against the deadline and stop on cancellation, lease loss or a new member supplement. It creates no scheduled or background task.

#### Scenario: Interrupt a wait and preserve the run limit

- **WHEN** a member sends a supplement during a five-second sleep or concurrent Agents exceed the remaining wait allowance
- **THEN** the active wait ends early on the supplement, the message is processed once, over-limit calls fail before waiting and the deadline never moves.

### Requirement: Rename the current ordinary thread on owner request

A main Agent with `rename_thread` SHALL be able to rename only its current ordinary task, following an explicit request by the authenticated creator and confirmation of the exact title. The operation MUST leave the first message, task identity, activity history and Agent binding intact. Channel titles remain source-managed.

#### Scenario: Confirm or decline a new title

- **WHEN** the creator requests the title "Source comparison" and confirms the proposed change in the original conversation
- **THEN** the thread heading, Router card, task list and conversation tree show the title after refresh. A declined proposal, stale confirmation, invitee, built-in `general-purpose` subagent or Channel task cannot rename a thread.

### Requirement: Attribute new tool effects and prevent duplicate delivery

The platform SHALL link each new tool call to its task, run, executing scope, model turn and call ID. Preserve bounded metadata, outcomes and safe errors while excluding raw files, page bodies, patch text and credentials from diagnostics. A replay MUST NOT repeat committed effects. Superseded attempts cannot publish results or update the accepted checkpoint.

#### Scenario: Resume without repeating a patch or delivery

- **WHEN** a Worker completes a patch, update and export, then a later model call fails and the member reruns from the checkpoint on another Worker
- **THEN** the working files, single progress note and one immutable download remain visible. The prior receipts retain their original attribution. The rerun neither repeats those calls nor counts them again.

#### Scenario: Inspect a failed operation and a late result

- **WHEN** a malformed patch fails and a later fetch returns after the run lease transfers
- **THEN** the log distinguishes failure from superseded evidence. Only the winner can update resumable context. Diagnostics, live trace and optional exports omit raw inputs, file contents, page bodies, credentials and sensitive URL parameters.

### Requirement: Apply protocol-aware Agent reasoning defaults and per-turn overrides during execution

When `reasoning_enabled=true`, the Worker SHALL map effective effort (`low`, `medium`, `high`, `max`) deterministically within remaining `context_window` bounds (`reasoning_effort` on `openai`, output-bounded `thinking` on `anthropic`, and `thinking_level` on Gemini 3 versus `thinking_budget` on other `gemini` models), omit the entire reasoning field when disabled or stripped after explicit HTTP 400/422 rejection, and replay isolated same-protocol signatures.

#### Scenario: Per-turn reasoning effort maps across OpenAI, Anthropic, and Gemini connections

- **WHEN** Agents bound to `openai`, `anthropic` (normal window, a tight window with `500` remaining tokens, and an exhausted window with `<=0` remaining tokens), `gemini-2.5-pro`, and `gemini-3.1-pro-preview` run with `reasoning_enabled=false` and with `reasoning_enabled=true` across `low`, `medium`, `high`, and `max` overrides
- **THEN** `reasoning_enabled=false` completely omits `reasoning_effort`, `thinking`, and `thinkingConfig` (with `include_thoughts` unset rather than `false`); `reasoning_enabled=true` sends `reasoning_effort` (`low`..`max`) on `openai`, mutually exclusive `thinking_budget` (`2048`..`24576`) on `gemini-2.5-pro`, and `thinking_level` on `gemini-3.1-pro-preview`; and `anthropic` clamps `thinking.budget_tokens` below `max_tokens <= remaining_window`, sets `max_tokens=500` with `thinking` completely omitted when only `500` tokens remain, and stops before dispatch when `remaining_window <= 0`.

#### Scenario: Preserve signed thinking and thought blocks across multi-turn tool calls

- **WHEN** an `anthropic` or `gemini` run returns list-valued content blocks containing visible text, signed `thinking`/`redacted_thinking` or Gemini `thought_signature` metadata, and two parallel tool calls on Turn 1, then executes Turn 2 on the same protocol—or switches on Turn 2 to a cross-protocol fallback connection
- **THEN** `AIMessage.content` preserves the clean visible string text, parallel tool calls retain their exact order and IDs, Turn 2 on the same protocol replays the isolated signature blocks from `_agentos_protocol_replay`, and cross-protocol Turn 2 dispatch or `trace_payloads.input_delta` excludes foreign signature and `redacted_thinking` blocks without mutating stored messages.

#### Scenario: Provider rejecting reasoning parameters falls back cleanly

- **WHEN** an Agent with `reasoning_enabled=true` receives an HTTP 400 or 422 explicitly naming an unsupported reasoning/thinking parameter on primary target A (including a Gemini target rejecting `thinkingConfig`, followed by a later failover to reasoning-capable fallback B), versus receiving an unrelated HTTP 400 for malformed input
- **THEN** target A strips the entire reasoning/thinking field (`thinkingConfig`, `thinking`, or `reasoning_effort`) once (`reasoning_unsupported`) and retries without consuming transient retry attempts while fallback B still evaluates its own reasoning support independently, whereas the unrelated HTTP 400 fails immediately as `content_rejection` without stripping or retrying.

#### Scenario: Execute structured routing, compaction, subagents, and rubric grading across protocols

- **WHEN** workspaces configured separately with `openai`, `anthropic` (`reasoning_enabled=true`), and `gemini` (`reasoning_enabled=true`) connections execute automatic Router assignment (including an invalid candidate response), multi-Agent `stage_plan` (including a malformed plan), `general-purpose` subagent delegation, automatic and manual `compact_conversation`, `/verify` `ToolStrategy` rubric grading, and a turn returning malformed or unauthorized tool arguments
- **THEN** structured Router calls use `method="function_calling"` with extended reasoning disabled, an invalid Router candidate records `invalid_router_choice` on the `chat` span and fails the Run with `model_failed` while keeping `pending_routes` unbound for retry, a malformed `stage_plan` falls back to a single parallel Stage 0 (`invalid_stage_plan_fallback`), `anthropic` `/verify` grading suppresses `thinking` alongside forced `tool_choice`, compaction and subagents succeed, and invalid tool calls are rejected by `parse_calls`.

#### Scenario: Legacy claude api_compatibility versions execute under the bound connection protocol

- **WHEN** a pre-upgrade Agent version stored with `api_compatibility="claude"` executes a run bound to a workspace `anthropic` (or `openai` / `gemini`) connection
- **THEN** the Worker dispatches using the bound connection's `protocol` and completes the run instead of failing with `claude_api_not_supported`.

### Requirement: Manage sandbox projects from the conversation sidebar

A thread with sandbox controls MUST show one localized Sandbox projects section after Thread members and before Task threads in the right sidebar. It SHALL start collapsed, toggle independently by keyboard or pointer and keep its expanded state on same-view redraws. The section and its actions MUST remain within the panel area. Visibility changes SHALL preserve the draft, assignments, files and access rules.

#### Scenario: Hide and reopen project controls without changing the sandbox
- **WHEN** a participant opens a thread with sandbox controls, expands Sandbox projects, inspects files, then collapses and reopens it
- **THEN** the controls are accessible in the sidebar without covering messages. Toggling the heading preserves project state, the unsent draft and permissions. Owner-only actions remain restricted and history recovery remains available.

#### Scenario: Use the project section on a phone
- **WHEN** a participant opens Task threads on a phone, toggles Sandbox projects and switches interface language
- **THEN** the same localized section fits the available width. It retains its current state on redraw. Dismissing the panel area returns to the conversation without a floating card.

### Requirement: Stream live assistant answer drafts in the conversation view and parallelize read-only tools

While an Agent run is in flight, authorized thread viewers SHALL see redacted `60ms`-throttled live answer deltas and active/completed live tool progress pills stream inside the timeline and vanish immediately per run once persisted, paused, or cancelled, and intra-turn `read_only=true` external or MCP calls SHALL overlap concurrently after preceding mutating calls while mutating calls wait on prior calls.

#### Scenario: Watch live assistant answer tokens stream in the thread timeline and run read-only tools in parallel

- **WHEN** an authorized member opens `#thread/<id>` while an Agent streams visible answer text and invokes two `read_only=true` external or MCP tools alongside mutating tools in a turn
- **THEN** `#messages` displays the live streaming draft and live tool activity pills attributed to the executing Agent (even on tool-only turns prior to answer prose) without altering persisted `<article>` message counts until final commit, and the two `read_only=true` tool calls overlap concurrently while `read_only=false` calls preserve write barriers.

#### Scenario: Clear completed or cancelled per-run streaming drafts during multi-Agent handoffs

- **WHEN** Agent A finishes a reply and hands off to Agent B so the thread remains in `running` state, or a user cancels an in-flight run from the API before a terminal Worker frame arrives
- **THEN** Agent A's live streaming draft disappears as soon as Agent A's persisted reply or terminal run state arrives without leaving a duplicate draft bubble while Agent B continues streaming.

### Requirement: Execute Turn-0 pre-flight decision routing, sticky tool promotion, and effort selection

When a workspace default `kind="decision"` connection is active, Turn-0 execution SHALL use structured `choice` and `noul` questions in one batched request to route unmentioned tasks, pre-promote up to five deferred MCP tools stickily across resumptions and monotonically across later turns, select initial `reasoning_effort` when left automatic, and pre-identify matching bound skills with direct `read_file` guidance on both brand-new threads and subsequent turns.

#### Scenario: Route an unmentioned task and pre-unlock Top-K deferred MCP tools without mid-run cache churn

- **WHEN** a member submits an unmentioned task to a workspace with an active `gemini-decision-2` connection and an Agent binding deferred MCP tools, bound workspace skills, and `reasoning_enabled=true` with automatic `reasoning_effort`, the Run resumes from a checkpoint, and the member later posts a second user prompt in the same thread
- **THEN** `choice` routing selects the matching eligible Agent, the single Turn-0 pre-flight request promotes up to five deferred MCP tools (`noul >= 0.55`), selects `reasoning_effort`, and highlights matching bound `/skills/main/<name>/SKILL.md` paths (`noul >= 0.60`) via a tail supplement on the initial Turn-0 user message (`checkpoint_ref` unset) as well as later turns without mutating `system_prompt` or adding extra HTTP requests, checkpoint resume reuses the persisted state, and Turn 2 monotonically unions newly promoted tools while keeping subagent `/shared/` patch keys turn-unique.

### Requirement: Verify side-effect claims against recorded tool receipts before final completion

When an Agent enabled for file or external mutating tools produces a final reply and a workspace default `kind="decision"` connection is active, pre-finish verification SHALL exclude read-only Agents and internal coordination tools (`write_todos`, `send_update`, `sleep`), aggregate completed mutating receipts across the Run's continuation lineage, and prompt one corrective self-check when a reply claims unbacked mutations.

#### Scenario: Catch an unbacked mutation claim while passing honest status reports

- **WHEN** an Agent enabled for mutating MCP or file tools updates `write_todos` during execution and drafts a final reply claiming it created or updated an external resource despite zero successful mutating tool receipts across the Run lineage, versus a read-only Agent completing an analysis or a resumed Run referencing a mutation completed before `ask_user`
- **THEN** the decision check still flags the unbacked side-effect claim despite `write_todos` receipts (`noul >= 0.75` and low receipt-alignment `score`) and returns corrective feedback once before completion, whereas read-only Agents skip the decision check with zero extra calls and resumed Runs recognize prior mutating receipts from the same Run lineage.

### Requirement: Review, edit, or reject gated tool calls before execution

When a Run hits tool calls gated by the Agent version's `approval_policy`, the Worker SHALL save a `kind="tool_approval"` checkpoint and pause (`waiting`). Authorized thread members MAY approve, edit JSON arguments (keeping the tool name), or reject each call via `POST /api/threads/{thread}/tool-approval` to resume, whereas plain message replies targeting that `question_id` SHALL fail with HTTP 409 (`tool_approval_required`).

#### Scenario: Approve, edit arguments, and reject gated tool calls in one batch

- **WHEN** an Agent version configured with `approval_policy="sandbox_and_writes"` proposes two gated tool calls in a single turn, a client first attempts to answer the pending `tool_approval` `question_id` via `POST /api/threads/{thread}/messages`, and an authorized thread member then edits the JSON arguments of the first call and rejects the second call with feedback via `POST /api/threads/{thread}/tool-approval`
- **THEN** the Run pauses into `waiting` before dispatching either tool, the plain message reply fails with HTTP 409 (`tool_approval_required`) without consuming the checkpoint or stranding the question, `POST /api/threads/{thread}/tool-approval` rejects tool-name substitution or malformed non-object JSON with HTTP 422 and stale `question_id` replays with HTTP 409, the resumed Worker executes only the first call using the reviewer-edited arguments while returning a rejection notice for the second call without executing it, and the completed Run publishes the final reply.

### Requirement: Draft read-only plans in Plan mode before executing mutations

Submissions MAY set `execution_mode` (`act` or `plan`, defaulting to `act` for new turns and inheriting the paused Run's mode on question answers or automatic continuations). In `plan` mode, the Worker SHALL restrict main and `general-purpose` scopes to read-only tools, `write_todos`, and `ask_user`, avoid `delegated_to_lead` peer cancellation in `stage_plan`, and block all writes until approved in `act` mode.

#### Scenario: Inspect repository context in Plan mode and approve execution in Act mode

- **WHEN** a member switches the composer to `Plan` mode (without leaving `#router` or `#agents/<id>` stuck in `Plan` for unrelated future tasks), submits a single-Agent or multi-Agent request on Agents granted full write, deferred MCP, and collaboration capabilities, answers an intermediate `ask_user` prompt during planning, reviews the resulting plan reply, and clicks **Approve & Execute Plan**
- **THEN** every `Plan` segment (including the resumed Run after `ask_user`, peer continuations, and multi-Agent `stage_plan` stages where omitted peers are not cancelled as `delegated_to_lead`) exposes and permits only read-only tools plus `write_todos` and `ask_user` (blocking any attempted mutating call with zero side effects), the completed plan reply displays an **Approve & Execute Plan** action, and clicking it switches the thread submission to `execution_mode="act"` so the resumed Run executes the approved mutations on the existing thread checkpoint.
