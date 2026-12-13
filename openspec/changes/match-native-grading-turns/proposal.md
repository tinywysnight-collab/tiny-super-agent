# Proposal

## Why

A task with 27 effective main turns reached the previous 13-request recheck ceiling while substantial input remained. Giving each grading round the same request allowance as the completed main work lets the native grader inspect additional evidence when needed.

## What Changes

- For new drafts, count one grading request per effective main turn, with a minimum of four requests per round. Include the verdict in this total and remove the twelve-inspection cap.
- Preserve early verdicts, one verdict-only final slot, independent initial and second rounds, and all existing resource and access checks.
- Preserve the recorded limit on existing drafts and the four-request fallback for earlier drafts without a recorded limit.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `task-conversations` defines how each native grading round receives its frozen request limit.

## Impact

Only the Worker calculation, tests and operator documentation change. No API, schema, graph or dependency change is required. A longer inspection can consume additional time and input within the existing shared allowance.
