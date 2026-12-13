# Proposal

## Why

Run `607f7af2d0034e2c8452d4336e4e01cf` completed collection and received a native revision request. The tool-free rewrite waited 150.789 seconds for a nonstreaming response and timed out before delivery. The original draft remained unverified despite available task time and input.

## What Changes

- Use the shared stream decoder, meaningful output deadlines and receipt accounting when the active model revises a draft.
- Preserve one logical revision and one fresh recheck. Permit the current Worker to make one additional metered transport attempt only after a first-output timeout or an unfinished private stream stall.
- Retain the original draft on failure, prohibit tool calls during revision and keep all admission checks and recovery restrictions.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `task-conversations` gains streaming delivery to the existing verification adapter and bounded recovery of a single tool-free revision.

## Impact

This changes the common native verification transport, shared timeout diagnostics, operational documentation and tests. No role, external tool, model, schema or dependency is added.
