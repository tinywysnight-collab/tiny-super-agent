## MODIFIED Requirements

### Requirement: Tool authorization and results backed by tool calls

Execution MUST grant business tools by the executing task's bound Agent version and check each call. Built-in general-purpose subagents inherit the caller's tool scope. Delegated workspace Agents use their own bound version, model and tools, and their child task owns the receipts. The parent gains no tool grants. Weather requires a real query for the specified city. The GitHub assistant can read only the specified public repository and must cite its README.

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

## ADDED Requirements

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
