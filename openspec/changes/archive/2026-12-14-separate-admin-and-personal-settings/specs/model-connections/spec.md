# model-connections Specification

## MODIFIED Requirements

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
