# Proposal

## Why

A grader can finish reading all authorized sources and still return an unusable second evaluation. Copying several long first-round criterion names exactly creates an avoidable failure point. Two attempts on one saved correction ended with `criteria_mismatch`. The events cannot distinguish a wording change from an incorrect list.

## What Changes

- Give each frozen criterion a short, ordered identifier for the native second evaluation. Keep its original meaning available throughout the round.
- Preserve strict identity, negative decisions and private recovery state. Support pending corrections saved by previous Workers.
- Diagnose rejected lists without exposing any private criterion text. Keep the existing budget, evidence and retry boundaries.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `task-conversations` gains stable references for native rubric rechecks across tasks.

## Impact

Only the Worker grading adapter, its tests and verification documentation change. The existing Deep Agents rubric, task API, permissions, UI and database format remain in use.
