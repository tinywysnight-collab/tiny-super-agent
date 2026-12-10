## MODIFIED Requirements

### Requirement: Create an executable Agent definition in the web interface

The platform MUST provide a general-purpose Agent with no business tools selected and let users create a named Agent in the web interface, save instructions, select tools from the available catalog, and choose a model or inherit the workspace default.

#### Scenario: Create a GitHub assistant in the web interface

- **WHEN** the user creates an Agent named “Repository Reader”, enters “Explain how to start the project using its README” as the instructions, and selects an available GitHub MCP read tool
- **THEN** the definition appears in the Agent list. Its detail page shows the version and effective configuration and lets the user start a conversation without writing or uploading code.

#### Scenario: Edit the configuration while a task awaits input

- **WHEN** the user saves a new Agent version while an existing thread is waiting for a reply
- **THEN** the resumed thread uses its original version. A new task can use the updated version.

### Requirement: Configure built-in engine tools separately from the business tool catalog

The platform MUST provide built-in capabilities according to the deployed engine's default configuration. The workspace tool catalog and Agent editor list only business tools that can be granted. The runtime provides the clarification capability. Agent definitions store only business tool selections. Versions do not need to include framework tool names.

#### Scenario: Inspect the configuration and the tools actually offered to the model

- **WHEN** the author selects only a published business tool, saves the definition, and inspects the tools this version actually offers to the model in the pilot
- **THEN** the configuration page lists only business options from configured MCP servers and published wheels. The model receives the selected business tool, the platform's clarification tool and enabled default engine capabilities, including thread file operations and subagent delegation in this configuration. Both the model toolset and execution entry points exclude unauthorized business tools.
- **AND** the pilot can access only the current thread's virtual files. Files belonging to other tasks and directories on the host are outside its scope.

#### Scenario: Run a short task with the pilot engine configuration

- **WHEN** the user assigns a task that uses a configured tool and opens the task and Agent configuration pages
- **THEN** the task can execute directly or ask for clarification. The configuration leaves the task-planning tool, shell execution and cross-task long-term memory disabled. The interface adds no planning switch or panel.

## ADDED Requirements

### Requirement: Authorize supported business tools and retain execution evidence

Execution MUST check each business tool call against the executing task's bound Agent version. Built-in general-purpose subagents inherit the caller's tool scope. Delegated workspace Agents use their own version, model and tools and own their child receipts. The parent gains no tool grants. Execution SHALL expose only currently supported business tools. Recorded historical evidence remains attributable to its original run.

#### Scenario: Retired demo tools are unavailable

- **WHEN** an author inspects the catalog or submits a configuration using either retired demo identifier
- **THEN** both identifiers are absent from the catalog and the API rejects a new grant for either one.

#### Scenario: Upgrade a workspace with old grants

- **WHEN** a workspace contains Agent versions that previously granted the pilot tools alongside a configured integration
- **THEN** upgrade removes the retired grants, retains the configured integration and historical receipts, and leaves accounts and conversations intact.

#### Scenario: Old and new versions use the same time-zone wheel

- **WHEN** the version bound to an existing thread has no business tools, a new version adds the published time-zone tool, and both versions receive the same time-zone conversion request
- **THEN** the new version uses the existing wheel to convert 2026-01-12 09:00 in Asia/Shanghai to 2026-01-11 20:00 in America/New_York and returns an actual receipt. Neither the old version nor its built-in general-purpose subagent may execute the tool. The plugin's execution count increases by one.

#### Scenario: Child executes with its own version and authorized resource

- **WHEN** a parent with no business tools delegates a user-specified repository to a GitHub Agent and a second assignment to another configured Agent, and the GitHub Agent is edited before its child run starts
- **THEN** each child uses the Agent ID, execution version and effective model bound at dispatch. Only the GitHub child can read the specified repository and the other child can call only its authorized tools.
- **AND** a different repository introduced only by model-generated assignment text is refused or clarified before external access. Renaming an Agent keeps the same child association.
- **AND** the parent's published README finding is supported by the recorded text, including its read scope. If the child proposes an installation command absent from the receipt, the final answer gives the documented steps or reports their absence with the source.

## REMOVED Requirements

### Requirement: Select README evidence for its part of a follow-up

**Reason** The corresponding demonstration tool has been retired from the deployed business catalog.

**Migration** Use a separately configured provider for future requests. Existing receipts can still be viewed.

### Requirement: Count a forecast once per resolved location in a run

**Reason** The corresponding demonstration tool has been retired from the deployed business catalog.

**Migration** Use a separately configured provider for future requests. Existing receipts can still be viewed.

### Requirement: Recover README source decisions and deliver verified partial results

**Reason** The corresponding demonstration tool has been retired from the deployed business catalog.

**Migration** Use a separately configured provider for future requests. Existing receipts can still be viewed.

### Requirement: Tool authorization and results backed by tool calls

**Reason** The pilot requirement couples general grant enforcement with the retired tool scenarios.

**Migration** The replacement requirement retains version-bound grants, delegated scopes and recorded evidence for supported tools.
