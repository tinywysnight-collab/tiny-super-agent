# trace-explorer Specification

## MODIFIED Requirements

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
