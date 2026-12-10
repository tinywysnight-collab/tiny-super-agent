## ADDED Requirements

### Requirement: Save any subset of the available tool catalog

The platform MUST accept any selection of available tools when creating or editing an Agent, without imposing a fixed tool count limit.

#### Scenario: Create with more than sixteen tools

- **WHEN** a user creates an Agent with all 46 available tools selected
- **THEN** reopening the definition shows all 46 selected tools.

#### Scenario: Edit a large selection

- **WHEN** a user edits that Agent and saves 17 of the 46 tools
- **THEN** the new version contains exactly the 17 selected tools.
