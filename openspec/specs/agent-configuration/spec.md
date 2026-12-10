# agent-configuration Specification

## Purpose

The same general-purpose Agent capabilities let users create assistants for different purposes. The instructions, tools and model selected by the user determine how each version works. Execution records show which tools and sources produced a result.

## Requirements

### Requirement: Create an executable Agent definition in the web interface

The platform MUST provide a general-purpose Agent with weather lookup enabled and let users create a named Agent in the web interface, save instructions, select tools from the available catalog, and choose a model or inherit the workspace default.

#### Scenario: Create a GitHub assistant in the web interface

- **WHEN** the user creates an Agent named “Repository Reader”, enters “Explain how to start the project using its README” as the instructions, and selects only the GitHub read tool
- **THEN** the definition appears in the Agent list. Its detail page shows the version and effective configuration and lets the user start a conversation without writing or uploading code.

#### Scenario: Edit the configuration while a task awaits input

- **WHEN** the user saves a new Agent version while an existing thread is waiting for a reply
- **THEN** the resumed thread uses its original version. A new task can use the updated version.

### Requirement: Tool authorization and results backed by tool calls

Execution MUST check each business tool call against the executing task's bound Agent version. Built-in general-purpose subagents inherit the caller's tool scope. Delegated workspace Agents use their own version, model and tools and own their child receipts. The parent gains no tool grants. Weather requires a real query for the specified city. The built-in GitHub README tool reads only the specified public repository and its assistant must cite the README.

#### Scenario: Weather lookup and tool-call evidence

- **WHEN** the user supplies a city and requests its current weather
- **THEN** the Agent returns the city, weather and applicable time from the actual tool response. The thread shows the tool name and execution result.
- **AND** the user can look up the weather directly by entering the Simplified Chinese name for Shanghai. A repeated request for the same successfully resolved city within the same run reuses the result, with a single actual lookup and one tool receipt. Different cities are queried separately. A request for an update on a later turn triggers a fresh lookup.

#### Scenario: Answer from a public README

- **WHEN** the user supplies a public repository with startup instructions and asks how to run it
- **THEN** the assistant reads the complete README body returned by GitHub. Its answer includes the documented steps and a source link, including steps found at the end of the document. The tool record identifies the repository read. If the receipt contains only an excerpt, both the answer and any later follow-up about that receipt limit their conclusions to the recorded text.

#### Scenario: The model requests a repository the user did not specify

- **WHEN** the user explicitly specifies the target repository and the model requests a different repository
- **THEN** the Worker checks the normalized repository identifier before contacting GitHub and rejects a mismatched read or asks the user to clarify. An explicitly supplied shorthand such as `docs/example` or `sample/project.md` is equivalent to the GitHub URL of the same repository. A follow-up about a file path in that repository retains the original repository target.

#### Scenario: Distinguish a file in the bound repository from a new repository shorthand

- **WHEN** in a thread bound to `pallets/flask`, the user explains that `docs/guide.md` is a file in the original repository
- **THEN** the GitHub read on this turn stays within the original repository. The target changes only when the user explicitly asks to read the repository named `docs/guide.md`.

#### Scenario: Source material or a tool is unavailable

- **WHEN** the README lacks the requested steps, or a weather or GitHub tool call fails
- **THEN** the reply distinguishes information absent from the source from a failed read and preserves the actual tool-call status. If the README was read successfully and lacks the requested steps, the answer says so and cites its source without inventing commands.

#### Scenario: Check steps against a specific saved README snapshot

- **WHEN** in the original thread after a successful README read, the user explicitly asks to use only that snapshot to answer an installation or startup question and clearly identifies the repository
- **THEN** the assistant answers directly in the original thread and cites the snapshot's README source. It quotes any relevant steps verbatim and explains which requested information is missing from the portion read. The resumed run requires neither a new repository read nor another request for the repository address.

#### Scenario: Use only the README and refresh it first

- **WHEN** a thread already has a README snapshot for an identified repository and the user asks to answer from the README alone after first reading it again from GitHub
- **THEN** the Worker reads the authorized repository once more in that turn, answers from the new receipt and cites its source. The old snapshot and the new receipt remain associated with their respective runs.

#### Scenario: Disabled tools and write operations

- **WHEN** execution attempts to call a business tool that is disabled for the bound version, or the user asks the GitHub reading assistant to write to the repository
- **THEN** the requested operation cannot execute and the external resources remain unchanged.

#### Scenario: Old and new versions use the same time-zone wheel

- **WHEN** the version bound to an existing thread authorizes only weather, a new version adds the published time-zone tool, and both versions receive the same time-zone conversion request
- **THEN** the new version uses the existing wheel to convert 2026-01-12 09:00 in Asia/Shanghai to 2026-01-11 20:00 in America/New_York and returns an actual receipt. Neither the old version nor its built-in general-purpose subagent may execute the tool. The plugin's execution count increases by one.

#### Scenario: Child executes with its own version and authorized resource

- **WHEN** a parent with no business tools delegates a user-specified repository to a GitHub Agent and weather to a Weather Agent, and the GitHub Agent is edited before its child run starts
- **THEN** each child uses the Agent ID, execution version and effective model bound at dispatch. Only the GitHub child can read the specified repository and only the Weather child can call its authorized weather tool.
- **AND** a different repository introduced only by model-generated assignment text is refused or clarified before external access. Renaming an Agent keeps the same child association.
- **AND** the parent's published README finding is supported by the recorded text, including its read scope. If the child proposes an installation command absent from the receipt, the final answer gives the documented steps or reports their absence with the source.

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

### Requirement: Select published plugin tools as they become available

The platform MUST show published plugin tools when creating and editing Agents, and the save API MUST validate selections against the same catalog. When the catalog changes, open pages MUST automatically update their tool options and preserve edits in progress. New tools are unchecked by default.

#### Scenario: A partially ready tool cannot be authorized

- **WHEN** one of two Workers still eligible to claim tasks has yet to load the target version, and a user opens the Agent configuration page or directly submits an Agent definition containing that plugin tool ID
- **THEN** the page omits the option, the save API rejects the definition, and no Agent version grants the tool. Other published tools remain selectable.

#### Scenario: An open configuration page receives a catalog update

- **WHEN** one window is on the creation page and another is on the edit page, the user has entered a name, instructions and model and selected existing tools, and the catalog publishes a new tool
- **THEN** both windows show the new tool option without a refresh, navigation or form submission. The new option is unchecked. Existing field values, selections and input focus are preserved. The publication notification alone does not save the form or create a version.

### Requirement: Run plugin tools under the bound Agent version

The Worker MUST offer the model only the business tools authorized for the bound Agent version, check authorization before execution, and record actual plugin calls under the current task, thread and run.

#### Scenario: The new version executes the time-zone tool

- **WHEN** an Agent author selects the time-zone conversion tool and saves the definition, and a user asks in a thread on the new version to convert 2026-01-12 09:00 from Asia/Shanghai to America/New_York
- **THEN** a Worker that has the tool calls the installed tool with the time, source time zone and target time zone. The user sees the result, 2026-01-11 20:00, in the original thread along with the tool name, arguments and receipt. The tool-call count increases by one.

#### Scenario: Resume an existing thread

- **WHEN** an existing thread is waiting for a user reply on a version that enables only weather, the author publishes a new version with the time-zone tool selected, and the user returns to continue the existing thread
- **THEN** the existing thread keeps its original tool list. Even if the model requests the time-zone tool, the Worker does not execute it. The new grant applies only to tasks using the new version.

### Requirement: Configure built-in engine tools separately from the business tool catalog

The platform MUST provide built-in capabilities according to the deployed engine's default configuration. The workspace tool catalog and Agent editor list only business tools that can be granted. The runtime provides the clarification capability. Agent definitions store only business tool selections. Versions do not need to include framework tool names.

#### Scenario: Inspect the configuration and the tools actually offered to the model

- **WHEN** the author selects only the weather tool, saves the definition, and inspects the tools this version actually offers to the model in the pilot
- **THEN** the configuration page lists only business options such as weather, the public README tool and published wheels. The model receives the weather tool, the platform's clarification tool and enabled default engine capabilities, including thread file operations and subagent delegation in this configuration. Both the model toolset and execution entry points exclude unauthorized business tools.
- **AND** the pilot can access only the current thread's virtual files. Files belonging to other tasks and directories on the host are outside its scope.

#### Scenario: Run a short task with the pilot engine configuration

- **WHEN** the user assigns a weather or time-zone task and opens the task and Agent configuration pages
- **THEN** the task can execute directly or ask for clarification. The configuration leaves the task-planning tool, shell execution and cross-task long-term memory disabled. The interface adds no planning switch or panel.

### Requirement: Select configured workspace Agents for delegated work

The accepting Agent SHALL be able to select one or more eligible workspace Agents by their capabilities and brief each one on its assignment. Eligibility SHALL be restricted to the IDs selected on the bound parent version that the requester can dispatch directly in the same workspace. A request the accepting Agent can handle directly SHALL be able to complete without creating child tasks.

#### Scenario: Configure reusable child Agents on a version

- **WHEN** an author creates or edits a parent Agent in the English or Simplified Chinese workspace
- **THEN** the editor offers a multi-select of other eligible workspace Agents, initially empty for a new Agent. Several parents may independently select the same child. Historical versions without a selection have no configured children.
- **AND** changing the set publishes a new parent version. Existing threads keep their bound selection, and renaming a referenced child preserves its ID and selection.

#### Scenario: Enforce the configured set during execution

- **WHEN** a model asks to dispatch a workspace Agent outside the bound selection or outside the member's dispatch scope, or a definition is submitted with a self or foreign reference
- **THEN** the platform rejects the ineligible selection. No child task or tool call is created by that request.

#### Scenario: Delegate by capability after one mention

- **WHEN** a member addresses only the Project Agent and asks for installation instructions from the public `pallets/flask` README and the current weather at the venue, and GitHub and Weather are selected on that Project Agent version
- **THEN** the Project Agent can select both specialists and issue scoped assignments without another Router decision or any child mention from the member.
- **AND** the dispatched children identify the selected Agent IDs. An unknown or ineligible selection cannot create a child or execute its tools.

#### Scenario: Respond directly to a simple request

- **WHEN** the accepting Agent decides to answer a simple greeting directly
- **THEN** the original thread receives its answer with zero configured child tasks and no delegation charge.

### Requirement: Select README evidence for its part of a follow-up

The Agent SHALL honor the requested README version and independently handle other requested work with the tools enabled on its bound version. The response SHALL identify the document source and use verified passages for documented commands.

#### Scenario: Refresh takes precedence over a restriction to README sources

- **WHEN** a thread has a saved README and the user writes “Only use the README, but first get a fresh copy from GitHub” or asks for the same in Chinese
- **THEN** the Worker reads the selected repository once, cites the newly returned README and uses the new instructions in the answer
- **AND** a failed refresh is visible as a failed read and cannot produce a successful answer from the older copy

#### Scenario: Refresh a known repository after a failed read

- **WHEN** an earlier read in the same thread did not yield usable evidence and the user asks to get a fresh copy of the identified repository's README
- **THEN** the Worker reads that repository and bases its answer on the new receipt

#### Scenario: Reuse a saved README and look up weather together

- **WHEN** an Agent with both tools receives “Use the saved README to tell me how to start it, and check the weather in Shanghai” in a thread with an identified repository
- **THEN** the completed response in that thread contains the verified startup passage and source together with the weather result from an actual authorized call
- **AND** the Worker records the weather receipt and all model calls for the run, and uses the saved README without another GitHub call

#### Scenario: Weather needs a clarification before the complete answer

- **WHEN** the README portion has been verified and the Agent asks which city to look up
- **THEN** answering the question resumes the same thread and delivers the verified passage and the observed weather together, without another GitHub read

#### Scenario: A refresh accompanies another tool request

- **WHEN** the user asks for a fresh README and another enabled tool's result together
- **THEN** the Worker records one accepted README refresh and the other tool's execution, and delivers both results on the original thread

### Requirement: Count a forecast once per resolved location in a run

The platform SHALL reuse an accepted same-run forecast for another city spelling that resolves to the same provider location, including when the built-in tool dispatcher is wrapped for instrumentation.

#### Scenario: Equivalent city names use one forecast

- **WHEN** the Agent requests Shanghai using both its English and Simplified Chinese names in the same run and both names resolve to the same location ID
- **THEN** it receives the same observation twice, and the run records one actual forecast and one weather receipt
- **AND** a request for a different location or an explicit weather update in a subsequent run obtains its own forecast and receipt

### Requirement: Recover README source decisions and deliver verified partial results

The Agent SHALL keep normal conversation available when the optional README source decision is unavailable. It SHALL keep verified document evidence visible when an independent requested tool cannot provide its result.

#### Scenario: An unrelated task in a repository thread

- **WHEN** a member sends a standalone unrelated request in a thread that previously read a repository
- **THEN** the normal Agent handles the request without a dedicated README planning charge or another GitHub read
- **AND** if a potentially document-related request is classified as ordinary, its normal tool permissions and completed reply are preserved and all actual requests are metered

#### Scenario: Malformed source decision

- **WHEN** the optional planner returns invalid JSON or an incompatible source or tool selection
- **THEN** the original request can continue through the authorized Agent path or an actionable clarification in the same thread
- **AND** choosing the saved README by button or by an unambiguous typed reply resumes the original request with its existing document and tool scope, without another source question or GitHub read
- **AND** a reply that leaves the source undecided keeps the source question open
- **AND** the user is never told that an old snapshot was freshly retrieved, and unrecognized tools receive no authorization

#### Scenario: Ordinary model chat is available but JSON response mode is rejected

- **WHEN** a compatible provider rejects a work-planning JSON response format but accepts ordinary chat completions
- **THEN** the Agent can use its ordinary chat format to resolve the request or ask for clarification
- **AND** the rejected request is counted separately from any successful model receipt

#### Scenario: The independent part cannot be verified

- **WHEN** the README part has a verified passage and source, but the required other tool failed or the Agent returns a final answer without the required evidence
- **THEN** the member sees the verified passage and source and an indication that the other requested result is unavailable in the same thread
- **AND** when one city has a measured temperature and another has only location choices, the reply retains the verified reading, identifies the unresolved city, and reports no temperature for that city until its location and forecast are established
- **AND** a reading for one requested city cannot support a temperature for another city that was never looked up, and a location chosen by the Agent alone does not settle a location question for the member
- **AND** the run remains visibly incomplete or failed with a safe diagnostic, without delivering an unverified result or charging for an unexecuted tool

### Requirement: Select individual MCP tools on an Agent version

Agent authors SHALL be able to select individual tools grouped by MCP server when creating or editing an Agent. New selections SHALL follow the existing execution version lifecycle. The Worker SHALL check each tool against the executing Agent version before contacting the server.

#### Scenario: Create and edit a remote tool selection

- **WHEN** an author creates a PR Reader with only a PR read tool, starts a thread, and edits the Agent to enable a diff tool
- **THEN** the old thread retains only the read tool and a new thread also offers the diff tool. Neither thread may call an unchecked comment tool.
- **AND** registering another tool leaves it unchecked. Tools with the same remote name on different servers remain separately selectable, and the save API rejects an unknown or foreign tool ID.

#### Scenario: Inspect an authorized remote call

- **WHEN** an enabled MCP tool runs for a user directly or through a delegated workspace Agent
- **THEN** the tool evidence identifies the server, tool, executing task, run and outcome. The task's business tool count reflects actual invocations. A grant to the child does not enable the tool on its parent.
