# model-connections Specification

## ADDED Requirements

### Requirement: Configure an optional context window on a model connection

Administrators SHALL be able to configure an optional positive integer `context_window` (in tokens) on a workspace model connection, defaulting to 128,000 tokens when omitted. Updating or clearing `context_window` SHALL publish a new connection revision while preserving existing rates and stored credentials, and the Worker SHALL pass the bound revision's effective context window to automatic conversation summarization.

#### Scenario: Save and preserve a connection context window

- **WHEN** an administrator sets `context_window` to `64000` on a connection and later renames that connection without clearing `context_window`
- **THEN** `GET /api/models` reports `context_window: 64000` on both revisions, and active runs bound to that connection configure automatic summarization for a 64,000-token input window.

### Requirement: Share quota-exhaustion cooldowns across Workers and switch to fallback

The Worker SHALL distinguish account or quota exhaustion (`402` or quota-exhausted `429`) from transient rate-limit, timeout, and `5xx` errors. Confirmed quota exhaustion SHALL record a shared connection cooldown in SQLite so all Workers skip futile calls to that revision during the cooldown, and runs with a configured healthy `fallback_model_connection` SHALL automatically fail over after primary cooldown or exhausted transient retries.

#### Scenario: Sibling Workers skip a quota-exhausted connection and use fallback

- **WHEN** Worker 1 receives an account credit or quota exhaustion response on primary connection A and records a cooldown, and Worker 2 subsequently executes a turn for an Agent configured with primary A and fallback B
- **THEN** Worker 2 skips calling primary A immediately (logging `model_cooldown`), fails over to fallback B (`model_fallback`), completes the turn, and prices usage under fallback B's rates.

#### Scenario: Fail fast when quota is exhausted without a fallback connection

- **WHEN** a connection revision is in an active quota cooldown and the executing Agent has no `fallback_model_connection` (or the fallback is also cooled down)
- **THEN** any Worker handling that run fails immediately with the quota reason code without issuing redundant provider retries.
