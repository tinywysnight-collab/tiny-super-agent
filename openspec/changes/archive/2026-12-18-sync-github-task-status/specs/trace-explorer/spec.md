# Spec Delta

## ADDED Requirements

### Requirement: Compare individual executions and inspect their steps

Members SHALL be able to compare the executions of one or more selected tasks in Observability (while keeping multi-task aggregate side-by-side comparison enabled when two or more tasks are selected) and inspect individual model calls in the associated conversation. Both localized tables SHALL respect current conversation access, exclude ingestion and distinguish unreported data from zero.

#### Scenario: Compare runs of one or several tasks
- **WHEN** a member selects a task with multiple runs or selects several accessible tasks and opens the execution table
- **THEN** one row per run identifies the task, model, effort when recorded, status, time, requests and receipts, tool calls and failures, input, cache, output, total tokens and estimated cost. Each row links to the corresponding trace. Resolved waits are historical.

#### Scenario: Inspect model calls and associated tools
- **WHEN** a member opens a run trace with multiple calls and tool operations
- **THEN** an ordered step table shows stage, model, status, elapsed time, token and cache data, actions and tool failure counts for the current attempt. Superseded attempts remain separate. Missing details are indicated. For older single-attempt runs without spans, available receipts can supply explicitly labeled historical steps without exposing tool inputs or outputs.
