# workspace-access Specification Delta

## ADDED Requirements

### Requirement: Bound sign-in verification concurrency and rate-limit failed logins

The API SHALL bound concurrent password-hashing verifications on `POST /api/login` so burst requests cannot exhaust server memory, and SHALL enforce sliding-window rate limits per client address and username on repeated failed sign-in attempts, rejecting throttled requests with HTTP 429 (`login_rate_limited`) and a `Retry-After` header before running password verification.

#### Scenario: Throttle repeated failed sign-in bursts without exhausting API memory

- **WHEN** an unauthenticated client submits repeated invalid password attempts for an existing or nonexistent username within a one-minute window or floods `POST /api/login` with concurrent requests exceeding the verification concurrency bound
- **THEN** initial invalid attempts return HTTP 401 without revealing whether the account exists, excess failed or burst requests return HTTP 429 (`login_rate_limited`) with a positive `Retry-After` header before allocating `scrypt` memory, and an authorized account from an unthrottled client continues to sign in normally once verification capacity is free.
