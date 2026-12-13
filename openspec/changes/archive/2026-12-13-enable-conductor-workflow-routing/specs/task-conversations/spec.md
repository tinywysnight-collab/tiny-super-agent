# Spec Delta

## MODIFIED Requirements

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
