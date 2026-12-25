# Spec Delta

## ADDED Requirements

### Requirement: Adjudicate ambiguous Watchdog no-progress windows with semantic choice decisions

When an invocation triggers a `no_progress` Watchdog `nudge` or `wrap_up` candidate and a workspace default `kind="decision"` connection is active, Watchdog supervision SHALL adjudicate sanitized turn summaries (`making_progress`, `semantic_loop`, or `blocked`) so productive multi-step research is not interrupted by false-positive nudges.

#### Scenario: Suppress a false-positive no-progress nudge during productive investigation

- **WHEN** an Agent executes consecutive read-only investigative turns that cross the syntactic `no_progress` window while a workspace decision connection classifies the sanitized trajectory as `making_progress` with high confidence (`>= 0.70`)
- **THEN** Watchdog records an `observed` semantic verdict (`agentos.watchdog.decision_verdict = "making_progress"`), resets the `no_progress` streak without injecting a disruptive prompt nudge, and still enforces `nudge`/`wrap_up` immediately when classified as `semantic_loop` or `blocked` (never overriding hard `repeat_error` or budget limits).
