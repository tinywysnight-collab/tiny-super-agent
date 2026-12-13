# workflow-routing Specification

## Purpose

Members can name an authorized workflow in Conductor and supply a fresh request. Each workflow owns its inputs and execution rules, while the platform keeps the launch attributable and recoverable.

## Requirements

### Requirement: Publish reusable workspace workflows

The platform SHALL let workspace administrators save, edit and disable named configurations of registered workflow types. Each definition SHALL have a stable workspace identity, a unique normalized name, a description, declared inputs and an immutable revision for each change. Saving a definition SHALL be independent of submitting work.

#### Scenario: Save a configuration without its example request

- **WHEN** an administrator configures a workflow in Workflows, enters a sample request and saves the configuration as a named workflow
- **THEN** the catalog shows the definition and its input requirements without the sample request, request ID, credentials, prior results or execution state
- **AND** saving creates no tasks or model calls, and a new launch requires fresh input

#### Scenario: Provision one workspace with its chosen configuration

- **WHEN** the administrator initializes a designated workspace with an explicitly supplied saved configuration
- **THEN** the platform validates its workspace references and exposes one ordinary named definition under the supplied display name, without starting work or selecting it for unrelated messages
- **AND** the definition preserves the ordered assignments, instructions and completion rule while excluding past inputs, results and launch-specific criteria
- **AND** a member can supply additional criteria with `/verify` on a separate line of the launch request
- **AND** restarting cannot duplicate the definition, revert edits or undo a disable operation, and another workspace receives no copy

#### Scenario: Revise a definition and protect its name

- **WHEN** an administrator edits a definition, tries to overwrite a newer revision or saves another name equivalent under Unicode normalization, case folding and whitespace normalization
- **THEN** a valid edit, including replacing an assigned Agent, advances the revision under the same ID while earlier launches retain their original assignments, and stale edits and duplicate or blank names leave the catalog unchanged
- **AND** invalid configuration or an unregistered type cannot be published

### Requirement: Discover only authorized definitions

The platform SHALL derive the member and workspace from the authenticated session. It SHALL expose only available definitions and safe selection metadata to members, restrict management to administrators and revalidate eligibility at launch. Access to a definition SHALL grant no access to another member's task or credentials.

#### Scenario: Restrict discovery and administration

- **WHEN** a regular member lists workflows or attempts to modify one, or a signed-out user or a different workspace requests catalog data
- **THEN** the member sees only permitted active choices and cannot manage them
- **AND** the platform denies unauthorized requests without revealing private definitions, instructions, credentials or thread history

#### Scenario: Reject an unavailable selection

- **WHEN** a selected revision changes, is disabled, loses a required grant or Agent, or its handler becomes unavailable before launch
- **THEN** the platform asks the member to refresh the choice or restore access, retains the draft and creates no assignment
- **AND** a forged or foreign ID cannot cause a lookup by display name or dispatch to an alternative target

### Requirement: Select a named workflow in Conductor

Conductor SHALL support one fixed `/workflow` command with optional catalog suggestions, a typed or pasted name and request, and explicit natural-language instructions in English or Simplified Chinese. Only submission with a unique authorized target and valid input SHALL dispatch work, without a routing model call. A workflow name alone, topic, tool, URL or description MUST NOT trigger a workflow.

#### Scenario: Select a multiword name from the composer

- **WHEN** a member starts a new Conductor message with `/`, continues with `/workflow` or `/ workflow`, filters by typing a name, navigates with the keyboard, dismisses or selects a choice and changes locale before sending
- **THEN** the composer shows the localized controls, original names, descriptions and required inputs without dispatching
- **AND** dismissal allows continued manual entry, selection binds the ID and revision without sending, and members can enter or paste the task and clear the selection on desktop and narrow screens
- **AND** the draft and selection survive locale changes, and sending only `/workflow` keeps the list available without starting any task

#### Scenario: Name the same workflow in text

- **WHEN** a member submits `/workflow Inventory Total red 3, blue 4`, “Use the Inventory Total workflow to total red 3, blue 4” or the equivalent localized instruction with either the English or localized word for workflow
- **THEN** the unique name resolves to the same currently available definition independently of the UI language or number of Agents
- **AND** Conductor preserves the original message and supplies the member's target, scope, links and line breaks after removing only the invocation

#### Scenario: Submit a complete command without choosing a suggestion

- **WHEN** a member types or pastes a complete `/workflow` command into a fresh Conductor draft and sends it without choosing a suggestion
- **THEN** typing, pasting and filtering create no assignment, and sending resolves the entire command from its text without requiring a previously bound ID
- **AND** a quoted exact name disambiguates overlapping names, the same access and validation rules apply as for a picker choice, and one send creates one launch

#### Scenario: Correct an unclear or incomplete launch

- **WHEN** the invocation names an unknown workflow, has multiple possible command boundaries, selects both an Agent and a workflow, omits required input or supplies an unsupported option
- **THEN** the platform identifies the selection or input to correct, shows only authorized alternatives and retains the editable draft
- **AND** no Agent, workflow, model or external operation starts until the member submits a valid correction

#### Scenario: Treat embedded instructions as data

- **WHEN** text inside a payload, quotation, URL, file path, tool result or synchronized message resembles a workflow command or an Agent mention, or a new message starts with a bare slash-prefixed workflow name instead of `/workflow`
- **THEN** it cannot initiate or replace a workflow selection
- **AND** a chosen workflow receives its payload intact, including any literal mentions, commands and paths

### Requirement: Delegate execution to the registered workflow type

The platform SHALL pass the authorized definition revision, acting member, request and supported options to the registered handler. The handler SHALL own input validation, plan construction, stage semantics, progress and completion. Conductor MUST NOT depend on any workflow name, domain vocabulary, provider, role, resource format or plan shape. A launch MUST NOT expand the member's authority.

#### Scenario: Use an unrelated workflow without changing routing

- **WHEN** a second registered type totals inventory from “red 3, blue 4” with one assignment and no external services
- **THEN** the same selection and dispatch path starts it and displays its result of 7 without changes to Conductor, its prompts or the Agent harness
- **AND** the handler alone rejects invalid quantities and explains the missing input

#### Scenario: Match the manual execution path

- **WHEN** a member launches a saved configuration and separately submits the equivalent plan and request through its manual form
- **THEN** both executions preserve the same binding rules, ordered assignments, scoped instructions, criteria, restrictions, progress and failure behavior
- **AND** neither the request text nor client-supplied plan fields can replace the saved configuration, approve a write or select another member's credentials

### Requirement: Commit one attributable launch

The platform SHALL atomically record one authorized launch and its initial assignments. It SHALL bind the accepted request to the original workflow identity, revision, effective plan and task. A retry by the same member in that workspace SHALL recover the accepted outcome before resolving current catalog state, subject to current thread access. Reusing a request ID for different intent MUST fail.

#### Scenario: Recover a lost response after an edit

- **WHEN** an accepted submission loses its response and the same member replays it after a rename, edit or disable
- **THEN** the member receives the same authorized thread and launch, even with concurrent retries, without a second dispatch
- **AND** a changed input, target, option or explicit revision using that request ID is rejected, and a failed initial commit leaves no partial assignments

#### Scenario: Observe and resume the accepted workflow

- **WHEN** a participant opens an accepted task, a stage waits for input and a replacement Worker receives the answer after the definition changes
- **THEN** the original task shows its launch name, revision, selection method, progress and result or failure, and the accepted plan resumes without repeating completed assignments
- **AND** authorized participants can trace actual calls and usage once to their executing assignments, while outsiders receive no task details, events or usage
