## MODIFIED Requirements

### Requirement: Resume authorized work on any Worker

A protected call awaiting personal authorization SHALL release its Worker and preserve its initiating user, task, tool and original thread. Only that user's authorization for the intended server may resume that operation.

#### Scenario: Replace the Worker during consent

- **WHEN** Worker A releases a pending request, A stops, the initiator completes authorization and Worker B starts
- **THEN** B continues the same operation, posts the result in the original thread and records one successful tool call. Reopening the callback does not enqueue another execution.
- **AND** a delegated or peer-consulted call retains the original requester's identity and the executing scope's pinned Agent version tool grants.

#### Scenario: Decline a pending connection

- **WHEN** the requester chooses to continue viewing instead of connecting for a pending call
- **THEN** the pending operation ends without contacting the protected tool. Later connecting from the thread controls does not execute that declined request.

### Requirement: Identify thread senders and preview assistant replies

Thread messages SHALL prominently identify the member, responding Agent, or external GitHub author, with a decorative avatar and secondary timestamp. Channel-ingested GitHub PR/Issue cards and comments SHALL show the GitHub login, a GitHub source badge, and a labeled source link.

#### Scenario: Scan a conversation and expand a reply

- **WHEN** a member opens a thread containing Channel-ingested GitHub PR/Issue summaries, external comments, and assistant replies
- **THEN** the member can distinguish each sender in either locale, including external GitHub PR/Issue summary cards and comments with their original author login and labeled source URL.
- **AND** the latest thread message starts fully expanded. Earlier assistant replies exceeding three rendered lines start collapsed to three lines. A new message updates these defaults, preserving explicit user choices. Long replies have a keyboard-operable expand and collapse control. Short replies are fully visible. The state is independent per message and survives live updates and language changes in the open thread. Question controls remain available.

#### Scenario: Read a delegated reply in the parent thread

- **WHEN** a member reads a synthesized reply produced after built-in `general-purpose` subagent delegation (or views any historical delegated thread record)
- **THEN** the parent thread displays the responding Agent's sender row with avatar, timestamp and three-line disclosure behavior, while tool calls and usage record the subagent's executed operations on the run.

#### Scenario: Follow an active review in the conversation

- **WHEN** a member opens or reloads a thread with an active run
- **THEN** a status row above the composer shows the assigned Agent, three dots, and the current execution stage in the selected language. The row distinguishes queued work, model waits and active tools. Elapsed time derives from persisted event timestamps.
- **AND** the dots respect reduced-motion preferences and disappear on a question, completion or failure. The execution log retains the underlying events.
