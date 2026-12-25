# Spec Delta

## ADDED Requirements

### Requirement: Preserve streaming redaction across whitespace overflows and scrub DSN secrets

Lookahead stream redaction SHALL preserve separator and opening-quote tracking when whitespace padding between a sensitive key and its quoted value exceeds the holdback buffer, and both static and streaming redaction SHALL scrub PostgreSQL DSN passwords, model key-file secrets, `Proxy-Authorization` headers, and URL userinfo credentials across nested JSON structures up to depth 12.

#### Scenario: Redact secrets after long whitespace holdback overflow and inside database URIs

- **WHEN** a model or tool stream emits `"access_token":` followed by more than 512 spaces before `"secret-value"`, or diagnostic payloads contain a configured `postgresql://user:pass@host/db` DSN, `AGENTOS_MODEL_KEY_FILE` credential, `Proxy-Authorization` header, or deeply nested JSON token
- **THEN** zero secret substrings appear in live WebSocket frames, persisted trace attributes/payloads, or OTLP JSONL exports while surrounding JSON structure and CJK text remain intact.
