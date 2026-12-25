# Spec Delta

## ADDED Requirements

### Requirement: Enforce cross-replica login throttling, strict proxy trust, and browser security headers

In deployed mode the API SHALL ignore wildcard `*` entries in `FORWARDED_ALLOW_IPS`, coordinate per-account failed sign-in throttling across API replicas in PostgreSQL in addition to per-process rate limits, and attach `Content-Security-Policy` (`frame-ancestors 'none'`), `X-Frame-Options: DENY`, and `X-Content-Type-Options: nosniff` headers to browser responses.

#### Scenario: Coordinate account lockouts across API instances and emit framing protections

- **WHEN** an attacker distributes repeated invalid password attempts for the same username across multiple API replicas or sends spoofed `X-Forwarded-For` headers in deployed mode with `FORWARDED_ALLOW_IPS="*"`, or a browser loads `/`
- **THEN** wildcard proxy trust is ignored so the real connecting address is throttled, excess account failures across replicas return HTTP 429 (`login_rate_limited`) with `Retry-After` before running password verification, and `/` returns anti-framing CSP and `nosniff` security headers with all view titles HTML-escaped.
