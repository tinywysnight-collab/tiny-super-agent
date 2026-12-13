## ADDED Requirements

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
