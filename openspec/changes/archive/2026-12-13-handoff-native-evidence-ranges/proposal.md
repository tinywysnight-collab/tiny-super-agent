# Proposal

## Why

A native Agent can read a relevant passage and still force the grader to find it again when the answer has no receipt citations. Run `607f7af2d0034e2c8452d4336e4e01cf` supplied no exact citations and the grader made 60 local file calls across eight inspection requests. Reusing authorized positions can avoid redundant searches while preserving independent checks.

## What Changes

- Prefer precise, optional source references in answers that allow them. Preserve exact output contracts.
- Carry a small set of already observed receipt ranges with the frozen draft. Use native rubric message preparation to supply original passages when the full evidence is too large and the answer lacks explicit citations.
- Keep native read-only inspection and counterevidence available. Recheck permissions and meter the whole request. Report the count of supplied passages independently of authored citations.
- Test ordinary tasks, recovery, disclosure boundaries and an equivalent live task. Performance is measured separately from correctness.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `task-conversations` gains bounded evidence transfer from collection to native verification.

## Impact

The generic Worker, native verification adapter, execution log, tests and documentation change. No new model, provider call, tool, public task field, schema, role or dependency is required.
