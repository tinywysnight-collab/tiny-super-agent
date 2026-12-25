# Spec Delta

## ADDED Requirements

### Requirement: Triage non-actionable GitHub mention acknowledgements before queueing Agent runs

When a watched GitHub Pull Request or Issue comment mentions the Channel trigger handle and a workspace default `kind="decision"` connection is active, inbound polling SHALL classify whether the comment is an actionable request or a non-actionable polite acknowledgement so trivial thank-you replies do not spawn billable Agent runs.

#### Scenario: Ignore high-confidence polite acknowledgement mentions while dispatching actionable requests

- **WHEN** a mapped repository collaborator posts a short `@agent thanks, LGTM!` comment on an existing PR thread in a workspace with an active decision connection, followed by `@agent please re-check the SQL lock order`
- **THEN** the Channel records an `ignored_non_actionable` event key in `channel_events` for the high-confidence (`>= 0.85`) polite acknowledgement without creating a Run, and dispatches a Run normally for the actionable follow-up (and for all mentions whenever no decision connection is configured or confidence is below threshold).
