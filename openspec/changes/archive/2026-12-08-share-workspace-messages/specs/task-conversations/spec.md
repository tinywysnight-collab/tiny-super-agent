# Task conversations delta

## ADDED Requirements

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

## MODIFIED Requirements

### Requirement: Workspace call metering and cost

The platform MUST display model request counts, deduplicated receipts received, priceable receipt counts, tool call counts aggregated by task, input and output tokens, and estimated USD cost for tasks visible to the current account in the workspace, by task and by model. The estimate must show its basis and be distinguishable from the subscription bill. Calls with missing usage or unknown rates are marked unpriced. Mixed results show how many calls the estimate covers.

#### Scenario: Model timeout, retry and historical metering

- **WHEN** a model request receives no valid receipt and a subsequent retry receives one, or the user inspects a historical task that predates request logging
- **THEN** the two recorded requests and one receipt are counted separately. Pricing uses reported usage and known rates. Users can identify these counts in workspace, task and model details. Incomplete historical log coverage is explicitly labeled so that missing records do not appear as zero requests.

#### Scenario: Only some requests report usage after a retry in the same thread

- **WHEN** the first model request times out and the retry's receipt reports 11 input tokens and 2 output tokens
- **THEN** the task list, task thread and workspace totals include the 13 known tokens contributed by this task and mark its usage as partially reported. They show usage as not reported when no token counts are known. Each receipt covers only requests in its own run.

#### Scenario: Historical receipts and cache discounts

- **WHEN** the workspace has GLM-5.4 receipts, receipts from a model with unknown pricing, and some calls that report cache hits
- **THEN** each deduplicated receipt counts once. Known cached input uses the cached rate. Older receipts without cache details use the standard input rate for the estimate. Calls with unknown rates are excluded from the priced subtotal.

#### Scenario: Look up weather for multiple cities in one message

- **WHEN** the user asks for the weather in Shanghai and New York and the model requests two calls to the authorized weather tool in the same turn
- **THEN** the Worker executes both calls, saves two receipts and returns the results together to the model with their respective call IDs. The reply appears in the original thread. Each tool call counts separately and the model response counts once.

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
