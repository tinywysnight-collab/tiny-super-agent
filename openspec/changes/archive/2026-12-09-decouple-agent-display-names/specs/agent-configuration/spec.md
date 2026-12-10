# Agent display names

## ADDED Requirements

### Requirement: Edit an Agent's display name independently

The platform MUST let a user with permission to edit workspace Agents change their display names. The Agent ID remains stable throughout the Agent's lifetime. Changing only the name or saving the same name again preserves the execution version number, model, instructions and tool grants.

#### Scenario: Rename an Agent in an existing workspace

- **WHEN** at workspace upgrade time the latest configuration of Weather Assistant is v3, a task still uses v1, and the user subsequently renames the Agent to Travel Assistant
- **THEN** the Agent ID is the same before and after the upgrade, and the name shown before editing is the name from v3. After the rename, the list and detail views show Travel Assistant, the configuration stays at v3, and the existing task remains bound to v1.
- **AND** saving the name Travel Assistant again keeps the version at v3.

#### Scenario: Change the name and execution configuration together

- **WHEN** the user changes the name and edits the tools, model or instructions in the existing edit form
- **THEN** after a successful save, the current name and new configuration are visible together, with a single new execution version. If validation fails, both retain their previous values.

#### Scenario: Duplicate names and names that fail existing validation

- **WHEN** the user gives two Agents the same valid name and then tries to rename one to an empty name
- **THEN** each Agent with the same name keeps its own ID and configuration. Saving an empty name fails and leaves the target Agent's effective name and version unchanged.
