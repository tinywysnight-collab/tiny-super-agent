# Proposal

## Why

The third review identified two ways a failed attempt still prevents progress. A process can repeatedly lose its lease on one run, and a thread can retain an interrupt that its members can no longer answer.

## What Changes

- Bound lease recovery for a single run and let the Worker continue polling after transient SQLite contention.
- Allow a member to continue on the original thread after a checkpoint-answer mismatch, including a mismatch recorded before upgrade. Keep the failure visible in the execution log.

## Capabilities

### Modified Capabilities

- `task-conversations` gains observable queue and thread recovery guarantees.

## Impact

Worker polling, the SQLite queue, and checkpoint recovery are affected. This follow-up covers B1 and N5 in the third review. Its scope complements `fix-worker-and-tool-followups`.
