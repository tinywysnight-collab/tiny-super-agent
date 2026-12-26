# Spec Delta

## MODIFIED Requirements

### Requirement: Roll out Agent versions gradually with sticky thread bucketing and rollback

Saving an Agent SHALL default to `100%` instant promotion (including promoting unchanged drafts), let administrators stage `0%` drafts without mutating live `display_name` or ramp `1..99%` canaries (`PUT /api/agents/{agent}/rollout`), roll back `stable_version` without version inflation, align attachment media checks across active canaries, and evaluate automatic error-spike pause using bound Agent execution runs only.

#### Scenario: Stage a 0% draft, ramp canary traffic sticky per thread, and roll back in one click

- **WHEN** an administrator edits an Agent from `v1` to `v2` (including a draft name change) as a `0%` candidate draft, creates new threads, saves `#edit/{id}` or `PUT /api/agents/{id}` with `100%` promotion without further field edits (or ramps `v2` to `50%` canary across new threads with attachments and sends follow-up turns), and switches `stable_version` back to `v1` (while an ordinary member attempts `PUT /api/agents/{agent}/rollout`)
- **THEN** at `0%` all new threads bind `v1` and keep `v1`'s live `display_name` and model bindings untouched, promoting the unchanged `v2` draft advances `stable_version` to `2` cleanly, at `50%` new threads deterministically split across `v1` and `v2` (keeping attachment preflight and submission consistent) and stay sticky per thread across subsequent turns, rolling back to `v1` restores `100%` `v1` traffic without creating a new version, and ordinary member rollout mutations return HTTP 403 (`access_denied`).

#### Scenario: Automatically pause canary traffic after a candidate failure spike

- **WHEN** an Agent has `stable_version = 1`, `candidate_version = 2`, `canary_bps = 5000`, and `auto_rollback = true`, unbound Automatic-routing `task_assign` or multi-Agent `stage_plan` Router runs execute alongside bound Agent runs, and incoming bound `v2` canary runs experience repeated terminal failures exceeding the failure-rate threshold while `v1` runs succeed
- **THEN** unbound `task_assign` failures and `stage_plan` Router completions do not skew `v2`'s rollout counters, bound `v2` error spikes automatically set `canary_bps = 0` and record `last_rollback_reason = "error_spike"` on `agent_rollouts`, subsequent new threads route `100%` to `v1`, and `#agent/{id}` displays the paused canary alert until an administrator adjusts or promotes a version.
