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
