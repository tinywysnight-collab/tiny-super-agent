# Proposal

## Why

A single missed phrase after a valid follow-up can discard the value of all delivered observations. The grader also lacks a map of available positions when an answer omits citations.

## What Changes

- Supply a bounded, read-only directory from the existing authorized snapshot and let the native grader mix literal checks and precise receipt ranges in one tool.
- Allow one final native assessment after valid complementary searches even if some checks still miss. Require evidence for each answer section and a supported rubric verdict for a pass.
- Distinguish assessment with gaps from full retrieval in the execution log. Retain request limits, authority checks, metering and the existing single native correction.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `task-conversations` gains evidence navigation and bounded assessment of partial retrieval for any task.

## Impact

Worker verification middleware, localized execution log, documentation and tests. No new dependency, external tool, schema, task type or workflow setting. The delta explicitly updates the follow-up semantics of the pending native evidence and required-tool changes.
