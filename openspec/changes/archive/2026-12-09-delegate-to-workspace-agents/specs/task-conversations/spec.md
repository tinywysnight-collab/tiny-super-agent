## ADDED Requirements

### Requirement: Coordinate asynchronous child tasks in one top-level conversation

The platform SHALL keep the user's original task and thread as the place to follow a delegated request. Each configured child SHALL have its own durable assignment, Agent version, execution status and evidence. Waiting for children or human input SHALL release the Worker. The accepting Agent SHALL resume on the original thread and publish one synthesis for the delegation.

#### Scenario: One Worker serves two children while a question is pending

- **WHEN** a user asks the Project Agent in Router for the installation steps in the public `pallets/flask` README and the current weather at an unspecified venue, and the Weather child asks for the city
- **THEN** the same single-slot Worker can finish the GitHub child while the Weather child remains waiting. Router and the top-level task list show one project task. From its thread the user can see each child, its status and its result, and open its details.
- **AND** after the user answers the Weather question in the parent with “Shanghai”, only that child resumes. The Project Agent posts one final reply on the original thread with the sourced README steps or a sourced statement of their absence, and the observed weather. Synthesis reuses the children's evidence.
- **AND** if the same model turn asks a question and delegates independent work, the clarification remains actionable and the independent work can proceed. A successful synthesis preserves the installation finding, its README source and the city, temperature and units from the weather receipt even when the parent model omits or contradicts them.

#### Scenario: The parent needs an answer for its own work

- **WHEN** the parent delegates an independent assignment and asks the member to name the repository it should read, or to supply the title for the final deliverable
- **THEN** the member's repository answer authorizes that read once, and a further clarification or Worker restart preserves the accepted child results. The parent publishes the sourced finding and the child's completed work together.
- **AND** when the member confirms a title or format, the published answer retains that choice alongside the verified facts.

#### Scenario: Questions and shared updates stay attached to their children

- **WHEN** two children have pending questions and an invited member answers one from the parent using a suggested option or free text
- **THEN** the answer reaches that child's question exactly once, including on a retried submission. The other question remains available. Members see the accepted answer and updated statuses after refresh and across windows. A general message with no question target is a parent message.
- **AND** child details and replies use the parent thread's member access, including direct child links. Interface labels follow the selected English or Simplified Chinese locale.
- **AND** the parent card shows the accepted answer and its author to other members and after refresh, including while the child is queued or running. A resolved question is no longer displayed as pending.

#### Scenario: Replacement Worker finishes a partially completed request

- **WHEN** the Worker restarts after one child has finished and another has a pending question, and a member replies after reconnecting
- **THEN** the new Worker resumes the pending child. The parent uses the previously accepted child result. Replayed dispatches or terminal notifications produce one child per accepted assignment and one final reply for the batch.

#### Scenario: One child fails and a sibling succeeds

- **WHEN** all children have reached terminal states and a required child reports a failed tool call
- **THEN** the parent delivers the verified sibling result with its source and identifies the unavailable part with a safe reason. The parent is visibly incomplete or failed. A child waiting for input keeps the request open.

### Requirement: Attribute delegation evidence and usage to the executing Agent

The platform SHALL attribute each model request, reported usage, estimated cost and tool outcome to the parent or child run that produced it. The root thread SHALL expose a breakdown by assignment and the total across the request. Workspace aggregates SHALL count each actual call once.

#### Scenario: Inspect child results and reconcile the total

- **WHEN** the GitHub child reads a README, the Weather child looks up the confirmed city, and the parent model produces the final reply
- **THEN** the user can inspect the responsible Agents, their statuses and their own run receipts. The two business calls are counted under their respective children. The parent model call belongs to the parent.
- **AND** the root total reconciles with its parent and child runs. Refreshing the results or displaying the same call in the workspace total preserves the original count, reported usage, and cost coverage.
