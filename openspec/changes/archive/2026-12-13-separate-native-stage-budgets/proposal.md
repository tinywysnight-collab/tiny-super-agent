# Proposal

## Why

A task with 32 main requests and 11 initial grading requests could not start its first revision. Revision admission counted all 43 requests against a collection limit of 36 even though the run still had 3,283,209 input tokens. Each phase needs an explicit allowance while continuing to share the same resources.

## What Changes

- Raise the default main collection ceiling to 64 turns and preserve explicit agent settings.
- Keep the existing independent initial and second grading rounds. Give one logical correction its own admission check and preserve the single eligible timeout replacement.
- Tell each model which phase it is in and what remains in the existing transient request tail. Show one usable step when a grader must finish early.
- Deliver the available authorized result with a clear verification warning or partial status. When a limit prevents an answer, return the complete safe cause and quantities in the thread and execution log in both supported languages.
- Preserve cumulative input accounting, delegated ceilings, elapsed time, recovery rights and publication checks.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `task-conversations` defines how collection, grading and correction consume steps and shared resources across all native tasks.

## Impact

The Worker budget defaults, verification admission and model guidance change alongside result delivery and the existing bilingual thread display. Tests and the operator guide describe the new behavior. No new dependencies, persisted counters, schema migrations or task-specific workflows are needed.
