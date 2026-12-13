# Proposal

## Why

Members can configure a workflow in Workflows, but a request in Conductor can only select an Agent or return to an existing thread. A member should be able to save a useful configuration once and name it in a new request without teaching Conductor how the work is done.

## What Changes

- Let a workspace administrator save, edit and disable named workflow definitions. Members see the active definitions available to them, with descriptions and required inputs.
- Use one fixed command, `/workflow`. Open the authorized list as the member types, or let them type or paste a complete request such as `/workflow Inventory Total red 3, blue 4`. Sending a complete request requires no picker interaction. Only sending starts work.
- Keep natural-language instructions such as “Use the Inventory Total workflow to total red 3, blue 4.” Preserve `@Agent` assignments, ordinary requests and replies.
- Separate selection from execution. Conductor resolves one authorized definition and passes the member's original input to its registered handler. The handler validates inputs, prepares the plan and controls execution. No business terms, URL rules, provider choices or stage names belong in workflow routing.
- Ask for a correction when the target or input is unclear. Keep a single visible task, a versioned launch record and an idempotent retry for accepted submissions.
- Reuse the existing manual workflow implementation as the first handler. Prove extensibility with a second, unrelated handler in an isolated test workspace.
- Provision the current workspace once with its saved definition named `code review`. It appears as an ordinary catalog choice. Each launch still needs a fresh request. Other workspaces receive no built-in selection or configuration.

## Capabilities

### New Capabilities

- `workflow-routing` defines reusable workflow identities, authorized discovery, selection, handler dispatch and traceable recovery.

### Modified Capabilities

- `task-conversations` extends “Two entry points for assigning tasks” to cover named workflows in the main conversation while preserving ordinary Agent routing.

## Impact

The change affects the Workflows editor and Conductor composer, localized strings, task intake, workspace storage, routing decisions, execution records and acceptance fixtures. It builds on the manual execution path in `add-review-verification-workflow`. Existing definitions of Agents and existing threads require no conversion. The manual launch API remains available.

A general workflow designer, executable uploads, automatic triggers, new execution privileges and changes to the Agent harness are out of scope.

See the [design and diagrams](design.md) and the [manual casebook](testcases.md).
