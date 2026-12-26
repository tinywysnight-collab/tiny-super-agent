# Spec Delta

## ADDED Requirements

### Requirement: Roll out Agent versions gradually with sticky thread bucketing and rollback

Saving an Agent SHALL default to `100%` instant promotion while letting administrators save updates as a `0%` candidate draft or `1..99%` canary (`PUT /api/agents/{agent}/rollout`), roll back `stable_version` to any historical version without creating a new version, and toggle automatic error-spike pause. New threads and Channel tasks MUST bind sticky per thread, while existing threads keep their pinned version.

#### Scenario: Stage a 0% draft, ramp canary traffic sticky per thread, and roll back in one click

- **WHEN** an administrator edits an Agent from `v1` to `v2` as a `0%` candidate draft, creates new threads, then sets `v2` to `50%` canary across multiple new threads (and sends follow-up turns inside a `v1` thread and a `v2` thread), and finally switches `stable_version` back to `v1` (while an ordinary member attempts `PUT /api/agents/{agent}/rollout`)
- **THEN** at `0%` all new threads bind `v1` (with zero model-connection hijack from `v2`), at `50%` new threads deterministically split across `v1` and `v2` and remain permanently sticky to their bound version across all subsequent turns in each thread, rolling back to `v1` restores `100%` `v1` traffic immediately without creating `v3`, and ordinary member rollout mutations return HTTP 403 (`access_denied`).

#### Scenario: Automatically pause canary traffic after a candidate failure spike

- **WHEN** an Agent has `stable_version = 1`, `candidate_version = 2`, `canary_bps = 5000`, and `auto_rollback = true`, and incoming `v2` canary runs experience repeated terminal failures exceeding the failure-rate threshold while `v1` runs succeed
- **THEN** the platform automatically sets `canary_bps = 0` and records `last_rollback_reason = "error_spike"` on `agent_rollouts`, subsequent new threads route `100%` to `v1`, and `#agent/{id}` displays the paused canary alert until an administrator adjusts or promotes a version.
