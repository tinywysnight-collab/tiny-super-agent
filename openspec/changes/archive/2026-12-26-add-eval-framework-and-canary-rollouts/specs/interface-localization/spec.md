# Spec Delta

## ADDED Requirements

### Requirement: Localize the evaluation workspace, trace harvesting, and Agent rollout controls

The `#evals` workspace view, Trace Explorer and thread "Save as Eval Case" controls, `#edit/{id}` release-mode selector, and `#agent/{id}` Version & Rollout panel SHALL render localized English and Simplified Chinese labels, status badges, `pass^k` metrics, and canary/rollback notices while preserving unsaved case drafts, A/B target selections, and rollout percentages across in-place language switches.

#### Scenario: Switch languages while authoring an evaluation case and adjusting Agent canary rollout

- **WHEN** an administrator opens `#evals`, edits an unsaved evaluation case prompt and rubric with selected A/B targets, opens `#agent/{id}` and `#edit/{id}` with an unsaved release-mode choice, and switches the workspace language between English and Simplified Chinese
- **THEN** navigation items, seed-pack headings, candidate inbox badges, `pass@k` / `pass^k` comparison headers, release-mode choices, and canary/rollback controls translate immediately in place while preserving the unsaved prompt, rubric, selected targets, and form inputs.
