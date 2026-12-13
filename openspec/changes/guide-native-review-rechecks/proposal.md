## Why

The GLM High replay of PR #2 stopped after three batches revisited evidence. No semantic reduction ran. A required grader search also failed with invalid_search. The trace cannot distinguish parallel search calls from a second search. Address both paths using the installed middleware.

## What Changes

- Give the native reviewer a normal decision turn and one focused evidence recheck before imposing a hard stop for stale collection. Preserve ordinary rubric eligibility and existing hard limits.
- Narrow grader tools by phase inside RubricMiddleware. Require one local batch for large evidence and expose only the verdict after retrieval. Keep optional inline checks and fail closed on protocol violations.

## Capabilities

### Modified Capabilities

- `task-conversations` — allow a bounded model decision during repeated evidence reads and separate mandatory retrieval from grading.

## Impact

Native evidence policy, verification middleware, tests and operator guidance. No schema, pricing, concurrency, model, credential or dependency changes.
