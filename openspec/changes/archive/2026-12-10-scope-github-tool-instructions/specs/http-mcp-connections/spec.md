## ADDED Requirements

### Requirement: Scope discovered MCP guidance to its server

The workspace SHALL retain optional server usage instructions from successful MCP discovery alongside the tool catalog. Model-facing guidance SHALL identify its server and apply only to that server's tools selected for the executing Agent. Servers that omit instructions SHALL remain usable through their selected tool descriptions and schemas.

#### Scenario: Isolate guidance across servers and selections

- **WHEN** two registered servers provide different conventions and an Agent has selected a tool from just one
- **THEN** the model receives the selected tool definition and its server's convention, with no guidance from the unselected server
- **AND** an Agent with tools from both receives each convention scoped to its originating tools.

#### Scenario: Refresh or remove optional guidance

- **WHEN** a successful discovery refresh changes a server's instructions and a subsequent refresh omits them
- **THEN** a new run after each refresh uses the updated or absent guidance respectively, and the selected tool remains callable through its own definition.
