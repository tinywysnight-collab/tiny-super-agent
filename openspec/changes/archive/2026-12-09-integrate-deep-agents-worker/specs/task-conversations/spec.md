# Recoverable Agent execution

## ADDED Requirements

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
