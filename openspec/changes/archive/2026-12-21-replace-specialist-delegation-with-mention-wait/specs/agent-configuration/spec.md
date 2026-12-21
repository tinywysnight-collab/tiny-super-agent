# Agent configuration changes

## REMOVED Requirements

### Requirement: Select configured workspace Agents for delegated work

**Reason** Thread membership now determines which workspace Agents can collaborate. Maintaining a second specialist list makes it unclear who receives requests and who can read a conversation.

**Migration** Remove the specialist selector from Agent definitions. Explicitly invite intended peers after checking thread access, then use `mention_agent` with `wait=true` for synthesis. Existing pinned delegates remain available only in their original bindings. No automatic invitation, transcript expansion or destructive rewrite occurs.

## ADDED Requirements

### Requirement: Retire specialist selection on Agent definitions

The Agent editor and definition API SHALL stop offering configurable specialist subagents. Creating or editing an Agent MUST NOT create, copy or implicitly reactivate workspace delegate relationships. The standalone workspace Agents remain available for authorized selection in threads. Only administrators may modify Agent definitions.

#### Scenario: Create and edit Agents without a specialist picker

- **WHEN** an administrator creates an Agent, edits a definition that previously listed specialists and reopens its details alongside an ordinary member
- **THEN** create, edit and detail views omit the specialist list. The saved requests omit `delegate_ids`. Unrelated grants, model settings and skills follow their normal save rules. Members can still inspect definitions and cannot edit them.

#### Scenario: Reject legacy writes without silently assigning collaborators

- **WHEN** an administrator sends a nonempty `delegate_ids` list to `POST /api/agents` or `PUT /api/agents/{agent}`
- **THEN** the API returns HTTP 422 with `specialist_configuration_removed` and changes no definition, version or membership. Omission and an empty list are accepted without creating delegates. A non-list value including null returns HTTP 422 without mutation. Responses from `GET /api/agents`, `POST /api/agents` and `PUT /api/agents/{agent}` omit the field. An unauthorized mutation still returns HTTP 403.

### Requirement: Keep the built-in general-purpose helper available under task

For new bindings the selectable `task` tool SHALL offer only `general-purpose`, subject to the saved grant and existing child restrictions. This helper inherits the caller's permitted tools, skills and shared Run budget. It MUST NOT acquire a peer's tools, join the roster, call `mention_agent` or become a separately scheduled thread Agent.

#### Scenario: Delegate internally without a configured specialist

- **WHEN** a main Agent with `task` delegates a short analysis to `general-purpose` and then requests a workspace Agent through `task` by name
- **THEN** the built-in helper returns its result inside the same Run. The named specialist request fails without starting work, even if that Agent belongs to the thread. The roster stays unchanged.

#### Scenario: Respond directly to a simple request

- **WHEN** a member addresses only a parent Agent that can answer a greeting without assistance
- **THEN** the original thread receives its answer with zero subagent invocations.

#### Scenario: Preserve explicit task deselection

- **WHEN** the saved version disables `task` but retains another system tool in a multi-Agent thread
- **THEN** no `task` schema is offered and a forged helper call is rejected. The ordinary main-Agent eligibility rule for `mention_agent` continues to apply independently.

### Requirement: Honor specialist bindings made before retirement

The platform SHALL preserve pre-upgrade task-bound specialists, their scoped grants, prior receipts, checkpoints and pending interactions across restart, safe rerun and import. New bindings MUST NOT derive specialist access from historical Agent definitions alone. Existing requirements about configured specialists continue to govern only preserved bindings.

#### Scenario: Resume a pinned specialist and compare a fresh thread

- **WHEN** a legacy task has a specialist waiting for an answer or personal authorization, the installation upgrades, an administrator edits the Agent, and a replacement Worker resumes it
- **THEN** the bound specialist finishes with its original version and authorized tools. History and usage remain attributable. No peer is added automatically. A new thread using the same parent, even before an edit, has no workspace specialist through `task`.

#### Scenario: Prevent fresh bindings through alternate entry points

- **WHEN** a new task selects an old definition by explicit assignment, automatic routing or Channel dispatch, or a member enrolls an Agent for the first time in an older thread
- **THEN** the new binding offers no configured specialists, including after restart or rerun. A preserved pre-upgrade binding reactivated in its original thread keeps its exact recorded scope. A missing specialist pin cannot resolve to a newer version. Neither the thread sidebar nor `GET /api/threads/{thread}` lists an MCP server available solely to an unpinned specialist. An exact historical pin preserves its authorized server without gaining later grants.
