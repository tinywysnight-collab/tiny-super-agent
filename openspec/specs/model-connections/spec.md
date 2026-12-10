# model-connections Specification

## Purpose

Workspace model connections let several OpenAI-compatible services coexist and give Agent authors a choice of models.

## Requirements

### Requirement: Manage workspace model connections

The platform SHALL let the workspace administrator configure named connections with a base URL, model identifier and optional server-side credential and choose one workspace default. Members who may configure Agents SHALL be able to select workspace connections by name. Stored credentials MUST remain outside browser responses, logs and usage receipts.

#### Scenario: Configure two services concurrently

- **WHEN** an administrator saves Local Qwen and Hosted GLM with different endpoints and designates Local Qwen as default
- **THEN** both choices are available in the Agent editor and usable without restarting Workers.

#### Scenario: A member opens the configuration

- **WHEN** a regular Agent author lists the choices and attempts to modify a workspace connection through the API
- **THEN** the author can select an existing connection, receives no stored credential and the modification is rejected.

#### Scenario: Upgrade an environment-configured workspace

- **WHEN** an existing deployment first starts the updated service with its configured endpoint, credential source and model
- **THEN** its inherited default and existing explicit model names remain usable at the original endpoint, and previously recorded calls retain their identities and usage.

### Requirement: Encrypt stored model API keys using Fernet

The server MUST encrypt every API key entered or replaced in the model connection editor with Fernet (AES-128-CBC and HMAC-SHA256) before persistence. SQLite MUST store only the Fernet token for that credential. The deployment MUST supply the same master key to the API and Workers outside SQLite. The editor SHALL show a configured status when reopened. Responses, logs, conversation history and usage receipts MUST exclude both secret values.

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
