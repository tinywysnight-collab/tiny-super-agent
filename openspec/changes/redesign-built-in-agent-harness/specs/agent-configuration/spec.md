## ADDED Requirements

### Requirement: Determine parallel eligibility from effective child capabilities

The platform SHALL determine which local child assignments may overlap from their enforced capabilities and isolated working state. It SHALL validate each execution against the bound Agent version and current authorization. A request, model hint, effort level, Skill or tool response SHALL NOT confer authority or declare a write-capable child safe to run as read-only. Existing definitions SHALL require no new setting.

#### Scenario: Local children retain the bound capability scope

- **WHEN** a member starts two local children in a version limited to one read-only lookup and an older Skill release, then an author grants an additional tool and publishes a new release
- **THEN** neither child gains the new tool or release, and each can use only the still-authorized original capability and its own working files
- **AND** revoking the execution grant before dispatch blocks the lookup without exposing credentials or another child's private state

#### Scenario: Discover only selected Skill releases through the native filesystem

- **WHEN** a configured Agent or a local child inspects its Skills and reads a selected release by its advertised path
- **THEN** only selected metadata is advertised and authorized files come from the pinned release
- **AND** an updated, unselected or unavailable release cannot be substituted, read through an alternate path or changed by writing a file
- **AND** the candidate does not advertise a second Skill reader or duplicate the Skill index in the prompt

#### Scenario: Uncertain effects stay protected

- **WHEN** a child can access a state-changing tool or its effective effects cannot be established, even though the brief describes a read
- **THEN** the platform preserves ordered execution and existing write safeguards, including across retries and interrupted execution
- **AND** the child cannot bypass those protections by changing its tool description or requesting higher reasoning effort

## MODIFIED Requirements

### Requirement: Configure built-in engine tools separately from the business tool catalog

The platform MUST provide built-in capabilities according to the deployed engine's default configuration. The workspace tool catalog and Agent editor list only business tools that can be granted. The runtime provides the clarification capability. Agent definitions store only business tool selections. Versions do not need to include framework tool names.

#### Scenario: Inspect the configuration and the tools actually offered to the model

- **WHEN** the author selects only a published business tool, saves the definition, and inspects the tools this version actually offers to the model in the pilot
- **THEN** the configuration page lists only business options from configured MCP servers and published wheels. The model receives the selected business tool, the platform's clarification tool and enabled default engine capabilities, including thread file operations and subagent delegation in this configuration. Both the model toolset and execution entry points exclude unauthorized business tools.
- **AND** the pilot can access only the current thread's virtual files and the authorized read-only Skill releases. Files belonging to other tasks and directories on the host are outside its scope.

#### Scenario: Run a short task with the pilot engine configuration

- **WHEN** the user assigns a task that uses a configured tool and opens the task and Agent configuration pages
- **THEN** the task can execute directly or ask for clarification. The experimental configuration offers the framework task-planning tool on demand. Shell execution and cross-task long-term memory remain disabled. The interface adds no planning switch or panel.

### Requirement: Configure Agent API compatibility and default reasoning settings

An Agent definition SHALL allow configuring `api_compatibility` (`openai` or `claude`, defaulting to `openai`), `reasoning_enabled` (boolean, defaulting to `false`) and `reasoning_effort` (`low`, `medium`, `high`, or `max`, defaulting to `medium`). Updating any of these fields SHALL create a new immutable Agent version while preserving omitted fields on partial updates.

#### Scenario: Save and retrieve Agent reasoning and API compatibility settings

- **WHEN** a member creates or updates an Agent with `api_compatibility="openai"`, `reasoning_enabled=true`, and `reasoning_effort="low"`
- **THEN** the API persists a new Agent version and returns those exact fields on `GET /api/agents`

#### Scenario: Preserve existing reasoning settings when omitted from an Agent update

- **WHEN** an Agent has `reasoning_enabled=true` and `reasoning_effort="high"` and a subsequent `PUT /api/agents/{id}` omits those fields
- **THEN** the saved Agent retains `reasoning_enabled=true`, `reasoning_effort="high"`, and its prior `api_compatibility`

#### Scenario: Retire the per-Agent history control without losing model selections

- **WHEN** a new workspace starts or an existing workspace upgrades its version policies and a member creates or edits an Agent in either language
- **THEN** the editor and Agent API offer no history fraction and the database stores no per-version fraction
- **AND** a stale create or update request containing `history_budget_fraction` returns HTTP 422 without creating a version
- **AND** existing Agent versions, fallback and primary selections, reasoning settings, conversation history and model context windows survive repeated initialization
