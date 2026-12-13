# Proposal

## Why

A long evaluation can spend its remaining context on tool results even when it has ample input budget and steps left. The main Agent also needs to distinguish current free context from cumulative usage after history is reduced or providers change.

## What Changes

- Share context estimates, remaining resources and progressive guidance across native task execution and grading for every task type.
- Keep changing guidance at the end of the current request only. Preserve cacheable prompts and avoid accumulating past notices.
- Reuse native conversation compaction and read-only file tools. Bound grading history by complete exchanges and reserve an opportunity for a structured verdict under pressure.
- Keep hard safety, budget and provenance checks. Record numerical diagnostics without storing prompts or private evidence.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `task-conversations` gains dynamic context and budget guidance for execution and verification.

## Impact

The Worker, model request records, operation guide and tests change. Existing Deep Agents and LangChain dependencies supply the execution and history primitives. No model, permission, workflow, Skill, schema or service changes are required.
