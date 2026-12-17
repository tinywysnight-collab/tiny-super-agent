## MODIFIED Requirements

### Requirement: Configure built-in engine tools separately from the business tool catalog

The platform MUST provide built-in capabilities according to the deployed engine's default configuration. The workspace tool catalog and Agent editor list only business tools that can be granted. The runtime provides the clarification capability. Agent definitions store only business tool selections. Versions do not need to include framework tool names.

#### Scenario: Inspect the configuration and the tools actually offered to the model

- **WHEN** the author selects only a published business tool, saves the definition, and inspects the tools this version actually offers to the model
- **THEN** the configuration page lists only business options from the platform, configured MCP servers and published wheels. The model receives the selected business tool (or lazy `/mcp-tools/<scope>/` discovery entries when eight or more MCP tools are selected), the platform's clarification tool and enabled default engine capabilities, including thread virtual file operations, task planning (`write_todos`), and subagent delegation (`task`). Both the model toolset and execution entry points exclude unauthorized business tools.
- **AND** execution can access only the current thread's virtual files and its own isolated read-only mounts under `/skills/<scope>/` and `/mcp-tools/<scope>/`. Files belonging to other Agents' scopes, other tasks, and directories on the host are outside its scope.

#### Scenario: Run a short task with the pilot engine configuration

- **WHEN** the user assigns a task that uses a configured tool and opens the task and Agent configuration pages
- **THEN** the task can plan steps (`write_todos`), use thread virtual files, execute authorized tools, or ask for clarification through `ask_user`. Shell execution and cross-task long-term memory remain disabled, and the interface adds no planning switch or panel.

#### Scenario: Grant built-in web search to a new version

- **WHEN** an administrator opens the Agent editor in English or Simplified Chinese without installing plugins or connecting an MCP server
- **THEN** Web search appears once with a localized label and description and is unselected by default.
- **WHEN** the administrator enables it and starts a new conversation
- **THEN** the selected version may use the read-only tool. A previous ungranted thread cannot use it. A wheel cannot replace that built-in tool under the same ID.
