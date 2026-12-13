## ADDED Requirements

### Requirement: Resume only the failed native verification stage

After a technical interruption of a required native assessment the platform SHALL support an explicit retry of the latest recoverable stage in the same task. The Worker SHALL reuse the frozen input and native rubric iteration state, bypass collection, external tools, delegation and completed stages, and continue through the normal delivery rules. Only a passing recheck may replace the published draft.

#### Scenario: Restart initial grading without collection

- **WHEN** the initial grader cannot return a usable result and the initiating member requests recovery
- **THEN** the Worker grades the original answer with the same criteria, plan, model, evidence and revision eligibility
- **AND** the ordinary native correction and recheck can follow if required

#### Scenario: Restart the failed correction

- **WHEN** the rubric requested changes but a complete revision could not be obtained
- **THEN** the Worker starts a tool-free correction using the validated original feedback and evidence with the current budget notice
- **AND** it proceeds to the second native grade without repeating the first, retaining the original draft unless the second grade passes

#### Scenario: Restart only the second grade

- **WHEN** a complete correction exists but the recheck is interrupted
- **THEN** the Worker evaluates that private correction against the exact frozen criteria as iteration two without generating another version
- **AND** a completed negative decision ends recovery and a passed correction reaches subsequent turns through the accepted graph checkpoint

### Requirement: Authorize and account for durable verification retries

The service SHALL derive the stage from trusted private state, accept only the initiating member's latest eligible result, and create at most one linked run per source attempt. Each manual run SHALL have a new bounded execution window, the same bound model and native request limits, and consume only remaining original input and shared allowances. The Worker SHALL preserve existing lease and automatic retry boundaries. Private recovery data SHALL remain outside public events and client payloads.

#### Scenario: Reject unsafe or obsolete recovery

- **WHEN** a different member, another workspace, a stale attempt, a duplicate submission, a consumed child, a pending effect or a missing recovery record is presented
- **THEN** no additional continuation is created
- **AND** changed evidence or access prevents reuse before a model send or publication, and a negative assessment alone grants no retry

#### Scenario: Keep retries bounded across failures and replacement

- **WHEN** the continuation fails again, a Worker is replaced, or input headroom is exhausted
- **THEN** preserve previous attempts, charge every physical call once, include outstanding reservations and enforce the original shared and cumulative input ceilings
- **AND** keep only the latest eligible failure recoverable, prevent automatic replay of a reserved revision and clear obsolete private recovery state

### Requirement: Offer localized stage recovery beside the affected answer

The task UI SHALL show one stage-specific retry action and cost notice for the authorized latest recoverable answer, including a completed task with an unverified warning. The action SHALL use the server-selected stage, prevent duplicate submissions and retain the conversation, draft, historical warnings and traceable run history.

#### Scenario: Request recovery from the thread

- **WHEN** an eligible member opens a recoverable answer, switches language, retries or refreshes after a concurrent action
- **THEN** the button names the correct stage in English and Simplified Chinese, displays pending and unavailable states appropriately and preserves the unsent draft
- **AND** newer results are shown in the same thread with a link to the originating attempt in the execution log and no private feedback or unreleased revision in the UI
