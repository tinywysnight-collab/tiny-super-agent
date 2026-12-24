# Spec Delta

## ADDED Requirements

### Requirement: Upgrade model connection protocol metadata idempotently

`Store.initialize_schema()` SHALL detect and add `model_connection_revisions.protocol` (`openai`, `anthropic`, or `gemini`, defaulting to `openai`) idempotently on existing and fresh non-`public` PostgreSQL schemas without altering historical call receipts or in-flight `run_model_bindings`.

#### Scenario: Add protocol column to existing connection revisions without mutating active bindings

- **WHEN** `Store.initialize_schema()` runs twice against an upgraded workspace schema containing existing `model_connection_revisions`, historical `model_calls`, and an active Run pinned in `run_model_bindings`
- **THEN** both initialization passes complete idempotently, existing revisions resolve `protocol="openai"`, historical receipts remain intact, and the pinned Run retains its bound revision even after an administrator publishes a newer revision with a different `protocol`.
