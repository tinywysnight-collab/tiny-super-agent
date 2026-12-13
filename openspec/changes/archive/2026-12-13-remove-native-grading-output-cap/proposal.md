# Proposal

## Why

A live initial grade ended after 2,048 reported output tokens with eleven grading requests still available. The platform was applying its context reservation as a fixed completion limit on every inspection, verdict and correction.

## What Changes

- Omit the platform's per-request output cap from native grading and revision, including retries and rechecks.
- Keep the local context reservation, cumulative input and shared balances, deadlines and stage counts. Put known dynamic constraints in the transient request tail.
- Distinguish provider truncation from a known output ceiling. Keep authorized drafts and report only available, validated usage.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `task-conversations` controls native verification admission, model guidance and safe delivery after truncation.

## Impact

The Worker and its tests change. The provider may still apply defaults. Longer outputs can increase time and price. No new provider setting, shared output quota, additional retry or storage migration is introduced.
