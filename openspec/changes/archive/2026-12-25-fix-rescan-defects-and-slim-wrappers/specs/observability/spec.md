# Spec Delta

## MODIFIED Requirements

### Requirement: Preserve streaming redaction across whitespace overflows and scrub DSN secrets

Lookahead stream redaction SHALL hold back split URL userinfo credentials across chunk boundaries, preserve quote and newline tracking when whitespace padding exceeds 512 bytes (including escaped JSON quotes), and scrub comma-separated `AGENTOS_CREDENTIAL_KEY` rings, libpq/URI PostgreSQL passwords, model key-file secrets, and `Proxy-Authorization` headers up to JSON depth 12.

#### Scenario: Redact secrets after long whitespace holdback overflow and inside database URIs

- **WHEN** a stream emits `"access_token":` or `\"access_token\":` followed by over 512 spaces and a newline before its secret value, splits `postgresql://user:secret@host/db` mid-password across chunks, or logs text containing any key from a comma-separated `AGENTOS_CREDENTIAL_KEY` ring or default model key file
- **THEN** zero secret substrings appear in live WebSocket frames, persisted trace attributes/payloads, or OTLP JSONL exports while surrounding JSON structure and CJK text remain intact.
