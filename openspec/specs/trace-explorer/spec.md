# trace-explorer Specification

## Purpose

Help members locate the recorded execution of a conversation and compare resource use across tasks they can access.

## Requirements

### Requirement: Find authorized traces and open a specific run

Observability SHALL page accessible tasks by newest matching run, with search by title, Agent, model or task, thread, run or trace ID. Filter by current task status and run time. Each row MUST show current task status, run count and task totals. Expansion SHALL reveal all conversation runs in order. Exclude channel ingestion, messages, span payloads and credentials.

#### Scenario: Search and open one run in a multi-run thread
- **WHEN** a member searches by a trace ID
- **THEN** the task expands with the matching run marked. Opening it shows the corresponding thread with its inspector expanded and that run in view, including after reloading the link.

#### Scenario: Distinguish a resolved interruption from a pending question
- **WHEN** an initial run stops to ask a question and a subsequent run completes after the user's reply
- **THEN** the task appears once as completed in the list and comparison. Filtering for waiting tasks excludes it. The expanded runs and inspector identify the earlier wait as historical and the later run as completed.

#### Scenario: Filter, paginate and recover from an empty search
- **WHEN** a user combines text, state and time filters, navigates between pages or clears an empty result
- **THEN** matching tasks appear in stable order without duplicates and clearing the filters restores the newest page.

#### Scenario: Enforce conversation access on both reads
- **WHEN** the viewer is an uninvited workspace administrator, is in another workspace, or loses repository access
- **THEN** the list and comparison enforce current thread access, including inherited Channel restrictions, without revealing inaccessible task metadata.

### Requirement: Compare distinct tasks side by side

Members SHALL be able to select two or more distinct tasks across result pages using one checkbox per task. The comparison MUST include all conversation runs belonging to each selected task, report model turns, tokens, execution duration, cache usage, tool calls and failures and estimated USD, and distinguish missing or partial data from measured zero.

#### Scenario: Select distinct tasks across searches
- **WHEN** a user selects one multi-run task and two other tasks, switches languages and opens comparison
- **THEN** three task columns appear in selection order. The user can remove a task, clear the selection and follow a link to its conversation.

#### Scenario: Compare attempts, idle time and unavailable data
- **WHEN** a task spans multiple runs and a superseded attempt, or historical trace details are missing
- **THEN** the winning attempt supplies each run's turn count and duration, idle gaps are excluded, recorded billing usage is preserved and fallback or missing values are identified.
