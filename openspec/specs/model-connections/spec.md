# model-connections Specification

## Purpose

Workspace model connections let several OpenAI-compatible services coexist and give Agent authors a choice of models.

## Requirements

### Requirement: Manage workspace model connections

The platform SHALL let workspace administrators configure named connections (base URL, model identifier, `context_window`, optional rates, optional server-side credential) and select one workspace default. All workspace members SHALL be able to view the Models page read-only, while creation and modification SHALL be restricted to administrators. Stored credentials MUST remain outside browser responses, logs and usage receipts.

#### Scenario: Configure two services concurrently

- **WHEN** an administrator saves Local Qwen and Hosted GLM with different endpoints and designates Local Qwen as default
- **THEN** both choices are available in the Agent editor and usable without restarting Workers.

#### Scenario: A member opens the configuration

- **WHEN** an ordinary non-administrator member opens the Models page in the web interface or attempts to create or modify a workspace connection through the API
- **THEN** the Models page displays the configured connections read-only without edit forms, add controls, or stored credentials, and direct `POST` or `PUT` mutation requests are rejected with HTTP 403 (`access_denied`).

#### Scenario: Upgrade an environment-configured workspace

- **WHEN** an existing deployment first starts the updated service with its configured endpoint, credential source and model
- **THEN** its inherited default and existing explicit model names remain usable at the original endpoint, and previously recorded calls retain their identities and usage.

### Requirement: Encrypt stored model API keys using Fernet

The server MUST encrypt every API key entered or replaced in the model connection editor with Fernet (AES-128-CBC and HMAC-SHA256) before persistence. PostgreSQL MUST store only the Fernet token (`BYTEA`) for that credential. The deployment MUST supply the same master key to the API and Workers outside PostgreSQL. The editor SHALL show a configured status when reopened. Responses, logs, conversation history and usage receipts MUST exclude both secret values.

#### Scenario: Use an encrypted credential from a replacement Worker

- **WHEN** an administrator saves a provider key and a replacement Worker uses that connection with the same deployment master key
- **THEN** the Worker can authenticate to the provider, and inspection of the credential record verifies a Fernet token that decrypts to the submitted key. The database contains neither the plaintext provider key nor the master key.

#### Scenario: Encryption is unavailable during a save

- **WHEN** an administrator submits a provider key while the API master key is missing or malformed
- **THEN** the save fails without persisting the submitted credential or replacing a previously usable key. The failure response and logs omit both secret values.

### Requirement: Manually price a model connection

Administrators SHALL be able to enter optional nonnegative USD prices per million ordinary input, cached input and output tokens. Saving a connection SHALL require no external pricing lookup. Blank means unknown and zero is a valid price.

#### Scenario: Edit an existing connection

- **WHEN** an administrator edits the connection name without changing rates
- **THEN** the rates remain available when reopening the form, and intentionally clearing a rate removes it from the new revision.

### Requirement: Configure an optional context window on a model connection

Administrators SHALL be able to configure an optional positive integer `context_window` (in tokens) on a workspace model connection, defaulting to 128,000 tokens when omitted. Updating or clearing `context_window` SHALL publish a new connection revision while preserving existing rates and stored credentials, and the Worker SHALL pass the bound revision's effective context window to automatic conversation summarization.

#### Scenario: Save and preserve a connection context window

- **WHEN** an administrator sets `context_window` to `64000` on a connection and later renames that connection without clearing `context_window`
- **THEN** `GET /api/models` reports `context_window: 64000` on both revisions, and active runs bound to that connection configure automatic summarization for a 64,000-token input window.

### Requirement: Share quota-exhaustion cooldowns across Workers and switch to fallback

The Worker SHALL distinguish account or quota exhaustion (`402` or quota-exhausted `429`) from transient rate-limit, timeout, and `5xx` errors. Confirmed quota exhaustion SHALL record a shared connection cooldown in PostgreSQL so all Workers skip futile calls to that revision during the cooldown, and runs with a configured healthy `fallback_model_connection` SHALL automatically fail over after primary cooldown or exhausted transient retries.

#### Scenario: Sibling Workers skip a quota-exhausted connection and use fallback

- **WHEN** Worker 1 receives an account credit or quota exhaustion response on primary connection A and records a cooldown, and Worker 2 subsequently executes a turn for an Agent configured with primary A and fallback B
- **THEN** Worker 2 skips calling primary A immediately (logging `model_cooldown`), fails over to fallback B (`model_fallback`), completes the turn, and prices usage under fallback B's rates.

#### Scenario: Fail fast when quota is exhausted without a fallback connection

- **WHEN** a connection revision is in an active quota cooldown and the executing Agent has no `fallback_model_connection` (or the fallback is also cooled down)
- **THEN** any Worker handling that run fails immediately with the quota reason code without issuing redundant provider retries.

### Requirement: Declare supported media inputs per model connection revision

Administrators SHALL be able to declare image and PDF input independently through an optional `input_media` selection on a model connection. Existing and new connections default to text only. Edits publish a revision and omitted settings retain their values. Each accepted run pins its connection revisions, and the Worker MUST verify target capability on every dispatch attempt, including fallback, summarization and resumed runs.

#### Scenario: Enable image input without enabling PDF

- **WHEN** an administrator enables only `image`, saves an unrelated edit without the field and later adds `pdf` while an image-only run is active
- **THEN** the active run retains image-only support across its remaining turns, the next accepted user message or rerun binds the updated revision, and ordinary members can view but cannot edit the setting.

#### Scenario: Avoid incompatible media dispatch

- **WHEN** a text-only connection encounters a media read, a provider rejects its declared format or fallback selects a connection without the required capability
- **THEN** known-incompatible endpoints receive no media. The Agent receives a safe limitation with the file reference and can request a text alternative. An explicit format rejection suppresses automatic resubmission of that payload and cannot produce a claim that the file was understood.
