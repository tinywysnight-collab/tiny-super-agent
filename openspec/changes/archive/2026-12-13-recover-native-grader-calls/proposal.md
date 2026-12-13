# Proposal

## Why

The native Grader can end with a single `invalid_search` result and no inspections. The execution log cannot distinguish a missing action from a bad argument or a forbidden operation. A correctable mistake can consume an entire evaluation despite unused steps.

## What Changes

- Classify rejected Grader calls with bounded, localized diagnostics, including a batch count and a one-based position when applicable.
- Give the native Grader one opportunity per round to correct a recoverable call within its existing request allowance. Preserve trusted history without replaying rejected output.
- Keep rejected batches atomic, preserve source checks and block invalid verdict-only actions. Continue to count each physical send and restore consumed attempts after replacement.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `task-conversations` gains safe Grader diagnostics and metered self-correction for any native task.

## Impact

This affects the native rubric adapter, inspection validation, existing execution events, workspace translations, operation guide and tests. It reuses the installed agent middleware and existing storage. No new model, schema, dependency, role configuration or business tool is needed.
