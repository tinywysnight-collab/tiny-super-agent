# Proposal

## Why

A recheck proposed 18 native file operations and ended at operation 17 before any ran. The fixed per-response ceiling blocked legitimate evidence inspection despite available model requests and input budget.

## What Changes

- Remove the fixed count from both the grading prompt and batch admission.
- Keep whole-batch validation, delivery checks, stage budgets and historical diagnostics.
- Exercise the existing recheck action on the interrupted assessment.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `task-conversations` allows native read-only file batches of any size that meet existing validation and resource rules.

## Impact

The Worker, operator guide and tests change. There are no new dependencies, settings, migrations or task-specific routes.
