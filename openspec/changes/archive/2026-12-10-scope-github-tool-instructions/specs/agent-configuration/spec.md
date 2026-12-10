## ADDED Requirements

### Requirement: Compose execution guidance by owner

The runtime SHALL apply a short provider-neutral platform contract, the executing Agent version's instructions, selected skill metadata and enabled tool definitions. A skill's procedure SHALL be loaded on demand. Domain-specific guidance SHALL apply only to its capability and its evidence. These rules SHALL apply across supported execution paths.

#### Scenario: Use a new capability without changing the platform prompt

- **WHEN** an Agent has a newly registered inventory tool, a selected inventory skill and a configured response convention
- **THEN** it can use the tool's own schema and description and the selected procedure to fulfill an explicit request, and follow the Agent's response convention
- **AND** adding that capability requires no inventory-specific platform text.

#### Scenario: Use built-in guidance in a mixed-capability thread

- **WHEN** a thread requests current weather and installation steps from a specific public README, then requests the changed files of a PR using an enabled diff tool
- **THEN** the weather and README answers retain their respective evidence and citation rules, and the PR answer can use its diff receipt independently of the README.

### Requirement: Execute and report the requested operation within its authority

The Agent SHALL distinguish a read or review from an explicitly authorized write to an identified target. It SHALL use the available tool for an actionable request within existing authorization and report the actual outcome. An Agent, skill or tool description SHALL NOT grant permission to execute an operation.

#### Scenario: Review first and merge only on explicit request

- **WHEN** a member requests a review in the thread with a merge-capable Agent
- **THEN** the Agent reports the review in the thread and performs no write to the PR
- **WHEN** the authorized member subsequently requests a merge of that identified PR with a working Execution connection
- **THEN** the Agent attempts the merge and reports success only after a positive provider result for that PR.

#### Scenario: Distinguish denied execution from an unavailable tool

- **WHEN** a selected merge tool is invoked and the provider denies the write
- **THEN** the reply describes the attempted merge and its rejection, and the PR remains open
- **WHEN** the bound Agent version lacks the merge tool
- **THEN** the reply reports the unavailable operation and no merge is sent to the provider, even if a selected skill requests it.
