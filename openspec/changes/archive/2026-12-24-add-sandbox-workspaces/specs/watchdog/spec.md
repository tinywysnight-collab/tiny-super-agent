# Spec Delta

## ADDED Requirements

### Requirement: Separate sandbox Run precedence from project protection

Before a model call, Watchdog SHALL consider sandbox effects only for the current origin Run. It MUST preserve existing lease, budget, consent and ordinary pending-write precedence. Cross-Run exclusion belongs to the project operation gate. Path checks MUST preserve specific errors for the caller's authorized project route.

#### Scenario: Continue a different turn during project quarantine
- **WHEN** an active Run has its own sandbox write in flight and that outcome later becomes unknown
- **THEN** Watchdog defers intervention during the write and the originating Run fails with `tool_outcome_unknown` on uncertainty. It cannot replay the effect.
- **WHEN** a peer, its helper or the same Agent under a fresh origin requests discovery or authorized private and shared files
- **THEN** the model and non-project tools remain available. Project operations fail at the project fence. An independent project continues normally.

#### Scenario: Preserve an assigned route through path preflight
- **WHEN** the caller lists, reads, searches or globs its valid assigned prefix or a descendant during quarantine, temporary disablement or volume loss
- **THEN** path preflight preserves the project-specific result without `path_correction` or a repository suggestion in active and observe modes. A separate genuinely unmounted repository still follows the existing scope rules.
