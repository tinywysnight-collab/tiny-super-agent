# Engine capabilities and business tool authorization

## MODIFIED Requirements

### Requirement: Tool authorization and results backed by tool calls

Execution MUST grant the main Agent and its subagents only the business tools enabled on the bound version, and check authorization before each business tool call. Weather results come from actual queries for the specified city. The GitHub assistant can read only the specified public repository and must identify the README used in its answer.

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
- **THEN** the new version uses the existing wheel to convert 2026-01-12 09:00 in Asia/Shanghai to 2026-01-11 20:00 in America/New_York and returns an actual receipt. Neither the old version nor a subagent to which it delegates may execute the tool. The plugin's execution count increases by one.

## ADDED Requirements

### Requirement: Configure built-in engine tools separately from the business tool catalog

The platform MUST provide built-in capabilities according to the deployed engine's default configuration. The workspace tool catalog and Agent editor list only business tools that can be granted. The runtime provides the clarification capability. Agent definitions store only business tool selections. Versions do not need to include framework tool names.

#### Scenario: Inspect the configuration and the tools actually offered to the model

- **WHEN** the author selects only the weather tool, saves the definition, and inspects the tools this version actually offers to the model in the pilot
- **THEN** the configuration page lists only business options such as weather, the public README tool and published wheels. The model receives the weather tool, the platform's clarification tool and enabled default engine capabilities, including thread file operations and subagent delegation in this configuration. Both the model toolset and execution entry points exclude unauthorized business tools.
- **AND** the pilot can access only the current thread's virtual files. Files belonging to other tasks and directories on the host are outside its scope.

#### Scenario: Run a short task with the pilot engine configuration

- **WHEN** the user assigns a weather or time-zone task and opens the task and Agent configuration pages
- **THEN** the task can execute directly or ask for clarification. The configuration leaves the task-planning tool, shell execution and cross-task long-term memory disabled. The interface adds no planning switch or panel.
