# Proposal

## Why

A fixed three-step inspection allowance gives the same depth to a short answer and a task with many dependent observations. A longer task can require additional follow-up reads before the native grader can reach a defensible verdict.

## What Changes

- Scale the available inspection steps to half of the completed main Agent turns, rounded down and bounded between three and twelve. Keep one additional request for the verdict.
- Freeze the allowance with the candidate. Carry it through recovery and correction, count actual sends and preserve early verdicts.
- Allow multiple batches of native file calls without the old fixed cumulative limit of sixteen. Keep existing authorization, proof of delivery, token limits and time checks.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `task-conversations` gains a task-dependent allowance for native evidence inspection.

## Impact

Worker model receipts, frozen candidate metadata, grader admission and prompts, tests and operating instructions. The existing Deep Agents rubric and read-only tools continue to serve all task types. No new service, model setting or database table is required.
