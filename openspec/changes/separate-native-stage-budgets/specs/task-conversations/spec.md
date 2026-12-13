## ADDED Requirements

### Requirement: Separate native stage allowances while sharing task resources

The Worker SHALL apply the configured collection limit, defaulting to 64 turns, independently of initial grading, revision and recheck. Each grading round SHALL use its own frozen request allowance. An eligible correction SHALL have one logical step with at most one authorized timeout replacement. Each phase MUST continue to respect the same run input ledger, applicable shared ceiling, current model context and enclosing deadline.

#### Scenario: Respect the default and configured collection ceiling

- **WHEN** an agent has no explicit collection limit or has an explicit positive limit
- **THEN** it receives 64 collection turns or the configured limit respectively
- **AND** the existing collection stop, reserved summary, subagent and protection rules still apply

#### Scenario: Revise a completed answer after a long initial grade

- **WHEN** an ordinary eligible answer completes in 32 collection turns with a configured ceiling of 36 and the initial grader requests changes on its eleventh request
- **THEN** sufficient remaining resources permit a tool-free revision and an independent recheck with the original dynamic ceiling of 13 requests
- **AND** a normal final answer at the collection ceiling also remains eligible while a forced summary stays protected

#### Scenario: Charge every authorized send without reopening completed work

- **WHEN** the original correction has a qualifying first-output timeout or unfinished stream stall
- **THEN** only the same live Worker can replace it once after checking the current lease, source authority, model, cooldown, deadline, context and remaining input
- **AND** prior receipts and outstanding reservations still count across stages and linked retries, without granting a replacement Worker automatic revision replay or another logical correction after the second grade

### Requirement: Describe the usable stage allowance at the request tail

The Worker SHALL identify the active phase and show remaining steps including the current decision, remaining input, applicable shared balance, time and estimated context space in transient model guidance. This information MUST stay out of the stable prompt prefix, persisted history and tool data.

#### Scenario: Update remaining steps as the phase changes

- **WHEN** a main decision, initial grade, revision or recheck is sent
- **THEN** its tail names the phase, uses its own remaining steps and reflects current resource balances
- **AND** the revision and its conditional replacement each show one logical step and rechecking starts a fresh grading allowance without resetting input usage

#### Scenario: Communicate a verdict-only decision

- **WHEN** the final grading slot or resource pressure restricts the grader to a verdict
- **THEN** its guidance reports one usable step including this decision, and only the structured verdict tool is offered
- **AND** a model cannot obtain another inspection by asking for it in that decision

### Requirement: Deliver available work and report the cause of a limit

When a limit stops a native task stage the service SHALL retain the latest authorized deliverable and clearly identify unfinished work. It SHALL communicate the affected phase, the limit and the terminal cause with available usage, ceiling and request estimate in the execution log and thread. It MUST protect private reasoning, unauthorized evidence, unapproved corrections, raw provider errors and secrets.

#### Scenario: Keep an existing draft when a later stage cannot finish

- **WHEN** grading, revision or recheck cannot finish within its active allowance
- **THEN** the complete original answer stays visible with its unverified warning, affected stage and specific reason
- **AND** an incomplete or unapproved correction cannot replace it

#### Scenario: Deliver safe partial work or a complete failure explanation

- **WHEN** collection or its tool-free finalization hits a limit and no complete answer can be delivered
- **THEN** the Worker retains available authorized public partial text, completed child summaries or bounded tool receipt references as applicable, before the terminal failure
- **AND** with or without partial work, the user can distinguish the triggering limit from the terminal error and see available numbers in English and Simplified Chinese
- **AND** access loss suppresses protected work and no failure becomes a successful answer
