# Configurable general-purpose Agents

## Purpose

The same general-purpose Agent capabilities let users create assistants for different purposes. The instructions, tools and model selected by the user determine how each version works. Execution records show which tools and sources produced a result.

## ADDED Requirements

### Requirement: Create an executable Agent definition in the web interface

The platform MUST provide a general-purpose Agent with weather lookup enabled and let users create a named Agent in the web interface, save instructions, select tools from the available catalog, and choose a model or inherit the workspace default.

#### Scenario: Create a GitHub assistant in the web interface

- **WHEN** the user creates an Agent named “Repository Reader”, enters “Explain how to start the project using its README” as the instructions, and selects only the GitHub read tool
- **THEN** the definition appears in the Agent list. Its detail page shows the version and effective configuration and lets the user start a conversation without writing or uploading code.

#### Scenario: Edit the configuration while a task awaits input

- **WHEN** the user saves a new Agent version while an existing thread is waiting for a reply
- **THEN** the resumed thread uses its original version. A new task can use the updated version.

### Requirement: Tool authorization and results backed by tool calls

Execution MUST call only the tools enabled on the current Agent version. Weather results come from actual queries for the specified city. The GitHub assistant can read only the specified public repository and must identify the README used in its answer.

#### Scenario: Weather lookup and tool-call evidence

- **WHEN** the user supplies a city and requests its current weather
- **THEN** the Agent returns the city, weather and applicable time from the actual tool response. The thread shows the tool name and execution result.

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

#### Scenario: Disabled tools and write operations

- **WHEN** execution attempts to call a tool that is disabled for the bound version, or the user asks the GitHub reading assistant to write to the repository
- **THEN** the requested operation cannot execute and the external resources remain unchanged.
