# Trace explorer

## MODIFIED Requirements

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
