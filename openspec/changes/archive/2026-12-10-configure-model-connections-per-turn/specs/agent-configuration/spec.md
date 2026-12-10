## MODIFIED Requirements

### Requirement: Create an executable Agent definition in the web interface

The platform MUST provide a general-purpose Agent with no business tools selected and let users create a named Agent in the web interface, save instructions, select tools from the available catalog, and select a named workspace model connection or inherit the workspace default.

#### Scenario: Create a GitHub assistant in the web interface

- **WHEN** the user creates an Agent named “Repository Reader”, enters “Explain how to start the project using its README” as the instructions, and selects an available GitHub MCP read tool
- **THEN** the definition appears in the Agent list. Its detail page shows the version and effective configuration and lets the user start a conversation without writing or uploading code.

#### Scenario: Edit the configuration while a task awaits input

- **WHEN** the user saves a new Agent version while an existing thread is waiting for a reply
- **THEN** the next member reply uses the Agent’s current effective model connection and the thread’s original execution version for its instructions, skills, delegates and tools. A new task can use the updated version.
