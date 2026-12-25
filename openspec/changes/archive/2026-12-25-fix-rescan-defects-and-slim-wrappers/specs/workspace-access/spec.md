# Spec Delta

## MODIFIED Requirements

### Requirement: Enforce cross-replica login throttling, strict proxy trust, and browser security headers

In HTTPS and deployed modes the API SHALL reject wildcard `*` and `/0` entries in `FORWARDED_ALLOW_IPS`, persist wall-clock UTC timestamps in PostgreSQL per-client and per-(client, account) login throttles without global unauthenticated account lockout DoS, and emit `Content-Security-Policy` (`connect-src 'self'; frame-ancestors 'none'`), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, and HTTPS `Strict-Transport-Security`.

#### Scenario: Coordinate account lockouts across API instances and emit framing protections

- **WHEN** an attacker distributes repeated invalid password attempts from a client address across API replicas on nodes with different OS uptimes, rotates failures across unrelated source IPs while `owner` signs in from a clean IP, sends spoofed `X-Forwarded-For` headers under `FORWARDED_ALLOW_IPS="*"`, or loads `/` over HTTPS
- **THEN** wildcard proxy trust is ignored at both Uvicorn and API layers, cross-replica PostgreSQL throttles evaluate UTC wall-clock windows accurately regardless of node boot uptime, clean IPs signing in as `owner` are not locked out by third-party IPs, and HTTPS responses include `Strict-Transport-Security` alongside tightened CSP (`connect-src 'self'`), `X-Frame-Options: DENY`, and `nosniff`.
