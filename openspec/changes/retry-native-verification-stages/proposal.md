# Proposal

## Why

A complete answer can remain unverified when its initial grade, correction or recheck fails. A new user turn repeats expensive work and may repeat actions. The accepted graph checkpoint does not contain the independently invoked rubric's private state.

## What Changes

- Let the initiating member request a separately metered continuation from a recoverable initial grade, revision or recheck failure in the latest answer.
- Preserve completed work, authorized evidence and the native iteration boundary. Retain only the private state needed to restart the affected stage.
- Show one localized, stage-specific button with cost information and link each attempt in the existing execution log. Keep the original answer and attempt history.
- Keep earlier tasks without recovery state readable. Main graph and workflow node restarts remain outside this change.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `task-conversations` gains authorized manual stage recovery in the native verification path.

## Impact

The existing Worker, rubric, task store, API and thread UI are affected. No new provider, dependency, tool, task-specific graph or automatic retry is needed.
