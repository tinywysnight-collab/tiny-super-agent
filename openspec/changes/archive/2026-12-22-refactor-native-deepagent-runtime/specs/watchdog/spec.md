# watchdog Specification Delta

## ADDED Requirements

### Requirement: Supervise loops deterministically by default with an operator observe override

The Worker SHALL default to active deterministic supervision (`enforce`) across all Agent versions and built-in `general-purpose` child invocations, and SHALL accept `AGENTOS_WATCHDOG_MODE=observe` only as an operator passive-logging escape hatch (rejecting invalid `AGENTOS_WATCHDOG_MODE` values at startup). Watchdog MUST add no independent model or tool requests, grant no capabilities, and leave existing hard limits, retries, grading and usage accounting in force.

#### Scenario: Active default supervision versus operator observe rollback

- **WHEN** a persistent read failure repeats through the escalation thresholds on a default Worker (`AGENTOS_WATCHDOG_MODE` unset or `enforce`) versus a Worker restarted with `AGENTOS_WATCHDOG_MODE=observe`
- **THEN** the default Worker executes the active deterministic supervision sequence (path correction / targeted hint, wrap-up request, and safe main-Agent pause or child early return), whereas the `observe` Worker records only observations without modifying tool outputs, prompts, or run lifecycle
- **AND** detection itself adds no provider request or tool receipt, and actual prompt tokens remain attributable to ordinary Agent requests.

### Requirement: Isolate unproductive built-in helper delegations

Each main and built-in `general-purpose` child invocation SHALL have its own progress history within the shared run budget. Under active supervision a persistently blocked child SHALL return its available evidence and blocker to the parent without suspending healthy siblings. The parent SHALL independently detect repetitive delegation of equivalent work with unchanged outcomes.

#### Scenario: Isolate two concurrent calls to the built-in helper

- **WHEN** one `general-purpose` invocation loops through wrap-up while a concurrent `general-purpose` invocation in the same turn advances
- **THEN** only the blocked invocation returns early, the other finishes normally, and the parent receives both outcomes without a task-wide Watchdog wait
- **AND** the early return records `child_returned` on the child `invoke_agent` span, parent `task` span, and `Execution log` while completing the framework `task` receipt without counting a synthetic `subagent_error` tool failure.

#### Scenario: Detect repeated delegation without penalizing new assignments

- **WHEN** the parent sends equivalent `task` assignments three times with unchanged outcomes and subsequently changes the assignment or receives new child evidence
- **THEN** repeated delegation is identified in the parent, distinct assignments remain independent and new evidence clears escalation.

## REMOVED Requirements

### Requirement: Control deterministic supervision by mode

**Reason**: Replaced by `Supervise loops deterministically by default with an operator observe override`, retiring the three-mode rollout matrix and per-Agent `watchdog_mode` downgrades.
**Migration**: Run Workers with default active supervision (unset or `AGENTOS_WATCHDOG_MODE=enforce`), and set `AGENTOS_WATCHDOG_MODE=observe` only when an operator temporarily requires passive observation across a Worker process.

### Requirement: Contain unproductive delegated work

**Reason**: Replaced by `Isolate unproductive built-in helper delegations` following the retirement of workspace specialist subagents under `task`.
**Migration**: Use `task` for built-in `general-purpose` helper subtasks and enroll workspace Agents in the thread for peer collaboration via `mention_agent`.
