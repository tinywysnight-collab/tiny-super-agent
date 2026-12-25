# Spec Delta

## ADDED Requirements

### Requirement: Rotate master encryption keys and block unapproved internal model endpoints

The platform SHALL accept a comma-separated keyring in `AGENTOS_CREDENTIAL_KEY` where the primary key encrypts new secrets and trailing keys decrypt historical secrets during rotation, and SHALL validate non-loopback HTTPS model endpoints against public IP addressing at save and connection time unless the host is explicitly allowlisted in `AGENTOS_MODEL_ALLOWED_HOSTS`, while preserving explicit loopback endpoints for local and trial relays.

#### Scenario: Decrypt prior credentials after master key rotation and block private HTTPS SSRF

- **WHEN** an operator prepends a fresh Fernet key ahead of the previous key in `AGENTOS_CREDENTIAL_KEY` and an administrator saves a new connection or attempts to save or invoke an `https://` model endpoint targeting a private, link-local, or internal cluster address not listed in `AGENTOS_MODEL_ALLOWED_HOSTS` (while a loopback `http://127.0.0.1` local relay remains configured)
- **THEN** existing encrypted connections decrypt seamlessly under the secondary key while newly saved secrets encrypt under the primary key, unapproved private or internal `https://` endpoints are rejected without leaking credentials or inheriting ambient proxy variables, and explicit loopback connections continue to operate.
