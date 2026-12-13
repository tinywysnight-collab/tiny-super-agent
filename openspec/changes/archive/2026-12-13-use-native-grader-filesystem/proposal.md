# Proposal

## Why

A bespoke lookup schema currently dictates which checks a grader must make and when it may stop. Deep Agents can expose its existing file tools to the nested grader using only the current task's authorized evidence.

## What Changes

- Replace the custom lookup with native read-only file tools over a fresh virtual snapshot for every task type. Keep exact citation validation and existing authorization.
- Let the grader choose observations, repeat a search, change tools or submit an early verdict. Cap each evaluation round at four actual model requests with the last reserved for grading.
- Track delivered source text separately from navigation and provide localized counts. Retain native feedback, bounded correction, evidence isolation, recovery and accounting.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `task-conversations` gains autonomous native evidence inspection during answer verification.

## Impact

Worker grading, read-only evidence projection, execution diagnostics, documentation and tests. Uses the installed Deep Agents release. No new service, database table, permission grant, model setting or workflow role.
