## Why

A Worker stalled after two transcript reads and one saved-evidence read in the same model turn. Both transcript reads produced receipts, yet the third call waited for a predecessor signal that could no longer arrive. The model had answered all 15 requests.

## What Changes

- Give every call in a parent tool batch one ordering slot, including reads handled directly by middleware.
- Keep independent reads concurrent and preserve declaration order for receipts. Release waiting siblings when an earlier handler finishes, raises, or is cancelled.
- Replay the observed three-call sequence through the Worker with controlled model responses.

## Capabilities

### Modified Capabilities

- `task-conversations`: A run can advance from a mixed batch of transcript and saved-evidence reads to its next model turn.

## Impact

Affects the shared Python Worker middleware and its regression tests. The fix uses the existing receipt records and tool-call IDs.
