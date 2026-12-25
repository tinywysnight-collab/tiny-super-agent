# trace-explorer Specification

## Purpose

Help members locate the recorded execution of a conversation and compare resource use across tasks they can access.

## Requirements

### Requirement: Find authorized traces and open a specific run

Observability SHALL page accessible tasks by newest matching run, with search by title, Agent, model or task, thread, run or trace ID, and filters for current task status, run time and durable `runs.watchdog_summary` history. Each row MUST show current task status, run count, task totals and a separate Watchdog summary, expanding all conversation runs in order and surfacing Watchdog actions in execution and step tables. Exclude channel ingestion, messages, span payloads and credentials.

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

#### Scenario: Find tasks with confirmed interventions

- **WHEN** a viewer selects Intervened in Observability → Traces
- **THEN** each accessible task with a matching run containing an actual path correction, nudge, wrap-up request, child return or pause appears once with an action count and highest intervention. Expansion identifies the affected runs, reasons and outcomes and opens the corresponding decision in the inspector.
- **AND** Observed only includes tasks with findings and no actual intervention in recorded history. Paused matches a committed Watchdog pause even if the task later completed. Neither an ordinary question nor an unexecuted suggestion qualifies as an intervention.

#### Scenario: Combine Watchdog history with current status and time

- **WHEN** a viewer filters completed tasks by a previous Watchdog pause, time window and search text, then changes pages or languages
- **THEN** the same run satisfies the run filters before task grouping and pagination, the task retains its current status and complete authorized history, and expanded rows distinguish historical waits from active ones
- **AND** only canonical decisions count. Retained `runs.watchdog_summary` keeps historical `Intervened`, `Paused` and `Observed` filters intact after whole-UTC-month `trace_spans` partitions (`bound_end <= now - retention_days * 86400`) detach, falling back to the run overview when detail spans have aged out. Missing coverage on pre-Watchdog runs appears as unavailable or partial. Canonical winning/active attempts supply Watchdog filters, badges, action counts, per-call step rows, turn counts and execution duration (excluding superseded Watchdog decisions and read-only simulations), whereas recorded billing usage (`model_requests`, `model_calls`, tokens, cache, `estimated_usd` and tool counts) across task rows, `POST /api/observability/traces/compare` and `POST /api/observability/traces/runs` preserves all deduplicated requests and receipts validly recorded before lease loss across attempts (with zero simulated usage and zero post-expiry late receipts). Changing languages preserves filters, selection and navigation.

### Requirement: Compare distinct tasks side by side

Members SHALL be able to select two or more distinct tasks across result pages using one checkbox per task. The comparison MUST include all conversation runs belonging to each selected task, report model turns, tokens, execution duration, cache usage, tool calls and failures and estimated USD, and distinguish missing or partial data from measured zero.

#### Scenario: Select distinct tasks across searches
- **WHEN** a user selects one multi-run task and two other tasks, switches languages and opens comparison
- **THEN** three task columns appear in selection order. The user can remove a task, clear the selection and follow a link to its conversation.

#### Scenario: Compare attempts, idle time and unavailable data
- **WHEN** a task spans multiple runs and a superseded attempt, or historical trace details are missing
- **THEN** the winning attempt supplies each run's turn count and duration, idle gaps are excluded, recorded billing usage is preserved and fallback or missing values are identified.

### Requirement: Compare individual executions and inspect their steps

Members SHALL be able to compare the executions of one or more selected tasks in Observability (keeping multi-task comparison enabled when two or more tasks are selected) and inspect individual model calls in the conversation. Each run row and search filter SHALL attribute execution to that run's bound Agent (`runs.agent_id`), identify `Router`-only `stage_plan` or unbound routing runs distinctly, respect access, exclude ingestion, and distinguish unreported data from zero.

#### Scenario: Compare runs of one or several tasks
- **WHEN** a member selects a task with multiple runs or selects several accessible tasks and opens the execution table
- **THEN** one row per run identifies the task, model, effort when recorded, status, time, requests and receipts, tool calls and failures, input, cache, output, total tokens and estimated cost. Each row links to the corresponding trace. Resolved waits are historical.

#### Scenario: Inspect model calls and associated tools
- **WHEN** a member opens a run trace with multiple calls and tool operations
- **THEN** an ordered step table shows stage, model, status, elapsed time, token and cache data, actions and tool failure counts for the current attempt. Superseded attempts remain separate. Missing details are indicated. For older single-attempt runs without spans, available receipts can supply explicitly labeled historical steps without exposing tool inputs or outputs.

#### Scenario: Identify each run's executing Agent across a multi-Agent thread
- **WHEN** a multi-Agent thread runs one `@architect` turn followed by a parallel `@security-reviewer @perf-reviewer` batch (producing a `stage_plan` Router run plus two peer Agent runs), and an authorized member searches Observability → Traces by `"Security Reviewer"` or `"Architect"` and opens **Compare runs**
- **THEN** searching by an Agent name matches only actual Agent executions (falling back to `tasks.agent_id` strictly on legacy pre-upgrade Agent runs), **Compare runs** displays the `stage_plan` anchor row as `Router` (`agent_id = null`) with its own routing tokens/USD alongside the three Agent execution rows without falsely attributing `stage_plan` to `Architect`, and task totals count each run's usage once.

### Requirement: Surface model error reasons and recovery badges in execution step tables

When inspecting a run's ordered model call step table, each step row SHALL surface concise localized indicators for retry or capability-downgrade counts and redacted terminal error codes or HTTP statuses, allowing authorized viewers to jump to or expand the corresponding trace span diagnostic without exposing raw payloads or internal endpoint hosts.

#### Scenario: Inspect retried and failed model steps in a run execution

- **WHEN** an authorized member opens a run trace whose first model turn succeeded after an automatic capability downgrade or retry and whose second model turn failed with an upstream HTTP or protocol validation error
- **THEN** the ordered step table marks Step 1 with its retry/downgrade indicator and Step 2 with its error status and concise redacted error summary badge (such as HTTP status or validation issue), and activating Step 2 scrolls to and opens the corresponding `chat` span's diagnostic block in `#turn-trace-inspector`.
