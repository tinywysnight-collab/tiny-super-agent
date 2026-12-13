# Proposal

## Why

Frozen observations can contain escaped structured text, while the native agent works with decoded content. One broad literal can exhaust the batch before precise checks are evaluated, and missing required MCP inputs can turn a repairable model mistake into a failed external receipt.

## What Changes

- Validate required MCP arguments before external execution and return actionable, safe feedback to the model.
- Reuse evidence rendering for authorized search and source references. Keep the original snapshot for audit and revalidation.
- Prefer exact authorized citations where the output format allows. Merge overlapping excerpts from the same source segment and keep their check associations. Preserve other successful checks when a query is too broad.
- Preserve partial matches and allow the native grader one targeted follow-up only after partial success. Reserve a third physical request exclusively for a verdict after successful recovery. Otherwise keep the two-request ceiling.
- Expose bounded diagnostics and localized status without persisting search terms or excerpts.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `http-mcp-connections` adds preflight of model-provided required inputs.
- `task-conversations` adds source-grounded retrieval, conditional recovery and safe diagnostics within the native rubric.

## Impact

The Worker, evidence view, localized execution log, tests and operating documentation change. The conditional exception supersedes the unconditional two-request ceiling and one-search rule in the active verification changes for the partial-match case only. No new planner, search service, grading model, external permission or domain-specific branch is required.
