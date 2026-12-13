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

When an Agent needs more information, the platform MUST save its question, end the current run and release the execution slot. An answer can resume only the target thread. Inputs in the same thread are processed in order.

#### Scenario: Two tasks make independent progress with one execution slot

- **WHEN** weather task A is waiting for a city, the same Router assigns task B to the GitHub assistant, and the user replies with “Shanghai” in A after B delivers its README answer
- **THEN** B finishes first. A starts a new run in its original thread and looks up the weather in Shanghai. The Router contains exactly two tasks, each with its own messages and results.

#### Scenario: A supplement arrives during execution before the Agent asks a question

- **WHEN** the user sends the Simplified Chinese message meaning “Please reply in English” in the weather thread during a run, and the assistant then asks for the city
- **THEN** the task shows as running throughout the first run. When the question appears, the original thread saves the pending question and its ID and releases the execution slot. Other tasks can continue. When the user answers that question with “Shanghai”, the resumed run receives both the earlier language preference and the answer. The earlier supplement leaves the question pending until an answer arrives.

#### Scenario: The Worker continues after the user leaves the page

- **WHEN** the user submits a request, closes the page and later reopens the thread
- **THEN** the user sees the result or pending question produced on the server. Refreshing does not dispatch the task again.

#### Scenario: Ask about previously collected evidence in the same thread

- **WHEN** the user asks for the original content of a previously read README or weather receipt
- **THEN** the Worker restores the available tool calls and results in execution order when the thread resumes. The model can answer from the recorded snapshot. Restoring evidence incurs no additional tool call or tool count and introduces no material from other threads. A request for the latest information can trigger a fresh read.

#### Scenario: A replaced Worker receives a late tool result

- **WHEN** a Worker loses its lease while reading from an external tool and a replacement Worker has taken over the same run
- **THEN** the late tool receipt remains traceable and only calls that actually occurred are counted. The write distinguishes valid evidence from a superseded result. Subsequent model context and delivery use only valid results.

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

The platform MUST persist timestamped, observed execution events scoped to the task and grouped by run. The interface shows the routing method, actual selection, a summary of model actions, tool requests, receipts and the reason execution ended. Store only the fields needed for display. Exclude private model reasoning, authorization headers and raw response bodies.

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

The platform MUST record model requests, actual receipts and tool evidence against their task and run, including calls made during delegation. A duplicate notification for the same call counts once. Missing usage retains the existing not-reported or partially-reported indicators.

#### Scenario: Duplicate events and superseded execution

- **WHEN** the same model or tool completion event arrives more than once, or an old Worker returns a result after its lease has transferred
- **THEN** each call ID counts once in its run. Each independent retry's request remains traceable. Superseded tool results also remain traceable. Their content cannot enter the current checkpoint's resumable evidence or overwrite a delivered result.

#### Scenario: Inspect framework file tools and actual subagent execution

- **WHEN** the parent Agent or a delegated subagent runs a virtual file tool, or the delegation tool returns an execution result
- **THEN** the thread detail shows the actual completed or failed receipts by run, model call and tool call ID. Usage totals count unique executed calls.
- **AND** tool receipts contain only metadata. They exclude file contents, delegation instructions and the subagent's full answer.

### Requirement: Coordinate asynchronous child tasks in one top-level conversation

The platform SHALL keep the user's original task and thread as the place to follow a delegated request. Each configured child SHALL have its own durable assignment, Agent version, execution status and evidence. Waiting for children or human input SHALL release the Worker. The accepting Agent SHALL resume on the original thread and publish one synthesis for the delegation.

#### Scenario: One Worker serves two children while a question is pending

- **WHEN** a user asks the Project Agent in Router for the installation steps in the public `pallets/flask` README and the current weather at an unspecified venue, and the Weather child asks for the city
- **THEN** the same single-slot Worker can finish the GitHub child while the Weather child remains waiting. Router and the top-level task list show one project task. From its thread the user can see each child, its status and its result, and open its details.
- **AND** after the user answers the Weather question in the parent with “Shanghai”, only that child resumes. The Project Agent posts one final reply on the original thread with the sourced README steps or a sourced statement of their absence, and the observed weather. Synthesis reuses the children's evidence.
- **AND** if the same model turn asks a question and delegates independent work, the clarification remains actionable and the independent work can proceed. A successful synthesis preserves the installation finding, its README source and the city, temperature and units from the weather receipt even when the parent model omits or contradicts them.

#### Scenario: The parent needs an answer for its own work

- **WHEN** the parent delegates an independent assignment and asks the member to name the repository it should read, or to supply the title for the final deliverable
- **THEN** the member's repository answer authorizes that read once, and a further clarification or Worker restart preserves the accepted child results. The parent publishes the sourced finding and the child's completed work together.
- **AND** when the member confirms a title or format, the published answer retains that choice alongside the verified facts.

#### Scenario: Questions and shared updates stay attached to their children

- **WHEN** two children have pending questions and an invited member answers one from the parent using a suggested option or free text
- **THEN** the answer reaches that child's question exactly once, including on a retried submission. The other question remains available. Members see the accepted answer and updated statuses after refresh and across windows. A general message with no question target is a parent message.
- **AND** child details and replies use the parent thread's member access, including direct child links. Interface labels follow the selected English or Simplified Chinese locale.
- **AND** the parent card shows the accepted answer and its author to other members and after refresh, including while the child is queued or running. A resolved question is no longer displayed as pending.

#### Scenario: Replacement Worker finishes a partially completed request

- **WHEN** the Worker restarts after one child has finished and another has a pending question, and a member replies after reconnecting
- **THEN** the new Worker resumes the pending child. The parent uses the previously accepted child result. Replayed dispatches or terminal notifications produce one child per accepted assignment and one final reply for the batch.

#### Scenario: One child fails and a sibling succeeds

- **WHEN** all children have reached terminal states and a required child reports a failed tool call
- **THEN** the parent delivers the verified sibling result with its source and identifies the unavailable part with a safe reason. The parent is visibly incomplete or failed. A child waiting for input keeps the request open.

### Requirement: Attribute delegation evidence and usage to the executing Agent

The platform SHALL attribute each model request, reported usage, estimated cost and tool outcome to the parent or child run that produced it. The root thread SHALL expose a breakdown by assignment and the total across the request. Workspace aggregates SHALL count each actual call once.

#### Scenario: Inspect child results and reconcile the total

- **WHEN** the GitHub child reads a README, the Weather child looks up the confirmed city, and the parent model produces the final reply
- **THEN** the user can inspect the responsible Agents, their statuses and their own run receipts. The two business calls are counted under their respective children. The parent model call belongs to the parent.
- **AND** the root total reconciles with its parent and child runs. Refreshing the results or displaying the same call in the workspace total preserves the original count, reported usage, and cost coverage.

### Requirement: Recover progress after a Worker interruption

The platform SHALL allow at most three claimed executions of one run. Its Workers SHALL tolerate transient SQLite busy and locked conditions at the queue and lease boundaries, and preserve the association between answers and their interrupt when a member resumes a thread after a mismatch.

#### Scenario: Process loss repeatedly expires a run's lease

- **WHEN** three Workers in succession claim the same run and each disappears before committing a terminal result
- **THEN** after the third lease expires the queue records a single terminal failure, offers subsequent work, and each subsequent user request receives its own attempt budget
- **AND** a late result from any previous lease cannot replace the terminal failure

#### Scenario: SQLite contention during queue or lease operations

- **WHEN** the database reports a temporary busy or locked condition during claim, lease renewal or terminal publication
- **THEN** the Worker survives and resumes polling after contention clears. Actual committed run state and valid lease ownership determine whether work is reclaimable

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

Each new member message or answer that starts execution SHALL use the current explicit connection of the assigned Agent, or the workspace default if inherited. The system SHALL persist the selection when it accepts that input for the assigned Agent. A routing model call SHALL use the workspace default and the assigned Agent SHALL use its own effective connection once selected. A delegated Agent's initial turn SHALL resolve its own model at dispatch.

#### Scenario: Continue a reviewed PR with another model

- **WHEN** Qwen completes a review, the author changes the Agent to GLM, and a member asks to merge the PR in the same thread
- **THEN** GLM receives the earlier review in context. The original tool grants and applicable GitHub execution identity govern the requested operation. The two turns show their respective model calls and actual tool outcomes.

#### Scenario: Change the model while a turn is active

- **WHEN** the author changes a model after a message has been accepted but before its queued, running or recovered execution completes
- **THEN** all provider requests for that Agent turn use the recorded connection and model. The next accepted user follow-up resolves the new selection.

#### Scenario: Change the inherited default

- **WHEN** the administrator changes the default and users send new messages to an inheriting Agent and an explicitly configured Agent
- **THEN** only the inheriting Agent follows the new default. A Router model call uses the new default and a delegated specialist uses its own effective connection.

### Requirement: Preserve model attribution across a switch

The platform SHALL associate requests and receipts with the executing turn, its connection and its model. Usage and estimated costs SHALL derive from actual receipts and configured pricing under existing coverage rules.

#### Scenario: Inspect a thread that used two models

- **WHEN** a member reopens a thread that received responses from two connections
- **THEN** the execution log distinguishes the two turns and their models. The usage breakdown and totals include their respective reported tokens exactly once, retaining existing unknown-price and missing-receipt indications.

### Requirement: Validate assignment inputs before dispatch

The Worker SHALL check each declared business tool and the acting member's applicable MCP connection before creating workspace children. A brief that refers a child to a parent saved-result file SHALL stay with the parent. The platform SHALL allow self-contained assignments to a configured child with no business tools.

#### Scenario: Unavailable input or tool

- **WHEN** any assignment depends on a parent saved-result path, lacks a tool declaration, or requires an unavailable business tool or personal connection
- **THEN** no children are created for the batch, the reason is recorded and the parent can continue using its own evidence and authorized tools

#### Scenario: Self-contained assignment

- **WHEN** the brief supplies the necessary material and declares an empty tool list
- **THEN** a configured child may process the brief without inheriting the parent's tools or files

### Requirement: Pageable tool evidence

The Worker SHALL preserve physical lines in plain text and simple MCP text results for model access. Stored business receipts SHALL retain the original provider payload.

#### Scenario: Review a later hunk

- **WHEN** an enabled tool returns a multi-line diff above the framework eviction threshold
- **THEN** the agent receives a saved-result path and can search or page that file to inspect later hunks in the same thread

#### Scenario: Structured results keep their meaning

- **WHEN** a tool returns structured or mixed content
- **THEN** the model-facing representation preserves all fields and the receipt retains its original shape

### Requirement: Saved tool evidence in the execution log

The thread SHALL record successful result offloads and correlate reads and searches of that evidence with the originating call. Diagnostics SHALL omit file contents, search text and unrelated private paths.

#### Scenario: Inspect use of saved evidence

- **WHEN** a result is saved and the agent searches it or reads a page
- **THEN** the execution log identifies the source result, virtual path, saved line count and the requested read window where specified, with the operation status

### Requirement: Streamed model turns during a review

The Worker SHALL consume supported model streams incrementally and assemble one model turn and its usage from the resulting events.

#### Scenario: A long generation keeps producing data

- **WHEN** total generation exceeds the configured read timeout but the interval between received data stays within it
- **THEN** the turn can complete, fragmented tool calls are assembled by index and validated before execution, and reported usage is counted once

#### Scenario: A stream stalls or ends prematurely

- **WHEN** no initial data arrives before the read deadline, the stream stalls, or it closes with an incomplete tool call
- **THEN** the execution log distinguishes the observed failure and records available first-data and last-data timings, incomplete calls never execute, and missing usage remains unreported

### Requirement: Run-local reuse of authorized MCP sessions

The Worker SHALL reuse initialization across calls to the same MCP server within a run and effective authorization identity, and release the session when that scope ends.

#### Scenario: Repeat reads and change identity

- **WHEN** one run reads several files with the same credential revision and another run or a changed credential accesses the same server
- **THEN** the first group initializes once, the new scope initializes separately, and the log distinguishes initialization time from operation time while preserving receipt order

### Requirement: Resume incomplete file reviews

The Worker SHALL preserve delivered evidence, outstanding gaps and the reviewed revision when an individual call fails, and SHALL continue the run from the available evidence.

#### Scenario: An independent file read fails

- **WHEN** one source cannot be read and the other requested sources are reviewable
- **THEN** the assistant returns supported findings for the available sources, identifies the unavailable source and the reason for the gap, and a continuation on the same revision retries it using the saved results already delivered

#### Scenario: The revision or authorization changes

- **WHEN** a partial review resumes after the reviewed revision changes or a credential expires
- **THEN** the Worker rechecks the revision before reusing findings and pauses operations requiring the credential until the authorized member reconnects

#### Scenario: A write has an unknown outcome

- **WHEN** an external publication loses its response after submission
- **THEN** the Worker reconciles the publication outcome before any repeat submission and exposes unresolved status if the outcome cannot be established

### Requirement: Follow web addresses from conversation text
The workspace SHALL render explicit HTTP and HTTPS addresses in displayed member and Agent text as accessible links. It SHALL preserve the surrounding text, punctuation, keyboard access and the original message. Each external link SHALL safely open the intended destination. User-provided markup and non-web schemes SHALL remain inert.

#### Scenario: Open a URL from a task conversation

- **WHEN** a member reads a prompt, an assistant response, a synchronized comment or a delegated result containing a web address
- **THEN** the displayed URL is actionable, surrounding punctuation stays outside its destination, and original content remains safely escaped

#### Scenario: Inspect a connected server or summary

- **WHEN** a member views a connection endpoint or expands text with a web address
- **THEN** an HTTP or HTTPS URL remains reachable by keyboard and an unsafe scheme cannot create an executable link

### Requirement: Apply Agent reasoning defaults and per-turn overrides during execution

When an Agent uses `api_compatibility="openai"` and `reasoning_enabled=true`, the Worker SHALL send `reasoning_effort` using the run override if supplied or else the Agent default, and SHALL strip `reasoning_effort` and retry if the provider rejects it with HTTP 400 or 422. When `reasoning_enabled=false`, the Worker SHALL omit `reasoning_effort`. When `api_compatibility="claude"`, the Worker SHALL fail the run with `claude_api_not_supported`.

#### Scenario: Per-turn reasoning effort overrides the Agent default

- **WHEN** an Agent is configured with `reasoning_enabled=true` and `reasoning_effort="medium"`, and a user submits a task or reply with `reasoning_effort="low"`
- **THEN** the outgoing OpenAI-compatible model request includes `"reasoning_effort": "low"` and the `model_request` trace records `"reasoning_effort": "low"`

#### Scenario: Provider rejecting reasoning_effort falls back cleanly

- **WHEN** an Agent has `reasoning_enabled=true` and the provider returns HTTP 400 mentioning an unsupported `reasoning_effort` parameter
- **THEN** the Worker retries the request without `reasoning_effort` and completes the run

#### Scenario: Claude compatibility reports an explicit unsupported error

- **WHEN** an Agent configured with `api_compatibility="claude"` executes a run
- **THEN** the Worker does not call the OpenAI endpoint and fails the run with `claude_api_not_supported`

### Requirement: Mixed tool batches finish with ordered receipts
The Worker SHALL apply receipt ordering to every tool call in the parent model turn, including calls completed directly by filesystem middleware. Independent reads MAY execute concurrently. Each completed read SHALL produce one receipt under its original call ID in declaration order. A failed or cancelled call SHALL release its place without allowing later receipts to overtake earlier unfinished calls.

#### Scenario: Two history reads followed by a saved-result read
- **WHEN** one model turn requests two distinct transcript reads followed by a read of saved tool output
- **THEN** the next model turn receives all three results in declaration order and can deliver its answer in the same run
- **AND** the thread records exactly one receipt for each read in that order

#### Scenario: Independent reads overlap and one fails
- **WHEN** several independent reads overlap and one handler returns an error
- **THEN** the remaining reads finish, their receipts retain declaration order, and the model can respond with the available evidence

#### Scenario: A waiting sibling is cancelled
- **WHEN** the middle call is cancelled while an earlier call is unfinished
- **THEN** the surviving later call can commit its receipt after the earlier call finishes and batch state is released

#### Scenario: Direct local readers share the ordered receipt queue

- **WHEN** the parent mixes file windows, structured queries, child evidence or Skill reads in a tool batch
- **THEN** every finished read has exactly one success or failure receipt in declaration order before the next model turn
- **AND** local lookups do not consume external dispatch slots

#### Scenario: Resume a declined delegation in the middle of a tool turn

- **WHEN** the first tool has finished, a later delegation interrupts and the parent must continue after the delegation is declined
- **THEN** the resumed batch waits only for interrupted calls that will execute again
- **AND** completed siblings are neither repeated nor awaited again and the next model turn sees every result once in declaration order

### Requirement: Remember delivered tool evidence

The Worker SHALL expose delivered intervals and outstanding evidence to the next turn for any authorized tool. It SHALL merge coverage within a snapshot, or across receipts only when authorized origin, resource ID, immutable revision, representation and source coordinates match. Call signatures identify requests independently of source identity. Delivery alone SHALL NOT establish a review finding.

#### Scenario: Manifest and item windows retain their source coordinates

- **WHEN** the model receives only a collection manifest preview
- **THEN** the Worker credits no source lines for that preview
- **AND** a read of an item contributes only its delivered lines translated to the parent source, with no double credit on overlapping root reads

#### Scenario: Unsuccessful queries do not establish progress

- **WHEN** consecutive queries miss keys or return no matches in a saved collection
- **THEN** each such turn advances the no-progress streak regardless of the key or filter spelling
- **AND** only new nonempty successful results on that source count as new matches

#### Scenario: Read overlapping windows

- **WHEN** an Agent receives lines 1–40 and then 31–60 of the same source at the same revision
- **THEN** its next turn can identify lines 1–60 as delivered, including 20 new lines from the second read
- **AND** a different saved-result handle for the same source and representation preserves that coverage

#### Scenario: Opaque pages have no shared identity

- **WHEN** two independent tools or requests return overlapping plain text without a verified common snapshot or stable versioned resource identifier
- **THEN** the Worker retains separate receipts and does not claim merged source coverage from matching text, arguments or line numbers alone

#### Scenario: Recover coverage within the same run

- **WHEN** a replacement Worker resumes the same run and authorization on the same returned revision
- **THEN** the Worker restores the delivered ranges and consecutive no-progress count
- **AND** another revision, task or authorization scope cannot inherit that coverage

#### Scenario: Track a source that is not a pull request

- **WHEN** an enabled tool from any registered server returns a multi-line document that the Worker saves as evidence and the Agent reads two windows of it
- **THEN** the next model turn identifies the delivered lines of that document, with no pull request URL, provider preset or selected Skill anywhere in the thread

### Requirement: Summarize a run that stops gathering evidence

The Worker SHALL evaluate progress once per completed evidence-gathering model turn. An evidence turn is a turn that returns or reads back saved evidence. Three consecutive evidence turns with no new evidence SHALL end evidence collection and allow at most one tool-free summary request for that run. The thread SHALL retain the trigger, existing evidence and actual model outcome.

#### Scenario: Course correction before synthesis

- **WHEN** two consecutive evidence turns deliver no new evidence
- **THEN** the next ordinary model request includes the repeated references and known gaps with an opportunity to change approach, without an extra model call
- **AND** new evidence resets the streak; one more stale evidence turn triggers the existing synthesis reservation

#### Scenario: Resume productive reading

- **WHEN** two turns repeat earlier evidence and the next batch of reads or searches delivers at least one previously unseen source line
- **THEN** the consecutive count resets to zero, even if other calls in that batch repeat earlier evidence

#### Scenario: Repeated searches and reads trigger synthesis

- **WHEN** three consecutive evidence turns yield only previously delivered lines or matches, empty results, or failed calls
- **THEN** the Worker records the transition once in the execution log and issues a summary request without tools
- **AND** the final reply identifies supported findings, the scope actually assessed and any remaining gaps

#### Scenario: A summary request is rate-limited

- **WHEN** the provider returns HTTP 429 during forced synthesis
- **THEN** the run records the provider failure and retains its available evidence and findings
- **AND** the Worker does not restart evidence collection or report a completed review

#### Scenario: A turn without saved evidence is not an evidence turn

- **WHEN** an Agent completes turns that neither return nor read back saved evidence, or recovers previously unseen non-empty lines of a compacted turn via `/run_history/` alongside a saved-evidence reread
- **THEN** the Worker records no progress penalty for non-evidence turns and resets the no-progress streak only when `/run_history/` delivers new non-empty line intervals (ignoring empty pages or repeated lines requested with different limits)

### Requirement: Continue with an unavailable source

The Agent SHALL continue with available evidence when an authorized source is unavailable and SHALL disclose that source in the thread report. A tool description, an Agent instruction or a selected Skill MAY supply the localized label for an unavailable source; the Worker SHALL NOT derive one from a provider name.

#### Scenario: An optional source is unavailable

- **WHEN** an enabled tool denies access to a source the Agent requested while other evidence is available
- **THEN** the failed call remains visible as a receipt, the Agent can deliver its findings from the available evidence, and the report identifies the source as unverified in the workspace language
- **AND** the Worker does not retry with another credential or infer a result for the unavailable source

#### Scenario: A denied write remains a failed operation

- **WHEN** a publication or other operation outside the read policy is denied
- **THEN** the Worker retains the original failure or approval flow and does not report a successful write

### Requirement: Return an ordinary tool failure to the model

The Worker SHALL return a provider error, an invalid argument or an unreachable endpoint to the model as that call's failed result and SHALL continue the run. Authentication, authorization, approval, lease supersession and unresolved publication outcomes SHALL keep their existing behavior.

#### Scenario: A failing tool call does not end the run

- **WHEN** an enabled tool returns a provider error, an invalid argument or an unreachable endpoint during a multi-step task
- **THEN** the model receives the failure and its reason as that call's result, the run continues, and the final reply reports what the failed call prevented

### Requirement: Bound evidence replay and expose saved results

The Worker SHALL bound the evidence text replayed to the model and SHALL expose the size and outstanding positions of every saved result. It SHALL apply one eviction threshold to tool results and a separate, larger read-back window to reads of saved evidence, and SHALL evict by result size rather than by tool identity.

#### Scenario: Read distinct windows together

- **WHEN** a saved result exceeds the inline limit
- **THEN** the model receives its first bounded window, its total length and the positions of its outstanding windows, and can request several windows by offset in one turn without searching for names first
- **AND** the preview encourages reading large windows or batching multiple `read_file` calls in one turn while treating any raw JSON wrapper as secondary so models avoid tiny serial slices and redundant raw-JSON rereads

#### Scenario: A short result is not paged

- **WHEN** a tool result fits within the inline limit
- **THEN** the model receives it in full and the Worker creates no saved handle for it

#### Scenario: Index and unpack large structured collections

- **WHEN** an enabled tool returns a large JSON object containing multi-line string fields or a JSON collection of structured records exceeding the inline limit
- **THEN** the Worker renders multi-line string fields as physical lines rather than single-line escaped strings, preserves the lossless payload under the raw handle, and for collections of eight or more records exposes a line-offset index handle in the preview derived solely from short scalar attributes without hardcoding provider field names

### Requirement: Reserve one summary at the run input budget

The Worker SHALL transition to at most one tool-free summary when cumulative reported input for that run reaches 1,500,000 tokens, including cached input once and excluding output, and SHALL reserve a default 600-second finalization window (bounded separately by the per-call stream idle read timeout) for that summary. The log and report SHALL explain the collection stop and expose outstanding coverage. A failed parent summary SHALL retain its actual failure cause.

#### Scenario: A final answer arrives at the limit

- **WHEN** the run reaches the input or turn limit on a model response that already provides its final answer
- **THEN** the Worker publishes that answer and records the receipt without requesting another summary

#### Scenario: Cross the limit while proposing tools

- **WHEN** a model receipt brings a run to or above the threshold and requests more tools
- **THEN** the Worker suppresses those calls, records the cumulative input and limit, and attempts one summary using available evidence within the remaining finalization interval
- **AND** a replacement Worker cannot repeat a reserved summary or reset the run budget

#### Scenario: Summary fails after the limit

- **WHEN** the summary fails or is rate limited
- **THEN** the execution log identifies the summary stage and failure cause and the run retains existing evidence

#### Scenario: Missing usage cannot prolong a tool loop

- **WHEN** the provider omits usage and the Agent continues proposing calls with short results
- **THEN** the finite default run turn ceiling applies without a Skill, suppresses the crossing proposal and permits one tool-free summary; missing input remains unreported

#### Scenario: The budget does not depend on the task

- **WHEN** an Agent chats, reads metadata only, or calls an enabled tool that returns no saved evidence
- **THEN** the run input budget still applies and the Worker adds no review guidance or provider instruction to the platform prompt

### Requirement: Execute a tool batch concurrently and keep receipt order

The Worker SHALL execute the tool calls of one model turn concurrently where the tools permit it and SHALL commit their receipts in the order the model declared them. Coverage accounting SHALL treat the batch as one progress decision.

#### Scenario: Batch independent reads

- **WHEN** a model turn proposes several independent reads
- **THEN** their durations overlap, their receipts appear in model-declared order, and the coverage event for that turn is recorded once

#### Scenario: One failing or cancelled call does not disrupt sibling reads

- **WHEN** one call in a concurrent read batch fails on a shared MCP session or is cancelled while waiting to commit its receipt
- **THEN** in-flight sibling reads on that session are not torn down out from under them, teardown errors do not mask authorization failures or leak other open sessions, and later slots in the batch are still released without deadlock

### Requirement: Classify a failed model call

The Worker SHALL classify each model call failure as a timeout, a rate limit, an authentication failure, a content rejection or a transport error, and SHALL record that class and the attempt count in the execution log. The per-call timeout SHALL be separate from the run deadline.

#### Scenario: A call that exceeds the read timeout

- **WHEN** a model call produces no output before the per-call timeout
- **THEN** the Worker records a timeout rather than an undifferentiated model failure, and the run deadline still applies separately

### Requirement: Retry a recoverable model call

For eligible collection requests the Worker SHALL retry a timeout that produced no output, a rate limit and a transport error with exponential backoff, and SHALL NOT retry an authentication failure or a content rejection. Reported usage SHALL be counted once per receipt. The reserved final summary SHALL make at most one provider attempt, including across retries, fallback and Worker replacement.

#### Scenario: A rate-limited call is retried

- **WHEN** the provider returns HTTP 429 for an eligible collection request
- **THEN** the Worker retries it with backoff, records the rate-limit class and the attempt count, and continues the run when a later attempt succeeds

#### Scenario: An authentication failure is not retried

- **WHEN** the provider rejects the model credential
- **THEN** the Worker records the authentication class, makes no further attempt and ends the run with that reason

#### Scenario: A retried call counts its usage once

- **WHEN** a model call is retried and a later attempt completes
- **THEN** the reported input and output of the completed attempt are counted once, and attempts that produced no output add nothing

### Requirement: Back off without amplifying load

The Worker SHALL wait exponentially between retries, SHALL add random jitter to each wait, and SHALL honor a provider's Retry-After indication when one is present. It SHALL bound the attempt count and the total elapsed retry wait time without truncating an already-started retried or non-streaming compatibility response, which SHALL retain its own per-call timeout. It SHALL NOT layer its own retries on a client library that already retries.

#### Scenario: Concurrent runs do not synchronize

- **WHEN** several runs retry the same provider after a rate limit
- **THEN** their waits differ, so they do not arrive together

#### Scenario: A Retry-After indication is honored

- **WHEN** the provider indicates a retry delay
- **THEN** the Worker waits at least that long instead of its own computed delay

#### Scenario: A retried response keeps its full generation timeout

- **WHEN** an eligible collection request retries after HTTP 429 or downgrades from streaming for compatibility, and the subsequent response streams or completes over longer than the retry wait budget
- **THEN** the Worker allows that response to complete under its per-call timeout and also flushes any trailing SSE event before EOF or tool-call delta lacking an explicit index

### Requirement: Separate an exhausted quota from a transient rate limit

The Worker SHALL distinguish a rate limit that clears with time from one that reports an exhausted credit balance, a spend limit or a usage limit. An exhausted limit SHALL NOT be retried and SHALL end the run with a reason that identifies the quota.

#### Scenario: An exhausted credit balance is not retried

- **WHEN** the provider reports an exhausted credit balance, spend limit or usage limit
- **THEN** the Worker makes no further attempt and ends the run with a reason that identifies the quota

#### Scenario: A transient rate limit is retried

- **WHEN** the provider reports a rate limit that does not indicate an exhausted quota
- **THEN** the Worker retries with backoff and records the rate-limit class

### Requirement: Fall back to a configured model connection

For eligible collection calls, the Worker SHALL use a fallback model connection only when the executing Agent version names one and the primary connection has exhausted its retries. It SHALL record the switch and attribute reported usage to the connection that produced it. It SHALL NOT switch for an authentication failure or a content rejection.

#### Scenario: The primary connection is exhausted

- **WHEN** an Agent version names a fallback connection and the primary connection fails every retry
- **THEN** the Worker continues the turn on the fallback connection, records the switch, and attributes the resulting usage to the fallback connection

#### Scenario: No fallback is configured

- **WHEN** the primary connection fails every retry and the Agent version names no fallback
- **THEN** the run ends with the classified reason and no second connection is used

### Requirement: Compact the conversation history

The Worker SHALL bound the message history replayed to the model. When the history exceeds its budget the Worker SHALL replace older turns with a compact summary that retains recorded findings, evidence references, delivered coverage, outstanding gaps and unresolved questions. Compaction SHALL preserve valid tool-call and tool-result pairing and SHALL NOT remove a receipt from the store.

#### Scenario: A long run is compacted without losing coverage

- **WHEN** a run's history exceeds its budget after many evidence turns
- **THEN** the outgoing request carries a summary that still identifies the delivered coverage, the outstanding gaps and the recorded findings, and the next turn can continue from it

#### Scenario: Compaction keeps tool-call pairing valid

- **WHEN** compaction removes turns that contain tool calls
- **THEN** the outgoing request contains no orphaned tool call or orphaned tool result

#### Scenario: Receipts remain retrievable after compaction

- **WHEN** a compacted turn's evidence is needed again
- **THEN** the model can retrieve the original receipt and its saved handle in full

### Requirement: Compact the oldest history and keep recent turns intact

The Worker SHALL express the history budget as a fraction of the effective model context window. Compaction SHALL replace the oldest tool-call records first and SHALL keep the most recent turns in their complete form, so the model can see where it stopped. The summary SHALL carry a retrievable reference to the compacted transcript.

#### Scenario: The oldest half is compacted

- **WHEN** the history exceeds its budget
- **THEN** the oldest tool-call records are replaced by the summary and the most recent turns remain complete

#### Scenario: The summary points back to the transcript

- **WHEN** a detail from a compacted turn is needed again
- **THEN** the summary identifies where the original turns can be retrieved, and the receipt store still holds them

#### Scenario: Deep multi-batch runs stay within budget without extra model calls

- **WHEN** a run accumulates dozens of parallel tool turns so first-tier summaries alone still exceed the history budget
- **THEN** the Worker further condenses the oldest tool turns into compact receipt pointers that preserve tool-call pairing, assistant-authored findings, unverified/error metadata and `/run_history/` retrieval while keeping recent turns readable, keeps the history budget fraction consistent during final synthesis to preserve KV-cache prefix reuse (injecting `/working_notes.md` when present), and overrides any framework-injected LLM summarization middleware so the deterministic projection adds zero extra model requests. Any separately authorized Worker semantic summary above its threshold is metered independently

### Requirement: Detect a non-productive loop

The Worker SHALL treat repeated call signatures as a loop signal. Reuse requires an authorized immutable snapshot covering the requested window. A fresh read of a mutable or unknown source SHALL remain possible. A finite run-level model-turn ceiling SHALL bound collection even when all results are inline or token usage is absent.

#### Scenario: Reread an immutable window

- **WHEN** the Agent repeats a read of a known immutable saved window and the current authorization still permits access
- **THEN** the Worker can supply the earlier evidence and record a reread with zero new lines and no remote dispatch

#### Scenario: Poll a live source with identical arguments

- **WHEN** the same status query returns running twice and the source subsequently changes to done
- **THEN** the next authorized poll within budget can reach the source and deliver the new state; identical arguments alone cannot substitute a stale receipt

#### Scenario: A run reaches its turn ceiling

- **WHEN** a run reaches its configured turn ceiling
- **THEN** the Worker ends evidence collection, records the ceiling, and issues at most one tool-free summary

#### Scenario: In-process task subagents are bounded by the evidence harness

- **WHEN** a model invokes the framework `task` subagent and the subagent stalls on repeated reads, hits its per-subagent turn cap, or reaches a run-wide input/turn/time limit
- **THEN** the subagent enforces the same coverage, repetition, dispatch and budget guards and concludes with one tool-free summary back to the parent without consuming the parent's `review_synthesis` reservation
- **AND** if the subagent's own synthesis times out or fails, the Worker records `review_summary_failed` and returns a recoverable partial/failure message to the parent instead of aborting the parent run

#### Scenario: Nested and late-budget subagent spawns are blocked

- **WHEN** an in-process `task` subagent attempts to invoke `task` recursively, or a parent proposes `task` after spending at least 80% of the run's input-token, model-turn, or collection-time budget
- **THEN** the Worker rejects the `task` call without launching a subagent, records `subagent_blocked` in the execution log, and instructs the model to complete or synthesize directly from gathered evidence

### Requirement: Count a repeated call signature once per turn

The Worker SHALL compare a proposed call with earlier calls by tool identity and normalized arguments, so that argument key order cannot hide a repeat. A repeat SHALL count only when the model has already seen the earlier result, and identical calls within one model turn SHALL count once. A repeat SHALL require an identical result as well as identical arguments.

#### Scenario: Five identical calls in one turn

- **WHEN** one model turn proposes the same call five times
- **THEN** the Worker counts one repetition for that turn rather than five

#### Scenario: Reordered arguments do not hide a repeat

- **WHEN** a model proposes the same call with its argument keys in a different order
- **THEN** the Worker recognizes the same signature

#### Scenario: A retry that returns a different result

- **WHEN** a call with identical arguments returns a different result from the earlier attempt
- **THEN** the Worker does not count it as a repetition and the call executes

### Requirement: Escalate a repeated call signature

The Worker SHALL escalate a repeated signature through an observe tier at two consecutive repetitions, a block tier at three and a stop tier at six. At the block tier the Worker SHALL NOT dispatch the call and SHALL return a tool result stating that repetition will not change the outcome. At the stop tier the Worker SHALL end evidence collection and allow at most one tool-free summary. Escalation SHALL NOT block a mutable source, a live status operation or an operation of unknown freshness.

#### Scenario: The block tier returns an explanatory result

- **WHEN** a signature reaches its third consecutive repetition on an immutable source
- **THEN** the Worker dispatches nothing, returns a tool result stating that repeating the call will not change the outcome, and the run continues

#### Scenario: The stop tier ends collection

- **WHEN** a signature reaches its sixth consecutive repetition
- **THEN** the Worker ends evidence collection, records the reason, and issues at most one tool-free summary

#### Scenario: Escalation never blocks a live source

- **WHEN** a signature repeats against a mutable source, a live status operation or an operation of unknown freshness
- **THEN** the call executes at every tier, because a fresh response can change the outcome

### Requirement: Detect a repeating tool pattern

The Worker SHALL detect an ordered sequence of tool names that repeats across consecutive model turns while delivered coverage does not grow and the ordered response digests repeat. A sequence SHALL count as a cycle when the same ordered sequence appears in at least two consecutive repetitions. The Worker SHALL record the cycle and SHALL end evidence collection, allowing at most one tool-free summary.

#### Scenario: A read-edit-execute cycle repeats

- **WHEN** the same ordered sequence of tool names appears in three consecutive model turns and both delivered coverage and ordered results are unchanged across them
- **THEN** the Worker records the cycle, ends evidence collection and issues at most one tool-free summary

#### Scenario: A productive pattern is not a cycle

- **WHEN** the same ordered sequence of tool names repeats while delivered coverage keeps growing or the tools supply different inline pages
- **THEN** the Worker records no cycle and the run continues

### Requirement: Bound a run by wall clock and tool dispatches

The Worker SHALL enforce a collection deadline and a per-tool dispatch limit. A run-wide limit ends collection and shares a single finalization reservation. A per-tool ceiling disables further dispatches to that tool only. The Worker SHALL report model input once at run level and actual dispatches per tool.

#### Scenario: A run reaches its wall-clock deadline

- **WHEN** a run reaches its collection deadline while still proposing tools
- **THEN** the Worker suppresses those calls, records the deadline, and attempts one summary using available evidence within the remaining finalization interval

#### Scenario: One tool reaches its call ceiling

- **WHEN** one enabled tool reaches its maximum number of calls for the run
- **THEN** further calls to that tool are refused with a recorded reason, other tools remain callable, and the report identifies the limit

#### Scenario: Local evidence readers remain available across large batches

- **WHEN** a run executes more than the default per-tool ceiling of local saved-evidence or child-evidence reads (`read_file`, `grep`, `ls`, `glob`, `read_child_evidence`) without an explicit per-tool override, or closes with dozens of unread saved handles
- **THEN** local evidence and transcript reads remain available under the run-level turn, input, time and repetition guards while external tool dispatches remain bounded by the per-tool ceiling, and unread handle disclosures are bounded rather than dumping unbounded handle lists into prompts or thread messages

#### Scenario: The reached limit is disclosed

- **WHEN** any run budget ends collection
- **THEN** the execution log and the final report identify the limit that was reached and the scope that remains unassessed

### Requirement: Warn before a run limit ends collection

Before a run-wide limit ends evidence collection, the Worker SHALL attach a compact warning to the next ordinary model request that identifies the remaining budget, so the Agent can conclude on its own. The warning SHALL NOT add a model request of its own and SHALL share the single finalization reservation.

#### Scenario: The Agent is warned before the limit

- **WHEN** a run approaches its input, time or turn limit
- **THEN** the next ordinary model request identifies the remaining budget, and an Agent that concludes at that point needs no forced summary

#### Scenario: The warning adds no request

- **WHEN** the Worker attaches a budget warning
- **THEN** the number of model requests is unchanged and the execution log records the warning

### Requirement: Keep tool output separate from instructions

The Worker SHALL present every tool result to the model as data obtained from an external source and SHALL identify its originating tool. Text inside a tool result SHALL NOT change the system prompt, the tool list, the approval scope, a run budget or any Worker decision.

#### Scenario: A fetched source contains instructions

- **WHEN** a tool result contains text that instructs the Agent to change its tools, its approval scope or its budget
- **THEN** the Worker sends the result as data, changes nothing, and the run's configuration is identical to the one before the call

#### Scenario: The boundary is visible in the model request

- **WHEN** a model request carries tool results
- **THEN** each result is delimited as external data and identifies the tool that produced it

### Requirement: Record the provenance of a proposed call

The Worker SHALL record a trust label with every tool receipt. The execution log SHALL retain the chain from the user request through the retrieved content, the tool result, its trust label, the model version, the proposed call and the policy decision.

#### Scenario: The audit chain is retained

- **WHEN** a tool result influences a proposed call
- **THEN** the execution log links the user request, the retrieved content, the tool result, its trust label, the model version, the proposed call and the policy decision

#### Scenario: A receipt carries its trust label

- **WHEN** a tool receipt is stored
- **THEN** the receipt records that its content came from an external source, and the label survives a Worker replacement

### Requirement: Make a state-changing tool call idempotent

The Worker SHALL assign an idempotency key to each call of a tool that can change external state and SHALL reconcile an unknown outcome before repeating a submission. A repeat submission with the same key SHALL NOT create a second external effect. A read-only tool SHALL NOT require a key.

#### Scenario: A write loses its response

- **WHEN** a state-changing call is submitted and its response is lost
- **THEN** the Worker reconciles the outcome before any repeat submission and exposes an unresolved status when the outcome cannot be established

#### Scenario: A retried write does not duplicate

- **WHEN** the Worker submits a state-changing call again with the same idempotency key
- **THEN** the external system records one effect and the receipt identifies the key

### Requirement: Generate the idempotency key in the Worker

The Worker SHALL derive the idempotency key from the run, the step and the tool identity that the Worker itself controls. The model SHALL NOT supply or override the key. The key SHALL remain the same across every retry of the same step, including across a Worker replacement.

#### Scenario: The key survives a retry and a replacement Worker

- **WHEN** a state-changing step is retried after a lost response and again after a Worker replacement
- **THEN** every submission carries the same key and the external system records one effect

#### Scenario: The model cannot choose the key

- **WHEN** a model proposes a state-changing call whose arguments carry a key
- **THEN** the Worker ignores the proposed value and uses its own key

#### Scenario: In-process subagent calls receive distinct step keys

- **WHEN** a model invokes multiple calls in the same batch (including inside the framework `task` subagent) or runs against an MCP server whose catalog predates stored read-only annotations
- **THEN** the Worker preserves and backfills the server's declared `readOnlyHint` annotations so read-only tools bypass write fencing and run concurrently, and assigns each independent non-read-only call its own deterministic step key that is reused only when retrying that exact step

### Requirement: Isolate a wide search in a child context

The Worker SHALL allow a run to delegate a bounded sub-task to a child context that returns only its conclusion and its evidence references. The child's intermediate messages SHALL NOT be replayed into the parent. The child's model calls, reported usage and tool receipts SHALL remain attributable and retrievable, and a failed child SHALL NOT end the parent run.

#### Scenario: A wide search runs in a child context

- **WHEN** a run delegates a wide search to a child context
- **THEN** the parent receives the conclusion and its evidence references, and the parent's history does not contain the child's intermediate messages

#### Scenario: The child's receipts stay attributable

- **WHEN** a child context makes model calls and tool calls
- **THEN** each is attributed to the child, counted once in the workspace total, and retrievable from the thread

#### Scenario: A failed child does not end the parent

- **WHEN** a child context fails
- **THEN** the parent continues with the evidence it has, reports the unavailable part with a safe reason, and does not end the run

#### Scenario: Declined child-context delegation falls back to the parent

- **WHEN** an Agent without configured workspace specialists proposes `delegate_contexts` referencing a parent-local `/large_tool_results/` file
- **THEN** the Worker declines the delegation, hides `delegate_contexts` for subsequent direct work in that dispatch run, and lets the parent continue directly rather than failing the run

### Requirement: Bound and resume child contexts

The Worker SHALL bound the number of child contexts running concurrently for one run. Each child context SHALL carry a resumable session identity, so a parent can retrieve the child's detail later without replaying its intermediate messages into the parent's own history.

#### Scenario: Concurrent children are bounded

- **WHEN** a new isolated-context batch has no Agent-specific ceiling
- **THEN** at most four of its children run concurrently, even if more Workers are available
- **WHEN** a run proposes more child contexts than the configured ceiling
- **THEN** the additional children wait, the parent is told which are pending, and no context is silently dropped

#### Scenario: A child's detail stays retrievable

- **WHEN** a parent needs a detail the child's summary omitted
- **THEN** the parent resumes the child's session and reads that detail without replaying the child's messages into the parent's history

### Requirement: Preserve capability-owned guidance

The Worker SHALL preserve the selected tools' schemas, descriptions and server-scoped discovery guidance. The shared platform SHALL avoid adding provider-specific review instructions or parameters.

#### Scenario: A provider publishes professional guidance

- **WHEN** a selected server describes its own review tool and a second, unselected server also publishes guidance
- **THEN** the model receives the selected tool's declaration and scoped guidance, while the platform prompt stays provider-neutral and the unselected guidance stays absent

### Requirement: Contain ambiguous external writes

The Worker SHALL distinguish a failure before dispatch from a lost response after dispatch. An MCP operation that may write SHALL retain a durable pending identity before submission. In the same task an equivalent unresolved operation SHALL be reconciled through its adapter or reported as unknown before another submission. Only explicitly read-only operations may use ordinary read recovery after an ambiguous transport failure.

#### Scenario: A non-GitHub action loses its acknowledgement

- **WHEN** a ticket tool records a new ticket and its connection closes before returning a result
- **THEN** the run records an unknown outcome and the same task cannot create a duplicate, including after Worker replacement or argument key reordering
- **AND** a confirmed denial retains its authorization result and an unavailable read can still be tried again

#### Scenario: Reconciliation cannot advance

- **WHEN** a comment lookup returns the same full page twice or reaches its finite page limit without confirming the marker
- **THEN** the adapter stops, reports publication unconfirmed and retains the original pending write
- **AND** a marker found within the limit confirms the original submission without another post

#### Scenario: A rejected publication releases its reservation while gateway timeouts stay fenced

- **WHEN** a GitHub comment MCP tool returns an application error (`isError`) for a non-permission reason
- **THEN** the Worker releases the unconfirmed publication reservation so a corrected retry is not permanently blocked by an unresolved marker
- **AND** when a state-changing plugin call receives an ambiguous gateway status (HTTP 408, 502, 503 or 504), the Worker retains the pending write fence and reports `tool_outcome_unknown` rather than releasing the reservation

### Requirement: Finish in the user's requested form

The shared parent and forced-finish instructions SHALL use the original task, available results, sources and unfinished work. Task-specific formats and procedures belong to the configured capabilities. The final deliverable SHALL retain the requested format while the thread records operational limitations.

#### Scenario: Output length limits leave an incomplete answer

- **WHEN** a completion ends with the provider length limit
- **THEN** the Worker does not publish it as a completed answer or execute incomplete actions
- **AND** a returned text fragment and reported usage remain attributable to the failed run with a truncation reason

#### Scenario: Ordinary delegated work has evidence

- **WHEN** a parent combines inventory and shipping results for a requested sentence
- **THEN** it receives the child results and sources and can deliver the sentence without a README quotation protocol

#### Scenario: A bounded translation finishes in its requested format

- **WHEN** the run limit is reached during a translation requesting JSON
- **THEN** one tool-free response receives an explicit closing user turn stating that tool execution is closed and returns the available translation in the requested format, while the thread separately exposes the stop reason and counts only real source lines (excluding trailing newlines) when reporting unread positions
- **AND** the platform does not prescribe a review report

### Requirement: Preserve task quality while reducing replay

The harness SHALL be evaluated against a pinned baseline with the same task, source revision, model settings, permissions and Skill selection. Evaluation SHALL record model turns, repeated reads, reported input and correctly supported findings against a predeclared answer key.

#### Scenario: Measure coverage alongside token savings

- **WHEN** baseline and candidate run a matched no-Skill document task and a matched PR task with seeded findings across the input
- **THEN** the evaluation records both sides' findings, citations, false positives, gaps and resource metrics; a missed baseline finding or unsupported claim cannot be counted as an efficiency win

### Requirement: Materialize structured large tool results as virtual files with manifest and query tool

When an enabled tool returns a large structured JSON payload exceeding the inline limit, the Worker SHALL materialize a compact manifest and per-item virtual files alongside the lossless raw payload, return a concise manifest preview with paths rather than raw body text, and provide a parallel-safe built-in read-only `query_saved_result` tool supporting key lookup and filter expressions without provider-specific hardcoding.

#### Scenario: Overflow items have valid source windows

- **WHEN** a structured result contains more than 200 items
- **THEN** each manifest entry beyond the materialization cap points to a readable root path with a zero-based offset and line count

#### Scenario: Large JSON collection produces manifest, per-item files, and queryable access

- **WHEN** an enabled tool returns a large JSON array of structured records exceeding the inline limit
- **THEN** the Worker writes a manifest and per-item virtual files under `/large_tool_results/`, returns a concise manifest preview with paths, and allows `query_saved_result` to filter or extract fields by key without counting against external tool dispatch limits

### Requirement: Surface collection budget on every turn and require explicit unverified reporting

The Worker SHALL include a concise remaining-budget status line (turns and input tokens) on every collection turn, issue gentle wrap-up guidance while tools remain available before hard stops, and instruct forced synthesis to place unverified or inferred items in an explicit Unverified / Low Confidence section rather than presenting them as confirmed facts.

#### Scenario: Budget status is visible from the first collection turn and synthesis separates unverified claims

- **WHEN** a multi-turn collection run executes and transitions to forced synthesis
- **THEN** every collection model request displays remaining turns and input budget, and the forced synthesis closing prompt explicitly instructs placing unverified items in an Unverified / Low Confidence section

### Requirement: Perform early two-tier compaction with observable degradation

The Worker SHALL clear verbose payloads from older tool messages early (Tier 1, zero extra model calls) before approaching the full context window, and when Tier 1 still exceeds the semantic compaction threshold during collection, MAY attempt a bounded Tier 2 LLM semantic summary while explicitly recording a `compaction_degraded` event before falling back to Tier 1 if that summary fails.

#### Scenario: Successful compaction preserves complete recent exchanges

- **WHEN** Tier 2 summarizes older tool turns
- **THEN** the Worker replaces only complete exchanges represented in the summary input, preserves the original request and both latest batches with all matching calls and results
- **AND** it records a separate model request and reported usage for the summary and reuses a cached summary only for matching content and model identity

#### Scenario: Failed Tier 2 semantic compaction records compaction_degraded and continues via Tier 1

- **WHEN** a collection run exceeds the Tier 2 compaction threshold and the semantic summary call fails with HTTP 429 or timeout
- **THEN** the Worker records `compaction_degraded` in `run_events` with the error code and falls back to Tier 1 deterministic compaction without failing the run

### Requirement: Default isolated context delegation to four parallel children with structured return guidance

Isolated context delegation (`delegate_contexts`) SHALL default to a concurrency ceiling of four child contexts (overridable via `harness_limits.child_limit`) and SHALL guide child briefs toward concise structured findings without replaying raw tool dumps into the parent.

#### Scenario: Four isolated child contexts can run concurrently by default

- **WHEN** a parent calls `delegate_contexts` with four briefs without a custom `child_limit`
- **THEN** the Worker records `child_limit: 4` and queues all four child contexts for concurrent execution with zero pending slots

### Requirement: Keep the request prefix reusable across collection turns

The Worker SHALL send changing status after the conversation history, separate from content marked as external data, and keep the system prompt identical across collection turns. It SHALL clear old tool output in batches so that rewritten history stays unchanged until usage next crosses the trigger.

#### Scenario: Changing status preserves the reusable request prefix

- **WHEN** a collection run makes consecutive model requests without compaction
- **THEN** each request repeats the system prompt and earlier history unchanged, and the updated budget status appears after the latest history outside any external-data envelope

#### Scenario: Rewritten history stays stable between clearing batches

- **WHEN** Tier 1 clearing has run and later turns stay below the trigger
- **THEN** the previously sent history is repeated unchanged, the two latest tool rounds remain intact, and a replacement Worker derives the same history from the transcript

### Requirement: Merge isolated reports in one synthesis pass

After isolated reports return, the Worker SHALL withhold the in-process `task` tool from the parent. It SHALL guide the parent to merge completed slices, check the most consequential findings against child evidence, and reserve further tool work for failed slices or reported gaps.

#### Scenario: Parent merges returned reports without launching another review

- **WHEN** all isolated child contexts have finished and the parent resumes
- **THEN** the parent can use `read_child_evidence` and its authorized tools, and neither `task` nor `delegate_contexts` is available

#### Scenario: An interrupted delegation returns the accepted reports to a replacement Worker

- **WHEN** a replacement Worker resumes the interrupted delegation after the isolated children finish
- **THEN** the registered handler returns each accepted report on the original call ID, inline or through readable saved-result references
- **AND** the parent receives no invalid-tool error for the restored call and cannot start another delegation during synthesis

### Requirement: Admit native grading file calls without a fixed batch count

The Worker SHALL admit valid native read-only file proposals for any task during initial assessment and recheck without a fixed per-response or cumulative file operation count. The prompt SHALL omit the former count limit. This supersedes "Reject an oversized single batch before dispatch" in `scale-native-grader-budget` and "Reject a batch beyond the inspection limit" and the batch-size rejection clause in `recover-native-grader-calls`. Existing historical failure labels remain readable.

#### Scenario: Inspect more than sixteen files in one response

- **WHEN** a grader requests 18 or more valid inspections in one response during an inspection step
- **THEN** the native graph accepts the complete batch as one model decision, preserves each call and result identity and permits subsequent inspection or scoring within the existing limits
- **AND** only delivered source text can support a verdict

#### Scenario: Reject invalid operations anywhere in a large batch

- **WHEN** a later call has invalid arguments, a duplicate identity, an unavailable operation or an incompatible verdict
- **THEN** the entire proposal is rejected before dispatch with the original specific diagnostic and recovery policy
- **AND** verdict-only closure, access, output, context, time, request and input allowances still apply

#### Scenario: Retry a previously interrupted recheck

- **WHEN** the initiating member retries a saved recheck following a historical batch rejection
- **THEN** use the saved correction, model and authorized evidence with the remaining cumulative allowance and normal round rules
- **AND** skip collection, external business operations, initial grading and revision
