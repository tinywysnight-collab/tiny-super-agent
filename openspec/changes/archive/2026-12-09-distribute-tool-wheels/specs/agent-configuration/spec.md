# Agent configuration delta

## ADDED Requirements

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
