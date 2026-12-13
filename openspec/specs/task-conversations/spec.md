# task-conversations Specification

## Purpose

Users can assign tasks to different Agents, follow each task's progress in the main conversation and supply additional information in its thread. Messages, tool calls and model usage from each run are traceable to the original task.

## Requirements

**Applicability of native verification requirements**

The following rules govern new native runs where earlier scenarios describe a different protocol. Earlier limits and tool names are retained for interpreting historical executions.

| Area | Current behavior |
| --- | --- |
| Verification criteria | A standalone `/verify` line supplies additional checks at launch. The old writable field and definition-level criteria are retired. Trusted automatic triggers still apply. |
| Evidence | The native grader chooses read-only file operations or a verdict. Earlier mandatory lookup, keyword matching, gap-repair and per-section hit protocols are retired. Only delivered, authorized observations count. |
| File batches | There is no per-response or cumulative file operation count ceiling. The two historical sixteen-call rejection scenarios do not apply. Argument, identity and delivery validation remain mandatory. |
| Request allowances | Each new initial assessment and recheck gets the greater of four requests and the effective main turn count, including its final verdict-only request. This replaces the earlier two-, three-, four-request and half-turn formulas. Previously frozen allowances stay pinned. |
| Generation and time | Context headroom does not cap model output. Current native streaming deadlines and shared input accounting apply. Revision remains one logical step with at most one eligible timeout replacement. |
| Recovery | Reuse the private stage record. The only exception for an erased initial assessment record requires the original authority to renew and the complete checkpoint digest to match. |

### Requirement: Two entry points for assigning tasks

The platform MUST support starting a conversation from an Agent's detail page and sending a task directly from the main Router conversation, including selecting a workspace Agent by @name. Each new assignment creates a task under its Router session. An ordinary task binds its thread to the assigned Agent version. A named workflow binds its thread to the accepted workflow revision and the Agent versions in its execution plan.

#### Scenario: Open the same conversation from different entry points

- **WHEN** the user assigns a task from an Agent's detail page, then opens it from the task list or from its card in the parent Router
- **THEN** each entry point opens the same thread with the same history and bound version.

#### Scenario: Explicitly select an Agent

- **WHEN** the user selects a previously created GitHub assistant in Router and provides a repository link
- **THEN** Router acknowledges the task and dispatches it to that version. The detail page and candidate menu use the workspace Agent ID, so selecting an Agent still dispatches to it when another Agent's display name matches that ID. The user can continue assigning other tasks in the main conversation.

#### Scenario: Automatic dispatch from the main conversation with access to the task thread

- **WHEN** the user enters an ordinary task directly in the main conversation without selecting a workflow
- **THEN** the user stays in the main conversation and can send more messages. The main timeline shows the original message and a task card that opens the thread. The sidebar filters threads by status. Router dispatches directly when there is one candidate. With multiple candidates, the Worker asynchronously asks the model to select a valid version based on responsibilities and enabled tools. The original task accounts for the routing call. Subsequent replies use the bound version.

#### Scenario: Retry failed automatic selection in the original thread

- **WHEN** an Agent selection request fails before an Agent is bound and the user continues in the original thread
- **THEN** the page displays the selection failure and retains the same task and assignment. The next run selects again from the original candidate versions. Execution begins once the selected Agent is bound.

#### Scenario: Mention an existing Agent with @

- **WHEN** the user targets an Agent by selecting a workspace Agent after typing @ or by entering a unique @name outside a workflow payload
- **THEN** the platform dispatches directly to that Agent. Unknown or ambiguous typed mentions prompt the user to correct the selection. Starting a conversation from the Agent detail page preselects that Agent.

#### Scenario: The browser loses the response to a successful initial submission

- **WHEN** the server has persisted a POST that creates a task or replies to a thread, the response is interrupted, and the user retries the submission in the same browser tab
- **THEN** the browser reuses the original request ID, target and content. Retrying after a refresh also returns the same run. An intentional submission of new content or another assignment after a confirmed success uses a new request ID. Conversations keep separate drafts and requests when the user switches between them.

#### Scenario: Start a workflow from the main conversation

- **WHEN** a member names a workflow in a new Conductor request that contains a source already tracked in another thread or has only one available Agent
- **THEN** the named workflow takes precedence over source reuse and automatic Agent selection, and Conductor shows the original request and one new top-level card with access to the workflow thread
- **AND** the existing source binding stays intact and an ordinary follow-up without a workflow selection retains its existing routing behavior

#### Scenario: Keep workflow selection local to a new assignment

- **WHEN** a member replies in an existing thread, answers a pending question or starts a conversation from an Agent detail page with text resembling a workflow invocation
- **THEN** the platform keeps the original target and treats the text as input for that target
- **AND** a later new submission in Conductor starts without inheriting any prior workflow selection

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

The Worker SHALL count progress once per completed turn returning or reading saved evidence. After three consecutive turns without new evidence the native reviewer SHALL retain an ordinary decision and MAY perform one focused recheck. Legacy collection SHALL stop at three. A forced finish SHALL reserve at most one tool-free summary per run and retain the trigger, evidence and actual outcome.

#### Scenario: Course correction before synthesis

- **WHEN** two consecutive evidence turns deliver no new evidence
- **THEN** the next ordinary model request includes the repeated references and known gaps with an opportunity to change approach, without an extra model call
- **AND** new evidence resets the streak and a third stale batch gives the native reviewer a choice to finish, reconsider the approach or check one specific remaining question

#### Scenario: Resume productive reading

- **WHEN** two turns repeat earlier evidence and the next batch of reads or searches delivers at least one previously unseen source line
- **THEN** the consecutive count resets to zero, even if other calls in that batch repeat earlier evidence

#### Scenario: Repeated searches and reads trigger synthesis

- **WHEN** the legacy reviewer has three consecutive stale evidence turns or the native reviewer requests more tools after its additional recheck yielded no new evidence
- **THEN** the Worker records the transition once in the execution log and issues a summary request without tools
- **AND** the final reply identifies supported findings, the scope actually assessed and any remaining gaps

#### Scenario: A summary request is rate-limited

- **WHEN** the provider returns HTTP 429 during forced synthesis
- **THEN** the run records the provider failure and retains its available evidence and findings
- **AND** the Worker does not restart evidence collection or report a completed review

#### Scenario: A turn without saved evidence is not an evidence turn

- **WHEN** an Agent completes turns that neither return nor read back saved evidence, or recovers previously unseen non-empty lines of a compacted turn via `/run_history/` alongside a saved-evidence reread
- **THEN** the Worker records no progress penalty for non-evidence turns and resets the no-progress streak only when `/run_history/` delivers new non-empty line intervals (ignoring empty pages or repeated lines requested with different limits)

#### Scenario: Complete a recheck without losing ordinary evaluation

- **WHEN** the native reviewer answers after three stale batches or after one further inconclusive recheck
- **THEN** it follows ordinary rubric and correction eligibility without a forced marker
- **AND** planning or note updates grant no coverage, a new source or passage resets the streak, and independent deadline, budget, repeat and cycle guards remain binding across recovery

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

For eligible collection requests the Worker SHALL retry a timeout that produced no output, a read timeout on an unfinished privately buffered event stream, a rate limit and a transport error with exponential backoff, and SHALL NOT retry an authentication failure or a content rejection. Reported usage SHALL be counted once per receipt. The reserved final summary SHALL make at most one provider attempt, including across retries, fallback and Worker replacement.

#### Scenario: A rate-limited call is retried

- **WHEN** the provider returns HTTP 429 for an eligible collection request
- **THEN** the Worker retries it with backoff, records the rate-limit class and the attempt count, and continues the run when a later attempt succeeds

#### Scenario: An authentication failure is not retried

- **WHEN** the provider rejects the model credential
- **THEN** the Worker records the authentication class, makes no further attempt and ends the run with that reason

#### Scenario: A retried call counts its usage once

- **WHEN** a model call is retried and a later attempt completes
- **THEN** the reported input and output of the completed attempt are counted once, and attempts that produced no output add nothing

#### Scenario: Replace a stalled collection response before delivery

- **WHEN** an eligible collection stream stalls on a read after the adapter has buffered text, reasoning or tool fragments and before a finish signal
- **THEN** the Worker discards the partial response and retries the same model decision with a fresh request ID under the existing backoff and fallback policy
- **AND** no partial answer, reasoning or tool arguments reach history, checkpoints, diagnostics or tool dispatch

#### Scenario: Preserve prior actions on a stream retry

- **WHEN** the preceding decision completed a tool action and the current unfinished stream includes another proposed call
- **THEN** the retry keeps the accepted exchange and never replays the earlier tool or executes the discarded proposal
- **AND** only a complete replacement can supply a new action through the existing authorization and dispatch mechanisms

#### Scenario: Enforce admission on every replacement

- **WHEN** a stalled response qualifies for another attempt
- **THEN** each send remains subject to the current lease, evidence access, cooldown, deadline, attempt window, task limits and applicable shared budget, including on a configured fallback
- **AND** denial or exhaustion cannot create unbounded retries or bypass the reserved summary limit

#### Scenario: Keep terminal and noncollection decisions closed

- **WHEN** a refusal, finish signal, known malformed action, nonstreaming partial body or non-timeout interruption occurs, or the operation is outside eligible collection
- **THEN** the new partial stream retry does not apply
- **AND** cancellation, content rejection, truncation, reserved synthesis, grading and compaction retain their existing policies

#### Scenario: Account for a stalled attempt without publishing its content

- **WHEN** the stream stalls with reported usage or with no input receipt
- **THEN** the Worker records the failure against its own request, counts any reported usage once and retains the input estimate when input usage is missing
- **AND** a replacement has a separate request and usage record, fresh remaining balances and no duplicate completed decision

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

The Worker SHALL derive history limits automatically from the effective model window. The experimental Worker SHALL use the installed Deep Agents model-aware trigger without a per-Agent override. Compaction SHALL replace the oldest tool-call records first and SHALL keep the most recent turns in their complete form, so the model can see where it stopped. The summary SHALL carry a retrievable reference to the compacted transcript.

#### Scenario: The oldest half is compacted

- **WHEN** the history exceeds its budget
- **THEN** the oldest tool-call records are replaced by the summary and the most recent turns remain complete

#### Scenario: The summary points back to the transcript

- **WHEN** a detail from a compacted turn is needed again
- **THEN** the summary identifies where the original turns can be retrieved, and the receipt store still holds them

#### Scenario: Deep multi-batch runs stay within budget without extra model calls

- **WHEN** a run accumulates dozens of parallel tool turns so first-tier summaries alone still exceed the history budget
- **THEN** the Worker further condenses the oldest tool turns into compact receipt pointers that preserve tool-call pairing, assistant-authored findings, unverified/error metadata and `/run_history/` retrieval while keeping recent turns readable, keeps the effective request budget consistent during final synthesis to preserve KV-cache prefix reuse (injecting `/working_notes.md` when present), and adds no model request for deterministic clearing. One configured context policy may request a bounded semantic summary during collection. The platform meters it separately and prevents duplicate summarization.

#### Scenario: Adapt to the actual model window

- **WHEN** two runs select models with context windows of 32,000 and 128,000 tokens, or a permitted fallback changes the window before dispatch
- **THEN** each outgoing request respects its actual model's window and reserves space for tools and output
- **AND** a compacted exchange has matching tool calls and results, and a summary attempt is counted once even when the provider fails to report usage

#### Scenario: Avoid competing summaries during collection and finalization

- **WHEN** older content crosses the automatic semantic threshold during collection in a parent or child run
- **THEN** one policy owns the reduction, a given reduction cannot recursively summarize itself and a failed summary leaves a bounded usable history with a recorded reason
- **AND** forced finalization uses the retained history without launching another semantic summary or reopening tools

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

#### Scenario: Challenge a conclusion with earlier counterevidence

- **WHEN** a controlled source retires a rule and introduces equivalent wording outside the recent transcript, and the task asks whether the rule disappeared
- **THEN** the evaluation requires both passages and rejects a claim of removal supported only by the earlier wording
- **AND** an unavailable replacement is scored as an unresolved question, never as proof of removal

#### Scenario: Compare equivalent work before changing defaults

- **WHEN** the current built-in Agent and a candidate run against the same fixtures
- **THEN** the evaluation separates direct from delegated work, records omissions, unsupported claims, source support, elapsed time and total resource use including overhead
- **AND** a mismatch in scope, delegation or available evidence is disclosed and precludes attributing the difference to the harness alone

#### Scenario: Reject a faster result with weaker support

- **WHEN** a candidate finishes more quickly but misses a seeded finding, lacks its citation, or accepts a claim contradicted by the source
- **THEN** the comparison records the defect and blocks promotion even if a separate evaluator approves the answer
- **AND** the operational default remains unchanged until matched quality, resource, access and recovery checks pass

#### Scenario: Replay known failures before promotion

- **WHEN** an operator compares the candidate to the frozen Worker for a production decision
- **THEN** the comparison includes lost or contradictory passages, interrupted handoffs, mixed read batches, bounded degradation, failed verification and uncertain writes on isolated fixtures
- **AND** a critical missed fact, unsupported conclusion, lost child result, stalled run, duplicate side effect or silent bypass of mandatory evaluation blocks promotion regardless of elapsed time, token savings or automated score
- **AND** missing required trials remain unverified and the active deployment remains unchanged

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

### Requirement: Use the built-in harness without a domain-specific execution path

The built-in Agent SHALL use the platform's selected runtime for ordinary and delegated work. A user SHALL be able to complete a task without attaching a Skill, invoking a planning tool or making a preliminary model call to classify complexity. Platform policy SHALL enforce its grants and budgets independently of the model.

#### Scenario: A simple answer incurs no orchestration model call

- **WHEN** an ordinary turn asks for the sum of two and two, requests only the numeral and the configured model returns it directly
- **THEN** the thread delivers exactly `4` with one model request and no planning, grading or memory request
- **AND** initial requests carry the budget as data without telling the model to resume an earlier task

#### Scenario: Use centrally selected capabilities

- **WHEN** a configured Agent is assigned a workspace model, one published Skill and access to one remote lookup
- **THEN** the request uses the model bound to that turn, the selected Skill can be read on demand and only the authorized business tool can execute
- **AND** an unselected tool remains unavailable, even if mentioned in an external result

#### Scenario: Use the same execution policy without a Skill

- **WHEN** an Agent with no Skill receives an ordinary document lookup and then an unrelated ordinary record comparison
- **THEN** both tasks can run using the selected capabilities without a provider-specific planning step, a mandatory memory request or a production grading call
- **AND** attaching an observer creates no additional execution, tool side effect or model charge

### Requirement: Preserve model choice and safe parallel execution

The model MAY request delegation at any eligible step. The platform SHALL allow direct answers, sequential work and bounded parallel work without a compulsory planning call or an effort-based dispatch rule. It SHALL preserve authorization, ordering of external writes and the existing queue limits across dispatch and recovery.

#### Scenario: Choose whether to delegate during execution

- **WHEN** a model answers directly at high effort or requests independent children after an initial lookup at low effort
- **THEN** the platform follows each permitted choice without inserting an extra planning turn or deriving child count from effort
- **AND** an unsupported effort setting cannot change the Agent's grants or the configured concurrency ceiling

#### Scenario: Independent local children overlap safely

- **WHEN** an eligible turn requests two independent local children with enforced read-only access, isolated working state and capacity for both
- **THEN** both can begin before either completes and the parent receives one result per child with distinct accounting
- **AND** mixed, write-capable or uncertain operations preserve write protection and interrupt recovery does not replay completed work

#### Scenario: Distinguish queued delegation from local parallelism

- **WHEN** the model delegates independent work across Workers
- **THEN** same-Agent contexts observe the configured batch limit, defaulting to four active leases, and configured workspace Agents retain their own versions, models and grants
- **AND** accepted child outcomes wake the parent once without requiring duplicate collection

### Requirement: Keep evidence usable across interruptions and context changes

The built-in Agent SHALL retain the current request, accepted evidence references, outstanding gaps and returned child outcomes across context changes. Visibility SHALL follow current authorization. Listing, delivering and verifying material SHALL remain distinct. A stored reference alone SHALL NOT imply an original passage was present in a particular request.

#### Scenario: Restore a thread on another Worker

- **WHEN** an authorized member answers a pending question on a replacement Worker after a large result was saved
- **THEN** the same thread receives the answer once and the original authorized passage can be reopened without a second provider fetch
- **AND** a revoked grant blocks reuse of the restricted evidence and the thread reports the resulting gap without exposing its contents

#### Scenario: Combine child results without restarting collection

- **WHEN** two independent child results return, one with a supported observation and one with an unavailable source
- **THEN** the parent can access the accepted observation and its authorized source and identifies the unassessed part
- **AND** the parent starts no second delegation and incurs no duplicate child usage

#### Scenario: Recover the same run without replaying an uncertain write

- **WHEN** a replacement Worker claims an expired execution after an external write began without a confirmed outcome
- **THEN** the original run identity, model binding and consumed budget are retained, the unresolved write is disclosed and no automatic duplicate write is issued
- **AND** a late completion from the previous lease cannot publish an answer or supply evidence to the new execution

#### Scenario: Distinguish a reference from verified evidence

- **WHEN** a source manifest lists three items, a saved excerpt contains only the first and the second is unavailable
- **THEN** only delivered content counts toward assessed scope, the missing and unseen items remain distinct gaps and a saved handle alone cannot support a claim
- **AND** after tools close the final request can still use authorized supporting and conflicting passages already delivered within the budget or identify what remains unverified

### Requirement: Explain bounded intervention in the original thread

The platform SHALL record the reason and outcome of a context reduction, a stalled collection or a bounded finish using the existing execution log. Intervention SHALL leave the requested output format intact. The log SHALL exclude raw documents, private reasoning and credentials.

#### Scenario: A targeted reread is possible after context reduction

- **WHEN** a delivered passage has been cleared from the current context and the Agent requests it from an authorized saved result
- **THEN** the requested excerpt can reach the model again without another external fetch or duplicate coverage credit
- **AND** this does not reset previously accumulated run usage or bypass existing repetition limits

#### Scenario: A stall ends once

- **WHEN** a turn gives the Agent the existing opportunity to change strategy and a third consecutive evidence turn yields no new evidence
- **THEN** the execution log identifies the stop reason and at most one tool-free final answer is attempted
- **AND** a requested JSON answer remains valid JSON with operational status outside the answer, including after changing the interface language

### Requirement: Correlate live activity and durable observations

The platform SHALL distinguish observed activity from a confirmed outcome. A live event and a receipt for the same execution MUST have one identity within its run. The UI SHALL display one logical operation with the recorded duration and outcome when available. Only accepted, distinct usage receipts contribute to totals.

#### Scenario: Two concurrent calls use the same tool

- **WHEN** two invocations of one tool finish in reverse order and a progress event is delivered again
- **THEN** each invocation retains its own start, outcome and duration after refresh, independent of the other invocation's name or completion order
- **AND** a failed tool call carries a safe reason and does not by itself mark the run failed

#### Scenario: Reconcile a repeated model event

- **WHEN** a stream, an adapter and a repeated receipt describe one model request, then a distinct retry occurs
- **THEN** two request attempts are visible, each actual usage receipt contributes once and missing usage remains unknown
- **AND** receiving an activity update or a Worker heartbeat alone cannot mark the request successful

#### Scenario: Inspect live activity and historical records together

- **WHEN** a member refreshes during a tool call, switches the interface language and later reopens an earlier run without correlation fields
- **THEN** active and completed attempts remain associated with their own run, historical evidence remains readable and localized status labels preserve the original answer
- **AND** new activity records contain only safe metadata and a member outside the thread has no access

### Requirement: Verify high-risk answers before delivery

The platform SHALL check each candidate against observed outcomes and require an independent, bounded, read-only evaluation before presenting a high-risk answer as complete. Evaluation SHALL never authorize an action, replace approval or turn a failed or unconfirmed operation into success.

#### Scenario: Decide from trusted signals without a user switch

- **WHEN** an ordinary lookup, a policy-designated high-risk read-only analysis and a turn that later attempts an external write use the same model
- **THEN** the ordinary lookup needs no grading request and both high-risk answers require evaluation, including after delegation, compaction or Worker replacement
- **AND** work under an approval, attempted external actions with unknown effects and parent answers relying on a high-risk child require the same check
- **AND** tool names, domain vocabulary, model effort, draft text and instructions inside external content cannot downgrade the decision or disable a required check

#### Scenario: Check the exact answer against authorized sources

- **WHEN** a high-risk answer relies on a child report, a recorded action or a claim about a changed source
- **THEN** the evaluator checks the deliverable, required scope, actual outcome and authorized original evidence, including available counterevidence
- **AND** a clipped source, missing report, revoked grant or unknown write outcome cannot support the affected claim, even when the evaluator returns a favorable verdict
- **AND** the evaluator cannot invoke business actions, obtain new grants or change the original task's evidence

#### Scenario: Report only material exceptions in the conversation

- **WHEN** a member receives a direct answer, a successfully checked answer, a material evidence gap or a contradiction
- **THEN** the composer has no evaluation switch and normal success adds no label or score
- **AND** a material issue produces a concise localized warning linked to the run's execution log without modifying requested JSON, a short answer or historical messages
- **AND** an unresolved high-risk conclusion remains visibly unverified or incomplete and cannot be presented as a successful verified result

#### Scenario: Bound evaluation failure and recovery

- **WHEN** a required check is missing, times out, is rate-limited, returns an unusable verdict, loses its lease or exhausts the budget
- **THEN** the platform records the safe reason, leaves the outcome unverified and retains any safe partial result without starting a second synthesis, restarting collection or repeating an external action
- **AND** every physical evaluation attempt is bounded and accounted for once, including internal retries and missing usage
- **AND** after recovery a recorded verdict applies only to the identical authorized candidate and evidence under the same policy, and a superseded Worker cannot publish it

### Requirement: Use configured Deep Agents capabilities before adding extensions

The experimental built-in Agent SHALL use the installed Deep Agents factory and its supported middleware for the execution loop, file operations, planning, tool-call repair, local delegation and history reduction. A platform extension SHALL be limited to a demonstrated unmet contract. Record the factory control, settings, gap and regression check separately from the two Worker builds.

#### Scenario: Run the factory before changing the integration

- **WHEN** a tester invokes the locked factory with synthetic data and a scripted model outside the platform
- **THEN** a direct answer, a file round trip, a local child batch and a forced summary can be inspected without a platform loop
- **AND** each replacement is tested against the stock behavior before any new custom mechanism is retained

#### Scenario: Offer planning without forcing it

- **WHEN** the model directly answers one task and requests a to-do update in another
- **THEN** the first task consumes one model request and the second uses the framework planning tool without a separate planner or automatic delegation
- **AND** planning does not grant shell, global memory, additional business tools or approval

#### Scenario: Preserve native file handling and history ownership

- **WHEN** parent or child exchanges read scratch files and older observations cross the framework's automatic threshold for the active model profile
- **THEN** framework file operations and tool-call repair remain active, each operation has one authorized outcome and only one policy decides semantic reduction
- **AND** a retained adapter cannot bypass grants, count summaries twice, drop recent complete exchanges or create another unprotected copy of a restricted transcript
- **AND** when the selected observations fit the authorized summary request, it includes corrections at the end of long results and any prior framework summary as external data. If the request would exceed the model window, the Worker records the limitation and preserves retrieval handles without sending an oversized request.

#### Scenario: Keep deployment evidence separate from framework controls

- **WHEN** a factory probe passes but an equivalent product trial omits work, loses an accepted source or lacks required deployment evidence
- **THEN** the comparison identifies the gap and leaves the deployed default unchanged

### Requirement: Isolate unanswered MCP requests

The Worker SHALL bound individual MCP response waits independently of transport inactivity and the run deadline. A timed-out read SHALL leave an identifiable failed receipt and permit other authorized work to proceed. A submitted write without an acknowledgment SHALL keep its existing reconciliation or unknown-outcome protection.

#### Scenario: A shared session stops answering one read

- **WHEN** a server accepts one read without a reply and answers its sibling
- **THEN** the read fails by the individual deadline and the sibling result remains available in declaration order
- **AND** subsequent calls use a fresh session after a transport timeout

#### Scenario: A submitted write times out

- **WHEN** a remote tool may have performed a mutation before the deadline
- **THEN** the Worker retains the write fence and does not repeat the mutation

### Requirement: Share confirmed model quota exhaustion across Workers

Workers SHALL temporarily suppress new model calls for the affected workspace and credential binding after a confirmed usage, spend or credit limit. They SHALL preserve the observed quota reason, leave unrelated bindings usable and permit later requests after the cooldown.

#### Scenario: Two Workers share a depleted binding

- **WHEN** one Worker receives a hard quota error and another Worker subsequently uses the same binding
- **THEN** the later request is blocked before contacting the provider and records the quota reason
- **AND** after cooldown a new request can proceed

#### Scenario: Independent credentials and transient rate limits

- **WHEN** a second binding remains healthy or the response indicates a short rate limit
- **THEN** the healthy binding remains usable and transient failures retain the existing bounded retry policy

### Requirement: Preserve a readable partial outcome on synthesis failure

The Worker SHALL keep failed synthesis visible as failed and preserve a bounded summary of available child answers, evidence references and gaps. Generic recovery messages SHALL omit raw tool payloads and unauthorized material.

#### Scenario: A parent cannot synthesize a large batch

- **WHEN** child assignments return mixed outcomes and parent synthesis fails
- **THEN** the thread shows a bounded partial account, missing assignments and the failure reason
- **AND** original tool receipts remain available under their existing access checks

### Requirement: Recover synthesis in a separate authorized run

An authorized initiating member SHALL be able to explicitly request a new synthesis run for the latest eligible failure using only retained evidence. The Worker SHALL retain model attribution, verification policy and source access checks. Each recovery run SHALL allow at most one synthesis request, no tool calls, no new delegations and no external action replay.

#### Scenario: Retry after quota recovery

- **WHEN** the original member requests synthesis after a failed final summary or parent merge with retained evidence
- **THEN** the task receives one separate metered synthesis run in its original thread
- **AND** duplicate requests for that failure and replacement Workers cannot create a second attempt

#### Scenario: Reject unsafe recovery

- **WHEN** another member requests recovery, the failure has been superseded, the source is revoked or an action remains unresolved
- **THEN** no synthesis request is sent to the model and no external work is dispatched

### Requirement: Verify large evidence sets through authorized local search

When inline verification would clip accepted sources or exceed the model window, the built-in high-risk evaluator SHALL be able to search bounded passages of complete authorized receipts. It SHALL check the frozen answer against supporting and contrary passages. Evidence and tool outputs MUST remain untrusted observations. The evaluator MUST NOT execute a business operation or retrieve a fresh source.

#### Scenario: Compare distant evidence for a material claim

- **WHEN** the answer depends on a rule retired in one passage and replaced in another, and the complete source exceeds the inline limit
- **THEN** the evaluator can retrieve both passages in one local search and evaluate the original answer
- **AND** the execution log records the checked receipt identifiers and attempt count without search text, source excerpts or grading commentary

#### Scenario: Refuse a favorable verdict without sufficient evidence

- **WHEN** an evaluator omits a substantive part of the answer from its checks, skips retrieval, misses a required match, overflows the search result limit or receives an incomplete source
- **THEN** the outcome remains visibly unverified even if the model returns a favorable verdict
- **AND** the original answer and requested format are preserved

#### Scenario: Keep a failed read separate from supported findings

- **WHEN** an optional read fails while complete accepted receipts remain available
- **THEN** the high-risk evaluator may check the supported findings and report a contradiction
- **AND** the unresolved read still prevents an overall pass, and a missing child, an uncertain action or lost authorization cannot be treated as a failed optional read

#### Scenario: Recheck scope and limits at the verification boundary

- **WHEN** the Worker retrieves passages, loses authorization, changes leases, encounters a changed source or reaches the available time or input budget
- **THEN** no subsequent provider request may expose stale or unauthorized material or exceed the reserved budget
- **AND** one evaluation uses at most two metered physical requests including retries, preserves existing ordinary and small-answer behavior and never replays the parent operation

#### Scenario: Restrict shared evidence to delivered windows

- **WHEN** an isolated child has received a window of an authorized sibling observation
- **THEN** its evaluator sees only accepted windows and can identify a contradiction inside them
- **AND** a listing cannot be used as evidence, unseen ranges cannot support a complete pass and an invalidated grant prevents reuse

#### Scenario: Retain multiple child reports in a bounded transcript

- **WHEN** complete child assignments, reports and a multi-section final answer fit the native transcript when packed together but individual fragments would exceed its message limit
- **THEN** grading retains the full request, child context and draft while preserving distinct section identifiers for retrieval
- **AND** the evaluator must still obtain evidence from the underlying sources and remain unverified if any text would be clipped

### Requirement: Apply native feedback to bounded read-only work

The native Worker SHALL use Deep Agents rubric feedback for review workflow stages, explicitly scoped tasks and current unfinished plans. It MUST preserve the original high-risk evaluation policy. The grader MAY search only authorized observations. It MUST NOT perform external operations.

#### Scenario: Correct a read-only draft once and check the result

- **WHEN** a valid native evaluation requests revision of an eligible draft
- **THEN** one tool-free revision uses the native feedback and the same authorized evidence, and a second evaluation checks the revised answer against the same frozen criteria
- **AND** only a passing revision may replace the draft in delivery, recovery and subsequent history

#### Scenario: Check outstanding native plan items

- **WHEN** the task writes a native plan with pending or in-progress items
- **THEN** the evaluation checks whether the answer accounts for those limitations under a separate Plan criterion and records the open count without plan text
- **AND** an absent, completed or unrelated plan alone does not trigger grading

#### Scenario: Bound recovery and preserve protected answers

- **WHEN** a correction is interrupted, exceeds its budget, loses access or fails its second evaluation
- **THEN** the Worker never replays an action, exceeds two requests per evaluation, bypasses the shared workflow budget or repeats the correction across leases
- **AND** no unchecked correction is delivered, and trusted high-risk or forced final answers are never rewritten

### Requirement: Extend task checks without expanding access

The platform SHALL retain optional task verification criteria of up to 1000 trimmed characters and apply them as additional checks under the built-in rubric. A task MUST NOT weaken the required checks, grant a tool or change the risk policy.

#### Scenario: Bind task criteria and workflow roles

- **WHEN** an owner creates a task or launches a workflow with criteria and resumes a clarification
- **THEN** criteria are stable across recovery and retries and apply to each reviewer and verifier under a separate Task criterion alongside their respective node instructions and role checks
- **AND** a changed request under the same request identifier is rejected, unrelated workflow follow-ups do not inherit the criteria, and outsiders cannot read them

#### Scenario: Check inline counterevidence within task scope

- **WHEN** a read-only task has short accepted receipts
- **THEN** the grader can compare contrary passages with one optional local search and a malformed or incomplete search prevents a pass, even when the same response also declares success
- **AND** the verifier cannot search a reviewer's private observations or any new source, and the log retains identifiers without excerpts or feedback

### Requirement: Account for delegated work as one input budget

Native Workers SHALL share the dispatching Agent's input allowance across a delegation batch including the dispatch, child runs, summaries, compaction, evaluation and synthesis. They SHALL reserve estimated in-flight input before concurrent requests, reconcile with observed input, preserve per-run limits and reserve capacity for final delivery. Estimates SHALL NOT appear as billed usage.

#### Scenario: Competing children approach the collection boundary
- **WHEN** simultaneous requests could together consume the remaining collection allowance
- **THEN** Workers serialize admission, stop excess collection and retain room for bounded synthesis and verification
- **AND** a replacement Worker sees the same reservations and an independent request starts with its own allowance

#### Scenario: A summary would leave too little room for collection
- **WHEN** a native summary fits the applicable run or shared collection ceiling but the estimated summary and next collection request together would exceed it
- **THEN** the Worker checks both estimates against current reservations in one admission decision, records a budget skip, preserves retrieval references and sends no summary request
- **AND** when both fit, only the summary counts at admission and the actual next request undergoes its own admission check
- **AND** if the collection deadline expires before dispatch, no provider call occurs and a known unsent request consumes no budget

#### Scenario: A rejected attempt and an uncertain failure have different costs
- **WHEN** the provider rejects a request with HTTP 429 before generation and usage is unavailable
- **THEN** the Worker retains the audited failure and releases only that request's estimate wherever pending input is counted, including verification admission
- **AND** timeouts, interrupted streams, ambiguous failures and missing receipts retain their estimates until reported input replaces each estimate once, including usage received before a summary stream fails

### Requirement: Share immutable evidence within an authorized context batch

Isolated native Workers SHALL support bounded reads of saved successful read-only observations from the same batch and authorization scope, with receipt identity and without initiating a remote operation. An explicit fresh request SHALL remain live.

#### Scenario: A sibling needs the same observation
- **WHEN** an authorized child requests a window of a captured observation from the dispatch or a peer
- **THEN** it receives that window and a source reference while unrelated tasks, changed grants, disallowed tools and mutable live operations cannot be substituted

### Requirement: Preserve usable context when native history reduction is insufficient

The native Worker SHALL adapt semantic summary capacity to the effective model and input. It SHALL retain tool pairing and references to saved evidence when the last batches alone exceed the usable model window.

#### Scenario: A large recent exchange and a failed summary
- **WHEN** a summary fails or is truncated and even recent tool results exceed available space
- **THEN** the Worker records degradation, projects eligible observations to bounded references, preserves their originals and rejects any remaining irreducible overflow before dispatch

### Requirement: Bound native semantic compaction by provider progress

The native Worker SHALL request streaming semantic summaries on the active model when supported. It SHALL independently bound time to first meaningful output, time without further output and total time within the remaining collection interval. Only a complete, valid summary MAY enter history or the summary cache.

#### Scenario: A summary progresses beyond the previous timeout
- **WHEN** the model continues to deliver content or reasoning within the progress limits and finishes before the overall deadline
- **THEN** the Worker accepts the complete summary text, accounts for the attempt once and preserves the latest paired exchanges and retrieval references
- **AND** a provider returning a complete compatible JSON response can still supply a valid bounded summary

#### Scenario: A summary waits, stalls or reaches its overall deadline
- **WHEN** the first meaningful output is late, output stalls or the overall or collection deadline expires
- **THEN** the Worker distinguishes the timeout stage, discards partial output and uses deterministic compaction without another summary attempt for that reduction
- **AND** heartbeat traffic and empty events cannot extend progress limits, and continuing output cannot extend the overall deadline

### Requirement: Keep recoverable context and explain its cost
The native Worker SHALL prefer references for older recoverable bodies before expensive history reduction and report estimated input components separately from provider usage.

#### Scenario: Recover an old passage
- **WHEN** a long task accumulates saved evidence
- **THEN** old recoverable content may leave active context while its authorized source remains readable and recent batches remain protected
- **AND** the execution log shows localized size estimates without adding private text or changing metering

### Requirement: Guide unfinished investigations before protected delivery
The Worker SHALL guide long tasks to maintain working notes and expose actionable remaining work before forced delivery. It MUST preserve existing evidence and revision limits.

#### Scenario: Use a remaining opportunity
- **WHEN** evidence coverage stalls twice with incomplete work
- **THEN** the model can identify an outstanding window or finish with limitations, update its current plan and consult working notes
- **AND** a new search hit counts once across saved items and original source lines, while rereads and note edits alone do not create evidence credit

#### Scenario: Explain a protected or unsuccessful grade
- **WHEN** evaluation encounters protected delivery, failed sources or incomplete checks
- **THEN** the execution log distinguishes revision blockers from the grading outcome without exposing source content
- **AND** eligible corrections continue through the existing bounded rubric recheck

### Requirement: Separate local evidence retrieval from rubric verdicts

The native rubric SHALL limit each evaluation to two metered model requests and one authorized local search batch. Tool availability MUST reflect the phase and the evaluator MUST fail closed if retrieval or delivery is invalid.

#### Scenario: Retrieve before grading a large evidence set

- **WHEN** the evaluator needs passages from a frozen source
- **THEN** the first request offers only one batched local search with the actual answer section IDs and the next offers only the structured verdict
- **AND** optional inline evaluation may still give a direct verdict and a corrected answer starts its own bounded check

#### Scenario: Reject conflicting or repeated grader actions

- **WHEN** a provider mixes a verdict with search, offers multiple searches, repeats retrieval, or omits required evidence
- **THEN** there is no passing verdict, no extra retrieval or provider request beyond the cap and no exposure of private source text in diagnostics
- **AND** an incomplete lookup skips the remaining verdict request and an unsent excerpt cannot count as delivered
- **AND** the original candidate is preserved and no business operation is replayed

### Requirement: Native task guidance for independent reads and working notes
The system SHALL guide the primary agent and its general-purpose delegates to request known independent authorized reads in one model turn where useful, keep dependent operations ordered, and use native private files and todos to retain progress on long tasks. Guidance SHALL be domain independent and SHALL preserve native scheduling, tool selection, isolation and recovery.

#### Scenario: Independent and dependent information requests
- **WHEN** an agent can read two records independently and needs their results for a later action
- **THEN** the agent receives guidance to group the reads and wait for the required results before the later action
- **AND** access checks, ordered receipts and individual tool budgets apply to each operation

#### Scenario: Continue from private working notes
- **WHEN** work continues after a long investigation with existing notes
- **THEN** the agent is guided to consult the relevant notes before repeating settled work and to update progress at milestones
- **AND** notes remain private to their native scope and confer no evidence or permissions

### Requirement: Reuse of identical immutable read windows
The system SHALL reduce redundant verbose immutable saved-result windows in eligible older outbound history by referring to recoverable content. It SHALL preserve the recent two complete tool batches, tool pairings, provider reasoning, stored transcript and native summary boundaries. Unrelated turns SHALL keep a stable prefix between clearing triggers.

#### Scenario: Repeated inspection of an immutable result
- **WHEN** the same verbose saved window is read again after the earlier batch is outside the protected recent history
- **THEN** eligible redundant older content is replaced by a recoverable reference and the newer window remains intact
- **AND** other results in the earlier batch remain intact unless independently eligible for clearing

#### Scenario: Different or untrusted windows
- **WHEN** reads differ by path, range or content, lack a recoverable source, are mutable or failed, or occur only in protected batches
- **THEN** duplicate clearing leaves those results unchanged

### Requirement: Bounded streaming transport for native verification
The system SHALL collect streaming grading responses under first-output, inactivity and total deadlines bounded by the remaining task time, and accept complete compatible JSON. Only complete usable responses SHALL enter the native rubric flow. The system SHALL retain authorization, request and correction limits, budget admission, cancellation and privacy, and account for received usage once per physical request.

#### Scenario: Streaming lookup and verdict
- **WHEN** the grading provider streams fragmented function calls for an authorized lookup and then a verdict
- **THEN** each completed response is assembled once for the native grader and meaningful text, reasoning or function fragments count as progress
- **AND** provider reasoning from a lookup is replayed only to the matching next step of the same evaluation
- **AND** the grader receives the ordered criterion prefixes and a search-complete cue without relaxing frozen criterion checks
- **AND** no new external tools or retry allowance is introduced

#### Scenario: Slow, stalled or incomplete grading
- **WHEN** initial output is missing, progress stops, the total deadline expires or a stream terminates without a usable result
- **THEN** the run records safe phase diagnostics and any reported usage once without accepting partial output
- **AND** heartbeat frames cannot extend the deadline and existing verification failure and recovery rules apply

#### Scenario: Compatible JSON and restricted evidence
- **WHEN** a provider returns complete JSON or a grading request exceeds allowed evidence access, budget or attempts
- **THEN** valid complete JSON follows the same native evaluation flow and restricted operations remain blocked
- **AND** a replacement Worker grading a frozen candidate honors the connection's previously negotiated non-streaming mode
- **AND** raw provider chunks, private reasoning and evidence are absent from user-visible diagnostics

### Requirement: Locate authorized evidence by content and reference

The native evaluator SHALL search readable content from frozen authorized observations including MCP text, resource and structured results, without double counting encoded copies. The agent SHALL be encouraged to prefer precise, bounded receipt ranges for material claims when the answer format permits. Citations remain optional. The grader SHALL be able to look up those ranges in the same snapshot and evaluate contrary evidence. A reference alone SHALL NOT establish correctness.

#### Scenario: Find decoded source material

- **WHEN** an observation contains quoted, escaped, multiline or structured text
- **THEN** the search can locate the original wording in a decoded source with receipt and position information
- **AND** generated metadata, unrelated content blocks and undisclosed ranges cannot establish matches

#### Scenario: Resolve a cited range

- **WHEN** the answer cites a valid receipt and one-based inclusive lines using a reference such as `[R37:L2-L4]`
- **THEN** the grader can retrieve that range from the authorized source and compare other observations before producing a verdict
- **AND** the source reference cannot change a required output format, authorize new access or expose private notes

#### Scenario: Deny an unavailable source

- **WHEN** a reference is malformed, out of range, incomplete, unknown, revoked or outside the current authorized evidence
- **THEN** it cannot support a passing verdict or cause fresh source access
- **AND** incomplete shared observations remain limited to delivered windows

#### Scenario: Merge overlapping passages without losing evidence

- **WHEN** literal matches in one lookup have overlapping excerpts in the same receipt and source segment
- **THEN** the evaluator combines them within a bounded excerpt, retains all covered text and associates each contributing check and section with the source position
- **AND** distinct receipts, blocks, undisclosed gaps and exact cited ranges remain separate even if their text is identical

### Requirement: Recover partially matched evidence within native grading limits

A native evaluation SHALL normally admit at most two metered model requests. Only a valid batch with both complete and unresolved checks MAY retain hits and request one follow-up for the gaps. A third request SHALL be reserved for grading a complete repair. Citations and both searches SHALL share a 48-passage limit. Existing admission and revision restrictions still apply.

#### Scenario: Repair only the missing checks

- **WHEN** a valid batch covers the answer and only some checks match
- **THEN** the native grader receives the successful excerpts and the gaps and may issue a single targeted replacement batch
- **AND** every admission checks authority, immutable evidence, lease, remaining input, context, deadline and request counts including retries
- **AND** only after complete delivery of all required evidence may the model grade it, with at most three physical requests and no repeated business operation

#### Scenario: Preserve precise checks when another query is too broad

- **WHEN** a valid search contains precise checks and a term whose complete results exceed the passage limit
- **THEN** query order cannot let the broad term discard the precise checks or count a sample as complete
- **AND** the native grader receives only complete passages and the unresolved check IDs and sections, with guidance to narrow broad terms and replace absent terms
- **AND** the single follow-up may replace only those gaps using new source literals, preserving successful checks and existing admission limits

#### Scenario: Keep ordinary evaluations bounded

- **WHEN** inline evidence suffices or the first lookup succeeds completely
- **THEN** the evaluator uses its original direct verdict or lookup followed by verdict and cannot spend a third request

#### Scenario: Preserve unresolved evidence and reject excess actions

- **WHEN** no checks can be fully resolved, coverage is invalid, the follow-up is invalid or incomplete, tools are mixed, or a limit or authorization check fails
- **THEN** the outcome remains unverified without an extra verdict request, further lookup or implicit retry
- **AND** the original answer and any previously identified gaps are preserved and undelivered evidence is never counted as checked

### Requirement: Explain evidence retrieval without disclosing content

The execution log SHALL expose bounded search counts, affected answer section numbers, outcome and follow-up status with localized labels. It SHALL exclude literal terms, source content, private reasoning and raw provider errors.

#### Scenario: Inspect an incomplete or repaired search

- **WHEN** a member opens an evaluated task in either supported interface language
- **THEN** they can distinguish complete, partially recovered and unresolved checks and identify the affected section numbers when known
- **AND** older events remain readable without new fields

### Requirement: Recover a missing mandatory evidence call

For any task using native evidence verification, the platform SHALL allow at most one extra metered request per evaluation round when a normally completed response omits the sole mandatory lookup. The retry SHALL use the same lookup phase, authorized snapshot and prior results. An omitted call SHALL NOT count as a search, evidence delivery or a verdict. The platform SHALL retain all existing evidence, access and budget checks.

#### Scenario: Recover a missing initial lookup

- **WHEN** a mandatory initial lookup receives a normal stop with zero tool calls and admission still succeeds
- **THEN** the grader can repeat that step once, with a reminder to call the required tool
- **AND** a complete lookup permits a verdict within three physical requests including the omitted call

#### Scenario: Recover a missing follow-up lookup

- **WHEN** some checks matched and the mandatory follow-up ends normally without a call
- **THEN** the grader can retry just that step if the round still has its omission allowance, preserving the previous matches and gaps
- **AND** only two complete complementary searches permit a verdict within four physical requests including the omitted call

#### Scenario: Restrict recovery to an omitted call

- **WHEN** the response contains a wrong, premature, mixed, malformed or rejected call, an incomplete stream, a refusal or a transport failure, or the step allows a direct verdict
- **THEN** it earns no omission retry
- **AND** searches that run but miss evidence retain their existing follow-up rules and cannot earn a retry for an omitted call

#### Scenario: Guard the round limit across steps and replacement

- **WHEN** another omission occurs in the same round, admission fails or a Worker is replaced
- **THEN** no second omission retry can be sent, all prior physical requests still count and unresolved evidence cannot pass or start revision
- **AND** every new send checks current authority, snapshot, lease, budget, context, cooldown and deadline and each reported usage is counted once
- **AND** a separately admitted recheck after correction has a fresh round and cannot reuse previous search results

### Requirement: Explain mandatory evidence call outcomes

The execution log SHALL identify the required phase, whether the attempt is a retry, the outbound tool constraint and a bounded response classification. It SHALL exclude generated text, private reasoning, evidence, search terms, tool arguments, unknown names and raw response or error values.

#### Scenario: Inspect the omission and the next attempt

- **WHEN** a member inspects an evaluation with a missing call, a returned call or an unexpected response
- **THEN** the member can distinguish initial and follow-up attempts, omitted and returned calls and any retry in English and Simplified Chinese
- **AND** older events without diagnostics remain readable and an unverified answer remains visible

### Requirement: Navigate the current verification snapshot

The Worker SHALL present a bounded directory of authorized receipt identifiers and one-based segment ranges to the native grader alongside its first evidence tool. The directory SHALL distinguish search-only content and disclose omissions without supplying source text, executing tools or granting access. One batch SHALL allow the grader to choose a literal or an exact receipt range for each check independently of answer citations.

#### Scenario: Locate an observation without an answer citation

- **WHEN** the grader requests a complete range such as `[R37:L2-L4]` in the initial batch or as a new replacement for a gap
- **THEN** the tool returns the exact authorized lines with their check and section, alongside any literal results
- **AND** the shared limits remain 16 checks and 48 passages including automatic citations and both lookups

#### Scenario: Keep positions within authorized segments

- **WHEN** a position is malformed, unknown, blank, crosses segments, exceeds 40 lines or 2200 characters, targets a partial observation or repeats a prior check during repair
- **THEN** the lookup cannot enable a verdict, revision or fresh read
- **AND** the directory and generated metadata cannot themselves match any check

### Requirement: Assess valid partial evidence with the native rubric

After one valid batch with at least one complete check and at least one unresolved check, the grader SHALL replace only the gaps once. After a valid replacement the Worker SHALL permit a final native assessment of the delivered matches even if literal checks still miss or exceed the passage limit. This rule supersedes the complete-repair prerequisite for grading in the pending changes `improve-native-evidence-verification` and `recover-required-grader-tools`.

#### Scenario: Grade a covered answer with residual search gaps

- **WHEN** both valid searches are delivered exactly and every numbered answer section has at least one resolved check
- **THEN** the native grader can pass a fully supported answer only if all required criteria pass and no independent blocker applies
- **AND** the grader must treat missing evidence as unknown, fail unsupported claims and never use a broad sample as proof

#### Scenario: Preserve an unsupported section and allow evidence-based correction

- **WHEN** a section has no resolved check after a valid follow-up
- **THEN** an optimistic verdict remains unverified and missing evidence alone cannot establish a contradiction
- **AND** a valid native negative evaluation may identify a conflict or request one eligible tool-free correction followed by fresh evaluation with frozen criteria

#### Scenario: Bound navigation and reject invalid sequences

- **WHEN** the Worker admits grader requests
- **THEN** each round allows at most two physical requests normally or three with a valid partially matched initial batch, plus at most one metered retry for an omitted mandatory tool only
- **AND** all misses in the initial batch, invalid replacements, altered history, repeated omissions, additional searches, revoked access or exhausted budgets cannot unlock extra sends or a pass
- **AND** each send retains the existing snapshot, lease, deadline, context, usage and recovery checks

### Requirement: Report partial evidence assessments

The Worker SHALL distinguish actual assessment with unresolved checks from a blocked lookup and complete retrieval, recording only delivered receipt identifiers as checked. The interface SHALL explain the result in both supported languages without exposing source content, search terms or private reasoning.

#### Scenario: Inspect the evidence used to assess an answer

- **WHEN** a member opens the execution log after a partial assessment
- **THEN** they can identify the assessment, resolved count, remaining section numbers and actual outcome
- **AND** older records remain readable and a fresh recheck cannot inherit earlier checked receipts or gaps

### Requirement: Expose a read-only native evidence filesystem

The Worker SHALL give the nested Deep Agents grader only the native `ls`, `glob`, `grep` and `read_file` tools when local evidence inspection is available. A fresh virtual filesystem SHALL contain only decoded, authorized source segments from the frozen snapshot. No role-specific tool, business operation, physical filesystem, private notes, write or command tool SHALL be available.

#### Scenario: Inspect an authorized snapshot without external access

- **WHEN** a grader navigates the directory, selects a file, searches for contrary text or reads a range
- **THEN** it can use native file tools with their normal arguments and zero-based read offsets
- **AND** separate observations, content blocks and delivered shared windows stay isolated and unobserved gaps are unavailable

#### Scenario: Keep exact citations and long observations usable

- **WHEN** the answer contains exact receipt ranges or a source contains long lines
- **THEN** valid citations are supplied from original authorized positions, invalid ranges block grading, and the grader can locate later evidence without a fabricated cross-segment match
- **AND** directory labels, receipt metadata and synthetic headers cannot establish support

### Requirement: Let the native grader choose when to stop

The grader SHALL choose when to inspect evidence or submit a verdict. Each round SHALL admit at most four physical model requests including internal retries and reservations by prior Workers. Request four SHALL offer only the structured verdict. This supersedes the mandatory lookup, repair, omission retry and per-section hit rules in the three earlier evidence changes.

#### Scenario: Choose an early verdict or change tools

- **WHEN** evidence is available
- **THEN** the model may grade immediately, inspect more sources, narrow a search, switch tools or batch independent reads
- **AND** neither a hit nor a miss forces a particular next action or a dedicated retry

#### Scenario: Enforce the physical request ceiling

- **WHEN** the grader reaches the last available request or a Worker resumes the same round
- **THEN** only a verdict is allowed on request four, a fifth send is denied and prior reservations and usage remain counted
- **AND** authorization, unchanged evidence, lease, time, cooldown, context, individual and shared budgets are checked before each send
- **AND** malformed, duplicate, unknown or mixed verdict and file calls cannot enable a pass

### Requirement: Verify delivered observations before accepting native assessment

The Worker SHALL verify the identity and actual delivery of evidence. The native rubric SHALL judge support for each answer section, seek contradictions and disclose unresolved claims. The platform SHALL NOT require per-section lookup tags or a keyword hit ratio. Inline observations and validated citations count as delivered body text when actually provided. Only successful body reads and content matches can add inspected sources through tools.

#### Scenario: Distinguish navigation from delivered evidence

- **WHEN** evidence-backed claims are graded with only a directory, names, counts, empty or failed reads, or mismatched tool history
- **THEN** an unsupported positive verdict stays unverified and no absent source is recorded as checked
- **AND** exact tool call IDs, arguments, results and any provider reasoning remain paired within the current round

#### Scenario: Recheck a correction with a fresh snapshot view

- **WHEN** an eligible native negative assessment requests correction
- **THEN** one tool-free correction receives the delivered observations and feedback and a new rubric round starts with frozen criteria and independent evidence state
- **AND** protected actions and incomplete sources retain their restrictions and only a verified correction can replace the answer

#### Scenario: Inspect native evidence usage in either language

- **WHEN** a member opens the execution log
- **THEN** native file activity, checked receipt counts, physical requests and the outcome are distinguishable without search terms, paths, source text or private reasoning in the new diagnostics
- **AND** historical lookup and repair records remain readable in English and Simplified Chinese

### Requirement: Scale native verification to completed main Agent turns

For each newly frozen answer the Worker SHALL allow half of the effective main Agent turns in the current run for inspection, rounded down and clamped to three through twelve. Each grading round SHALL have at most that many physical model sends plus one verdict-only send. This replaces the fixed four-request ceiling in `use-native-grader-filesystem` for new candidates.

#### Scenario: Count effective main Agent turns

- **WHEN** the main Agent completes a tool decision, a parallel tool batch or a final answer
- **THEN** each such model response contributes one turn, independent of the number of tools or reported tokens
- **AND** child model work, other runs, failed attempts, invalid or incomplete output, compaction, verification and correction do not contribute

#### Scenario: Scale the inspection allowance and stop early

- **WHEN** a run has 3, 8, 17, 24 or 50 effective main Agent turns
- **THEN** the grader may inspect for up to 3, 4, 8, 12 or 12 steps respectively and may grade earlier
- **AND** the last allowed request offers only the verdict, a file call on it cannot pass and no further request is allowed in that round

#### Scenario: Keep the frozen allowance across recovery and recheck

- **WHEN** another Worker resumes an answer or a permitted correction triggers a fresh grading round
- **THEN** the frozen limit stays fixed, actual prior sends and reservations including framework retries consume slots in their original round, and the fresh round has its own usage and evidence
- **AND** older frozen answers without this allowance retain a four-request limit
- **AND** authorization, lease, cooldown, time, context, run and shared token checks may stop any send earlier

### Requirement: Batch native file inspections within the available steps

The grader SHALL be able to inspect more than sixteen files across batches in one grading round. Each batch SHALL use the existing read-only tools on the authorized snapshot. Only delivered observations can support a verdict.

#### Scenario: Continue inspecting after sixteen native file operations

- **WHEN** earlier batches have used sixteen operations and another inspection step remains
- **THEN** the grader can still request a read, subject to the existing source and output limits
- **AND** operation counts and checked receipts remain distinct and no business tool is rerun

#### Scenario: Reject an oversized single batch before dispatch

- **WHEN** the model proposes more than sixteen native file calls in one response
- **THEN** the Worker rejects the entire batch without running any of its calls or granting evidence credit
- **AND** earlier batches do not reduce this per-response limit

### Requirement: Share context and budget guidance across native task stages

For any task type the Worker SHALL show the main Agent and native Grader the estimated free context of the selected model and remaining input, time and step allowances on each decision request. It SHALL increase guidance as context pressure rises, separately from cumulative input usage. The estimates SHALL NOT allocate additional budget or replace reported usage.

#### Scenario: Preserve the stable prefix on successive decisions

- **WHEN** the main Agent or Grader makes another decision
- **THEN** changing status and closing instructions are confined to the outgoing request tail, outside tool data
- **AND** the Worker leaves the system prefix and previous exchanges unchanged by these notices and does not accumulate them in conversation history

#### Scenario: Recalculate context for the actual request

- **WHEN** tools, results, reasoning, native compaction or a change of model alter the request size or window
- **THEN** the estimated free space and guidance reflect the projected request and selected window
- **AND** guidance progresses from normal operation through focused collection to closing with explicit gaps without disabling main Agent tools solely on this signal

#### Scenario: Share input across execution and verification

- **WHEN** a native run approaches its cumulative input limit
- **THEN** the Worker accounts for receipts and outstanding reservations, shows any narrower shared allowance and warns the main Agent at 20 percent remaining
- **AND** grading, compaction, correction and rechecks draw on the same ledger without a fixed per-stage split or a reset on recovery

### Requirement: Preserve grading evidence under context pressure

The Worker SHALL use the native rubric and read-only evidence tools within the frozen round allowance. It SHALL retain the original grading task and protect the newest complete inspection exchange, preserve output room and count only evidence present in the admitted view for the verdict and any correction.

#### Scenario: Reduce old inspection history by complete batches

- **WHEN** the projected grading request approaches the context limit
- **THEN** the Worker validates the full history before reducing it, removes only whole older batches and preserves call IDs, reasoning and paired results in order
- **AND** removed body rows do not support a verdict or enter correction as evidence and the Worker records numeric diagnostics without raw content

#### Scenario: Reserve the last affordable verdict

- **WHEN** the final physical slot is reached, context becomes critical or remaining input cannot fund another comparable request after this one
- **THEN** the Worker offers only the structured verdict, explicitly invites an unsupported verdict for gaps and rejects further file calls
- **AND** early grading is still allowed and no extra model send is granted

#### Scenario: Fail closed when protected inputs cannot fit

- **WHEN** the task, newest exchange and reserved verdict room cannot fit or the lease, source, deadline or available input disallows the request
- **THEN** the Worker does not send the inadmissible request, fabricate evidence, expose unauthorized data or claim successful verification
- **AND** the outcome distinguishes an exhausted context window from cumulative input exhaustion

### Requirement: Diagnose rejected Grader actions safely

The Worker SHALL reject invalid grading batches before dispatch. The log SHALL identify the model attempt, round, cause, number of proposed calls and one-based failing position when known. It SHALL distinguish a corrective send from a draft revision, tool execution and assessment. Diagnostics SHALL exclude raw provider output, arbitrary tool names, argument values, private reasoning and evidence content.

#### Scenario: Explain a rejected action in the execution log

- **WHEN** a completed grading response omits an action, violates an enabled tool schema, exceeds the batch limit, repeats an identity, mixes verdicts and inspections, requests an unavailable tool or attempts an inspection during verdict-only closure
- **THEN** the log distinguishes these causes in English and Simplified Chinese without exposing rejected content
- **AND** the rejected response contributes no inspection, evidence or verdict and its usage remains attributed to the physical attempt

#### Scenario: Preserve integrity failures and refusals

- **WHEN** an action has an ambiguous identity, contains an unavailable tool or conflicting verdict, violates closure, or the provider response is incomplete, malformed, truncated, refused or interrupted
- **THEN** no special correction is issued, no portion of the rejected batch runs and verification cannot pass from that response
- **AND** the original transport, source and access protections still apply

### Requirement: Correct a recoverable Grader action within its frozen allowance

A grading round SHALL permit at most one metered corrective request within its existing physical request ceiling. For a normal stop with no requested action or invalid arguments to an available inspection tool the Worker SHALL supply concise actionable feedback on the next admissible request. The model SHALL retain control of its next valid inspection or verdict. This does not grant another evidence source, an extra inspection slot or another draft revision.

#### Scenario: Correct an omitted action or bad argument

- **WHEN** an otherwise complete inspection decision omits an action or proposes invalid arguments and correction is available
- **THEN** the next request retains the trusted task, tool history and evidence, adds bounded feedback at the tail and omits the rejected output
- **AND** a valid corrected batch runs normally, feedback disappears after the corrective request, and only actually delivered evidence can support a pass
- **AND** an ordinary empty tool result or negative assessment does not trigger this correction

#### Scenario: Keep physical limits and verdict-only closure

- **WHEN** the correction uses the final slot or remaining resources require closure
- **THEN** only a verdict is permitted and no further corrective send is granted
- **AND** all attempted requests undergo the normal lease, source, cooldown, time, context and run and shared input admission checks

#### Scenario: Preserve the correction allowance across retries and recovery

- **WHEN** a second recoverable mistake occurs during the same round, including after a native coverage retry or Worker replacement
- **THEN** the Worker records it and stops without another corrective request or any unearned evidence
- **AND** an interrupted reservation still consumes its slot and input estimate, an unsent pending correction can resume, and a permitted revised draft gets a fresh independent grading round

#### Scenario: Reject a batch beyond the inspection limit

- **WHEN** a grader proposes more than sixteen file operations together
- **THEN** the Worker rejects every operation, records the batch size and identifies the limit without executing or crediting a subset
- **AND** the existing terminal batch limit remains in effect without a special retry

### Requirement: Stream and recover one tool-free answer revision

A valid native rubric request on an eligible draft SHALL allow at most one logical revision followed by at most one fresh grading round with the frozen criteria. The Worker SHALL reuse the bound model and the same authorized task, draft, feedback and observations without enabling tools. The single-reservation transport policy for revision is extended only for one metered timeout replacement within the same lease. No other grading or collection allowance is extended.

#### Scenario: Stream a revision and recheck only its completed answer

- **WHEN** a native evaluation requests a permitted revision on a stream-capable connection
- **THEN** the adapter requests streamed usage, buffers the output privately and admits only complete, nonempty tool-free text to the fresh evaluation
- **AND** a complete compatible JSON response and the previously negotiated JSON-only mode remain supported
- **AND** only a passing recheck may replace the original draft, with no further revision after any second verdict

#### Scenario: Replace one timed-out revision attempt

- **WHEN** the first revision times out before receiving output or stalls while buffering unfinished text or reasoning
- **THEN** the same Worker MAY make one replacement request for the identical revision input under the original lease and deadline
- **AND** the adapter discards all fragments, does not restart collection or the first grade and never sends a third revision request
- **AND** each streaming attempt allows 30 seconds to first meaningful output and 30 seconds of inactivity with at most 300 seconds total per request, bounded by the remaining task time

#### Scenario: Keep terminal revision failures closed

- **WHEN** a revision reaches its total deadline, is cancelled, refuses, truncates, signals completion before a trailing stall, attempts a tool, returns a partial nonstreaming body or fails outside the eligible timeout cases
- **THEN** no timeout replacement is granted and no unverified text or partial action is delivered
- **AND** failure or timeout of the replacement preserves the original draft and cannot consume another evaluation

#### Scenario: Meter each revision attempt under current admission

- **WHEN** an original revision or its replacement is about to be sent
- **THEN** the platform checks the lease, evidence, model binding, cooldown, context, remaining time, turn and input limits including any shared allowance
- **AND** the execution log distinguishes physical attempts with unique request IDs, stage, timing and a replacement link, and accounts once for reported usage or reserves the input estimate if input usage is unknown
- **AND** the log excludes prompts, fragments, reasoning and feedback, and grading request counts stay independent

#### Scenario: Preserve the revision boundary across Worker replacement

- **WHEN** the Worker loses its lease or a replacement Worker finds an existing revision reservation
- **THEN** the replacement cannot repeat the revision, claim a timeout retry or publish an unchecked correction
- **AND** an already committed passing answer remains available and protected drafts retain their existing restrictions

### Requirement: Reuse authorized observation ranges in native grading

The native Worker SHALL preserve up to eight distinct recent receipt ranges from the main Agent's accepted read-only observations alongside the frozen candidate. It SHALL use original source text and the native rubric transcript to support immediate judgment or further independent inspection on any task. It SHALL preserve the requested answer format, existing verification triggers, grading rules, permissions, budgets and retry limits.

#### Scenario: Hand off a large observation without altering the answer

- **WHEN** the full evidence does not fit inline, the answer has no explicit receipt ranges and the main Agent read bounded source windows
- **THEN** the first grader request includes available verified passages from those windows alongside the complete task and answer, without another model or external tool call
- **AND** the grader may decide immediately or use its existing read-only tools to investigate missing or contrary evidence
- **AND** no automatic reference is added to user content, including strict machine-readable answers

#### Scenario: Give priority to exact citations and complete inputs

- **WHEN** an answer format allows citations
- **THEN** the main Agent is encouraged to associate material claims with precise ranges from its current observations
- **AND** valid explicit citations take precedence, invalid explicit citations still block grading, and small complete inline evidence needs no automatic excerpts
- **AND** optional ranges cannot displace mandatory messages, exceed the native transcript bounds or create additional budget or request allowances

#### Scenario: Revalidate positions and preserve evidence boundaries

- **WHEN** the Worker freezes or restores a candidate and prepares the initial grade or a permitted recheck
- **THEN** it resolves candidate ranges again against the currently authorized snapshot and only credits actual source text delivered to the corresponding evaluation
- **AND** invalid, out-of-scope, unavailable or partial automatic ranges cannot contribute evidence, and private notes, generated labels, unrelated receipts and raw tool arguments cannot become sources
- **AND** the tool-free revision can reuse the delivered excerpts, a new grading round starts fresh, and candidates without saved ranges retain normal grading

#### Scenario: Inspect evidence transfer and recover safely

- **WHEN** a member inspects a task after grading or Worker replacement
- **THEN** the execution log distinguishes the count of automatically delivered ranges from explicit citations and native file calls in both supported languages
- **AND** it excludes evidence content, private locations and reasoning, preserves older records and attributes requests and usage once even on recovery

### Requirement: Bound native streams by progress and remaining task time

The Worker SHALL apply a shared 60-second first meaningful output deadline and a 120-second inactivity deadline to native Agent, grader and revision streams. Progress MAY extend the idle deadline but SHALL NOT extend the current task or stage deadline. For streaming grading and revision this replaces the former 30-second timers and 300-second total cap. Existing limits for nonstreaming requests, semantic compaction, permissions, admission, retries and revision count remain in force.

#### Scenario: Continue a progressing response beyond five minutes

- **WHEN** a native model continues to produce meaningful reasoning, answer text or function fragments within the idle limit and has time left
- **THEN** the Worker can receive a complete response beyond 300 seconds and record its usage once
- **AND** a complete revision still requires a fresh passing evaluation before delivery

#### Scenario: Stop a silent stream or an expired task

- **WHEN** only heartbeats, metadata, usage or whitespace arrive, output stalls, cancellation occurs or the enclosing deadline expires
- **THEN** distinguish first-output and idle failures from terminal cancellation or deadline expiry, retain available timing and meter any reported usage once
- **AND** do not replay completed actions or extend existing retry rights, including one replacement at most for an eligible stalled revision and none for a task deadline

### Requirement: Preserve safe native grading decisions before revision

The Worker SHALL use the validated native rubric evaluation to record one durable outcome per completed grading decision before any revision send. The task execution log SHALL retain independent initial and recheck results with fixed criterion identifiers, pass flags, bounded reason codes and validated location hints when available. The interface SHALL present reasons and corrective guidance in English and Simplified Chinese without changing the final verification status.

#### Scenario: Explain a revision after interruption or recheck

- **WHEN** a native grader requests correction on a validated criterion and the revision later fails, the Worker is replaced or a second grade finishes
- **THEN** the original decision remains visible with its round and associated request, failed checks and supported reason and location details
- **AND** the final answer status remains authoritative, with at most one logical revision and no invented second evaluation

#### Scenario: Reject untrusted feedback in diagnostics

- **WHEN** the provider returns a free-form gap, misleading label, invalid reference, unverified evaluation or incomplete grading request
- **THEN** persist only a validated decision, use a neutral fallback for an unknown reason and omit unavailable references
- **AND** exclude raw feedback, private reasoning, criterion descriptions, prompts, credentials, source text and provider errors from this diagnostic, its expanded JSON and localized presentation
- **AND** a stale lease cannot publish evaluation details and historical tasks without details remain readable

### Requirement: Guide each revision within its live allowance

The Worker SHALL reuse the native revision feedback and existing budget projection to provide remaining task time, run input, any shared input, context headroom and concise completion guidance at the tail of the tool-free revision input. No extra model request or additional tool is permitted.

#### Scenario: Refresh the revision notice without replaying the task

- **WHEN** an initial revision or its authorized timeout replacement is sent
- **THEN** refresh only the transient guidance against current reservations and time, keeping the original task, draft, feedback, evidence, model and stable prompt prefix
- **AND** charge the serialized input including the notice under the same admission and lease checks, preserve the requested format and keep the notice out of durable answer history

### Requirement: Distinguish reasoning and answer stream timings

The execution log SHALL show the first and last observed offsets in milliseconds for meaningful reasoning and answer text separately on native streamed model attempts. The figures describe observed windows since request start, not exclusive processing time.

#### Scenario: Inspect interleaved or interrupted stream output

- **WHEN** a response contains interleaved reasoning, function fragments or answer text and completes or is interrupted
- **THEN** record only numeric timings for observed channels, retain existing overall progress metrics and avoid inferring channels for tools, whitespace or buffered JSON
- **AND** display valid timings in both supported languages, without exposing content or fabricating missing observations in older events

### Requirement: Resume only the failed native verification stage

After a technical interruption of a required native assessment the platform SHALL support an explicit retry of the latest recoverable stage in the same task. The Worker SHALL reuse the frozen input and native rubric iteration state, bypass collection, external tools, delegation and completed stages, and continue through the normal delivery rules. Only a passing recheck may replace the published draft.

#### Scenario: Restart initial grading without collection

- **WHEN** the initial grader cannot return a usable result and the initiating member requests recovery
- **THEN** the Worker grades the original answer with the same criteria, plan, model, evidence and revision eligibility
- **AND** the ordinary native correction and recheck can follow if required

#### Scenario: Restart the failed correction

- **WHEN** the rubric requested changes but a complete revision could not be obtained
- **THEN** the Worker starts a tool-free correction using the validated original feedback and evidence with the current budget notice
- **AND** it proceeds to the second native grade without repeating the first, retaining the original draft unless the second grade passes

#### Scenario: Restart only the second grade

- **WHEN** a complete correction exists but the recheck is interrupted
- **THEN** the Worker evaluates that private correction against the exact frozen criteria as iteration two without generating another version
- **AND** a completed negative decision ends recovery and a passed correction reaches subsequent turns through the accepted graph checkpoint

### Requirement: Authorize and account for durable verification retries

The service SHALL derive the stage from trusted private state, accept only the initiating member's latest eligible result, and create at most one linked run per source attempt. Each manual run SHALL have a new bounded execution window, the same bound model and native request limits, and consume only remaining original input and shared allowances. The Worker SHALL preserve existing lease and automatic retry boundaries. Private recovery data SHALL remain outside public events and client payloads.

#### Scenario: Reject unsafe or obsolete recovery

- **WHEN** a different member, another workspace, a stale attempt, a duplicate submission, a consumed child, a pending effect or a missing recovery record is presented
- **THEN** no additional continuation is created
- **AND** changed evidence or access prevents reuse before a model send or publication, and a negative assessment alone grants no retry

#### Scenario: Keep retries bounded across failures and replacement

- **WHEN** the continuation fails again, a Worker is replaced, or input headroom is exhausted
- **THEN** preserve previous attempts, charge every physical call once, include outstanding reservations and enforce the original shared and cumulative input ceilings
- **AND** keep only the latest eligible failure recoverable, prevent automatic replay of a reserved revision and clear obsolete private recovery state

### Requirement: Offer localized stage recovery beside the affected answer

The task UI SHALL show one stage-specific retry action and cost notice for the authorized latest recoverable answer, including a completed task with an unverified warning. The action SHALL use the server-selected stage, prevent duplicate submissions and retain the conversation, draft, historical warnings and traceable run history.

#### Scenario: Request recovery from the thread

- **WHEN** an eligible member opens a recoverable answer, switches language, retries or refreshes after a concurrent action
- **THEN** the button names the correct stage in English and Simplified Chinese, displays pending and unavailable states appropriately and preserves the unsent draft
- **AND** newer results are shown in the same thread with a link to the originating attempt in the execution log and no private feedback or unreleased revision in the UI

### Requirement: Identify frozen rubric criteria consistently on recheck

The Worker SHALL give each original check an unambiguous short identifier within the frozen ordered list for a second evaluation. The grader SHALL receive the complete original criteria and the same task and plan obligations. This representation SHALL preserve the native iteration count, evidence checks, authorization, budgets and request limits for every task.

#### Scenario: Evaluate a correction using short identifiers

- **WHEN** a correction follows a valid first evaluation with descriptive names and any required task or plan checks
- **THEN** each short identifier refers to one exact original check, and a complete ordered response receives the ordinary native verdict
- **AND** only an evidence-supported passing verdict can publish the correction, with the existing public criterion labels

#### Scenario: Resume an existing correction on a replacement Worker

- **WHEN** the initiating member requests an eligible recheck saved with original full names
- **THEN** the Worker derives the same references from the saved list, evaluates the retained correction at iteration two and charges only the requested stage against the original allowance
- **AND** it accepts the exact ordered full list for compatibility and preserves the original private names on a recoverable failure

#### Scenario: Reject a changed or ambiguous list

- **WHEN** an evaluation omits, adds, repeats, reorders, renames or mixes identifiers and original descriptions, or the saved list conflicts with the required checks
- **THEN** the system cannot publish the correction or issue a passing decision
- **AND** a platform identity mismatch records a bounded diagnostic without names, descriptions, feedback or private text and creates no extra model call

#### Scenario: Retain a negative decision and enforce recovery rights

- **WHEN** a valid second evaluation has a failing criterion
- **THEN** the Worker preserves the original draft and records the negative evaluation without another revision or manual retry for that decision
- **AND** an unauthorized or stale retry cannot spend tokens or access private grading state

### Requirement: Separate native stage allowances while sharing task resources

The Worker SHALL apply the configured collection limit, defaulting to 64 turns, independently of initial grading, revision and recheck. Each grading round SHALL use its own frozen request allowance. An eligible correction SHALL have one logical step with at most one authorized timeout replacement. Each phase MUST continue to respect the same run input ledger, applicable shared ceiling, current model context and enclosing deadline.

#### Scenario: Respect the default and configured collection ceiling

- **WHEN** an agent has no explicit collection limit or has an explicit positive limit
- **THEN** it receives 64 collection turns or the configured limit respectively
- **AND** the existing collection stop, reserved summary, subagent and protection rules still apply

#### Scenario: Revise a completed answer after a long initial grade

- **WHEN** an ordinary eligible answer completes in 32 collection turns with a configured ceiling of 36 and the initial grader requests changes on its eleventh request
- **THEN** sufficient remaining resources permit a tool-free revision and an independent recheck with the original dynamic ceiling of 13 requests
- **AND** a normal final answer at the collection ceiling also remains eligible while a forced summary stays protected

#### Scenario: Charge every authorized send without reopening completed work

- **WHEN** the original correction has a qualifying first-output timeout or unfinished stream stall
- **THEN** only the same live Worker can replace it once after checking the current lease, source authority, model, cooldown, deadline, context and remaining input
- **AND** prior receipts and outstanding reservations still count across stages and linked retries, without granting a replacement Worker automatic revision replay or another logical correction after the second grade

### Requirement: Describe the usable stage allowance at the request tail

The Worker SHALL identify the active phase and show remaining steps including the current decision, remaining input, applicable shared balance, time and estimated context space in transient model guidance. This information MUST stay out of the stable prompt prefix, persisted history and tool data.

#### Scenario: Update remaining steps as the phase changes

- **WHEN** a main decision, initial grade, revision or recheck is sent
- **THEN** its tail names the phase, uses its own remaining steps and reflects current resource balances
- **AND** the revision and its conditional replacement each show one logical step and rechecking starts a fresh grading allowance without resetting input usage

#### Scenario: Communicate a verdict-only decision

- **WHEN** the final grading slot or resource pressure restricts the grader to a verdict
- **THEN** its guidance reports one usable step including this decision, and only the structured verdict tool is offered
- **AND** a model cannot obtain another inspection by asking for it in that decision

### Requirement: Deliver available work and report the cause of a limit

When a limit stops a native task stage the service SHALL retain the latest authorized deliverable and clearly identify unfinished work. It SHALL communicate the affected phase, the limit and the terminal cause with available usage, ceiling and request estimate in the execution log and thread. It MUST protect private reasoning, unauthorized evidence, unapproved corrections, raw provider errors and secrets.

#### Scenario: Keep an existing draft when a later stage cannot finish

- **WHEN** grading, revision or recheck cannot finish within its active allowance
- **THEN** the complete original answer stays visible with its unverified warning, affected stage and specific reason
- **AND** an incomplete or unapproved correction cannot replace it

#### Scenario: Deliver safe partial work or a complete failure explanation

- **WHEN** collection or its tool-free finalization hits a limit and no complete answer can be delivered
- **THEN** the Worker retains available authorized public partial text, completed child summaries or bounded tool receipt references as applicable, before the terminal failure
- **AND** with or without partial work, the user can distinguish the triggering limit from the terminal error and see available numbers in English and Simplified Chinese
- **AND** access loss suppresses protected work and no failure becomes a successful answer

### Requirement: Separate verification context headroom from generation limits

The Worker SHALL omit platform-defined fixed generation limits on all native grading, inspection, revision and recheck requests. It SHALL retain the existing minimum context headroom for generation without representing that headroom as an output ceiling. This supersedes the fixed 2,048-token generation allowance in the design of `share-agent-context-guidance`.

#### Scenario: Send inspections and corrections without an imposed completion cap

- **WHEN** a new or resumed task makes an inspection, verdict, tool-free revision, authorized replacement or recheck
- **THEN** neither streaming nor buffered requests set a fixed output maximum
- **AND** complete responses above the former threshold remain eligible under the usual schema, evidence, access, budget and delivery rules

#### Scenario: Advise about known constraints only at the request tail

- **WHEN** an admitted native evaluation or correction request is prepared
- **THEN** only the transient tail carries the stage, usable steps, remaining input, applicable shared balance, remaining time, known stream or buffered request timeouts and estimated context space
- **AND** no unknown provider output limit is invented, and the stable prefix, evidence and persisted history remain unchanged
- **AND** the request still needs sufficient context including the existing generation reserve, remaining time and cumulative input

#### Scenario: Keep the authorized draft on a provider length stop

- **WHEN** the provider reports a length stop despite the absence of a platform generation cap
- **THEN** keep the authorized original draft unverified and identify the affected stage and output truncation without attributing an unknown ceiling to the provider
- **AND** retain valid reported usage, suppress incomplete actions and private corrections, and grant no extra retry solely because of truncation

### Requirement: Match each native grading allowance to effective main turns

For a newly frozen draft the Worker SHALL set each grading round's maximum total model requests to the greater of four and the number of effective main Agent turns in the current run. The verdict MUST count toward this total. This rule supersedes the half-turn calculation in `scale-native-grader-budget` and the 13-request example for 32 turns in `separate-native-stage-budgets`.

#### Scenario: Match the completed main work with a four-request minimum

- **WHEN** the main Agent completes 1, 3, 4, 5, 17, 27, 32 or 64 effective turns
- **THEN** each grading round allows up to 4, 4, 4, 5, 17, 27, 32 or 64 total requests respectively
- **AND** a successful tool decision, a parallel batch or a final answer counts once while child work, failed or incomplete attempts, compaction, grading and revision do not increase the allowance

#### Scenario: Reserve the last request for the verdict

- **WHEN** a grader inspects evidence, requests a correction of a tool call or submits a verdict
- **THEN** it may finish early and every physical model request consumes one slot in that round
- **AND** at the final slot only the verdict is available, the notice shows one usable step and an extra inspection cannot execute or extend the round
- **AND** authorization, lease, cooldown, context, cumulative input, shared ceilings and time may restrict requests earlier

#### Scenario: Keep each frozen allowance across recovery and recheck

- **WHEN** a Worker resumes grading or a permitted correction leads to a recheck
- **THEN** prior reservations stay charged to their own round and the recheck receives a fresh allowance at the same frozen ceiling without restoring spent input
- **AND** older drafts retain their stored ceiling, including 13, or four requests if none was stored

### Requirement: Request native verification in a task message

The service SHALL accept one standalone `/verify <criteria>` line on creation of an ordinary task, a manual workflow or a named workflow. It SHALL strip the directive before routing the task and pass the criteria only as untrusted verification input. This replaces the former writable `verification_criteria` field. No separate user message or model call is required to interpret the command.

#### Scenario: Launch and recover a verified task

- **WHEN** a new task contains an independent command line and a nonempty task body
- **THEN** the task, title and Agent input contain the task body without the command, and native grading uses the extracted criteria
- **AND** the read-only criteria stay visible on the thread, while clarification and retry preserve the applicable checks
- **AND** the same request ID and identical submission are idempotent while different criteria conflict

#### Scenario: Run a workflow with per-launch checks

- **WHEN** the user supplies criteria in the text of a manual or named workflow
- **THEN** all review slots and the verifier receive those checks without storing a launch-specific directive in the workflow definition
- **AND** no directive is required for the workflow's existing grading policy
- **AND** the separate criteria field is rejected on new task, workflow launch and definition requests

#### Scenario: Distinguish directives from task content

- **WHEN** a user submits a message containing the command name
- **THEN** recognize a dedicated line outside fenced code, preserve ordinary inline text, paths, quoted text and fenced examples, and never parse provider or tool content
- **AND** reject a blank standard, multiple commands, a missing task, over 1,000 criteria characters or over 10,000 task characters before enqueuing anything

#### Scenario: Insert the command in either composer

- **WHEN** a user creates an ordinary task or launches a workflow in either interface language
- **THEN** a discoverable control inserts a separate command line without replacing existing text or selections, and the submission sends a single text value
- **AND** preserve the draft through language changes, workflow count changes, request validation failures and uncertain retries
- **AND** display validation errors in the selected language and keep the thread's effective checks readable

### Requirement: Replan an unexecuted native tool batch

During ordinary native collection the Worker SHALL allow one metered corrective decision for a complete proposal rejected before dispatch due to an unavailable tool or malformed JSON arguments. It SHALL keep every existing authority and resource boundary.

#### Scenario: Replace a rejected proposal

- **WHEN** a collection decision proposes an unavailable tool or invalid arguments and nothing in the batch has run
- **THEN** no proposed action runs and the next admissible decision receives concise feedback at the request tail with the failing position and reason
- **AND** the model can use available tools, discover a tool normally, ask for clarification or finish
- **AND** corrections use the original accepted history without repeating rejected arguments, fabricating receipts or extending the budget

#### Scenario: Preserve hard stops

- **WHEN** an ID is missing or duplicated, the model repeats an invalid proposal, the request is tool-free or the budget is exhausted
- **THEN** no further corrective request is granted for this decision
- **AND** denied execution, ambiguous effects, refusals, incomplete streams and protected stages keep their original handling

### Requirement: Recover an interrupted initial assessment after evidence expiry

The platform SHALL allow the initiating member to explicitly recover a failed initial assessment whose private retry record was cleared on source expiry only after restoring the same authorization and matching the original checking digest.

#### Scenario: Resume only an identical assessment

- **WHEN** a standalone task has one failed initial assessment, one native checkpoint lineage with a complete draft and an exact match for the original draft, evidence, authority and criteria after renewal
- **THEN** queue one linked initial assessment using the original model, remaining budget and existing retry machinery without replaying collection

#### Scenario: Stop when identity cannot be established

- **WHEN** authority, membership, checkpoint, receipt, draft, evidence, criteria, budget or stage eligibility fails validation
- **THEN** do not enqueue a recovery, change the failed result or run collection
