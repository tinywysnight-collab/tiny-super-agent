# Spec Delta

## MODIFIED Requirements

### Requirement: Localize the evaluation workspace, trace harvesting, and Agent rollout controls

The `#evals` view, Trace Explorer and thread "Save as Eval Case" controls, `#edit/{id}` release-mode selector, and `#agent/{id}` Version & Rollout panel SHALL render localized English and Simplified Chinese labels, `pass^k` metrics, canary/rollback notices, and rollout validation errors while preserving `seed_files`, `recorded_tools`, extra assertions, unsaved drafts, and CJK IME composition buffers across refreshes and language switches.

#### Scenario: Switch languages while authoring an evaluation case and adjusting Agent canary rollout

- **WHEN** an administrator opens `#evals`, edits an existing seeded or harvested case without losing `seed_files`, `recorded_tools`, or extra assertions (including during live WebSocket refreshes and CJK IME composition), views an A/B report, opens `#edit/{id}` on a staged `0%` draft to promote it, and switches the workspace language between English and Simplified Chinese
- **THEN** navigation items, seed-pack headings, candidate inbox badges, `pass@k` / `pass^k` comparison headers, release-mode choices, canary/rollback controls, and rollout validation notices translate immediately in place while preserving `seed_files`, `recorded_tools`, extra assertions, active draft promotion controls, and unsaved form or IME inputs.
