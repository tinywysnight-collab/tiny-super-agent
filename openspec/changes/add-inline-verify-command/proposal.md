# Proposal

## Why

The additional criteria entry was available in the workflow editor but absent from the ordinary task composer. One command in the same message lets a user request native verification consistently across both entry points.

## What Changes

- Accept a standalone `/verify <criteria>` line in an ordinary task or a manual or named workflow launch. Extract it before dispatch and apply the existing verification behavior.
- Provide a localized command insertion control. Preserve the draft and selection across editing, retries and language changes.
- **BREAKING** Remove the separate criteria input from task creation, workflow launch and saved workflow definitions. Existing submission clients must send the command in the task text.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `task-conversations` owns task submission, command routing, grading criteria and retries.

## Impact

The API, workflow launcher, composer, tests and operator instructions change. The internal per-task record and read-only thread summary remain available. The feature requires no new inference call or database column. No task history is deleted.
