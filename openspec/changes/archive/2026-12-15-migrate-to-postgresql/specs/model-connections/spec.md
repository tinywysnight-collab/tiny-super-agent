# model-connections Specification

## MODIFIED Requirements

### Requirement: Encrypt stored model API keys using Fernet

The server MUST encrypt every API key entered or replaced in the model connection editor with Fernet (AES-128-CBC and HMAC-SHA256) before persistence. PostgreSQL MUST store only the Fernet token (`BYTEA`) for that credential. The deployment MUST supply the same master key to the API and Workers outside PostgreSQL. The editor SHALL show a configured status when reopened. Responses, logs, conversation history and usage receipts MUST exclude both secret values.

#### Scenario: Use an encrypted credential from a replacement Worker

- **WHEN** an administrator saves a provider key and a replacement Worker uses that connection with the same deployment master key
- **THEN** the Worker can authenticate to the provider, and inspection of the credential record verifies a Fernet token that decrypts to the submitted key. The database contains neither the plaintext provider key nor the master key.

#### Scenario: Encryption is unavailable during a save

- **WHEN** an administrator submits a provider key while the API master key is missing or malformed
- **THEN** the save fails without persisting the submitted credential or replacing a previously usable key. The failure response and logs omit both secret values.

### Requirement: Share quota-exhaustion cooldowns across Workers and switch to fallback

The Worker SHALL distinguish account or quota exhaustion (`402` or quota-exhausted `429`) from transient rate-limit, timeout, and `5xx` errors. Confirmed quota exhaustion SHALL record a shared connection cooldown in PostgreSQL so all Workers skip futile calls to that revision during the cooldown, and runs with a configured healthy `fallback_model_connection` SHALL automatically fail over after primary cooldown or exhausted transient retries.

#### Scenario: Sibling Workers skip a quota-exhausted connection and use fallback

- **WHEN** Worker 1 receives an account credit or quota exhaustion response on primary connection A and records a cooldown, and Worker 2 subsequently executes a turn for an Agent configured with primary A and fallback B
- **THEN** Worker 2 skips calling primary A immediately (logging `model_cooldown`), fails over to fallback B (`model_fallback`), completes the turn, and prices usage under fallback B's rates.

#### Scenario: Fail fast when quota is exhausted without a fallback connection

- **WHEN** a connection revision is in an active quota cooldown and the executing Agent has no `fallback_model_connection` (or the fallback is also cooled down)
- **THEN** any Worker handling that run fails immediately with the quota reason code without issuing redundant provider retries.
