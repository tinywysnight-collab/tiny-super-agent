# Proposal

## Why

An access token can expire during a model call even though the original grant remains renewable. A separate problem occurs when the model proposes an unavailable tool and never learns that the entire batch was rejected.

## What Changes

- Renew eligible evidence access during native execution without accepting changed or revoked grants.
- Let the model replace an invalid, unexecuted collection proposal once within the current limits.
- Allow an owner-requested initial assessment recovery from an exact native checkpoint after an expiry failure erased the retry record.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `http-mcp-connections` handles renewal of the same personal authorization.
- `task-conversations` handles corrective decisions for rejected tool proposals.

## Impact

The Worker, OAuth refresh path, session identity, tests and operator guide change. No new orchestration engine, review-specific feature or extra budget is required.
