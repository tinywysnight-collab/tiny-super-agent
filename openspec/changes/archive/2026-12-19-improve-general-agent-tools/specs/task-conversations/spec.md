# Task conversations

## ADDED Requirements

### Requirement: Post an update without suspending work

An authorized main Agent SHALL use `send_update` to publish a short progress note or optional question in its current thread without ending the run. Active runs and interrupt answers merge only the leading queued prefix matching their author and model bindings, leaving cross-author or rebound messages queued as separate ordered runs without skipping unconsumed inputs. Required answers MUST use `ask_user`, and progress sends no external notice.

#### Scenario: Continue after an optional question

- **WHEN** an Agent posts "I found two sources. Do you prefer a table?" while continuing its research and a member replies "Use a table"
- **THEN** both windows see the same progress message once, the task stays running and the supplement reaches the next eligible model turn. A later required question enters waiting with its own question ID.

### Requirement: Bound short waits inside the active run

An Agent with `sleep` SHALL be able to delay for 1 to 5 seconds at a time, at most 15 requested seconds per run shared across delegates. Waiting MUST remain asynchronous, count against the deadline and stop on cancellation, lease loss or a new member supplement. It creates no scheduled or background task.

#### Scenario: Interrupt a wait and preserve the run limit

- **WHEN** a member sends a supplement during a five-second sleep or concurrent Agents exceed the remaining wait allowance
- **THEN** the active wait ends early on the supplement, the message is processed once, over-limit calls fail before waiting and the deadline never moves.

### Requirement: Rename the current ordinary thread on owner request

A main Agent with `rename_thread` SHALL be able to rename only its current ordinary task, following an explicit request by the authenticated creator and confirmation of the exact title. The operation MUST leave the first message, task identity, activity history and Agent binding intact. Channel titles remain source-managed.

#### Scenario: Confirm or decline a new title

- **WHEN** the creator requests the title "Source comparison" and confirms the proposed change in the original conversation
- **THEN** the thread heading, Router card, task list and conversation tree show the title after refresh. A declined proposal, stale confirmation, invitee, specialist or Channel task cannot rename a thread.

### Requirement: Attribute new tool effects and prevent duplicate delivery

The platform SHALL link each new tool call to its task, run, executing scope, model turn and call ID. Preserve bounded metadata, outcomes and safe errors while excluding raw files, page bodies, patch text and credentials from diagnostics. A replay MUST NOT repeat committed effects. Superseded attempts cannot publish results or update the accepted checkpoint.

#### Scenario: Resume without repeating a patch or delivery

- **WHEN** a Worker completes a patch, update and export, then a later model call fails and the member reruns from the checkpoint on another Worker
- **THEN** the working files, single progress note and one immutable download remain visible. The prior receipts retain their original attribution. The rerun neither repeats those calls nor counts them again.

#### Scenario: Inspect a failed operation and a late result

- **WHEN** a malformed patch fails and a later fetch returns after the run lease transfers
- **THEN** the log distinguishes failure from superseded evidence. Only the winner can update resumable context. Diagnostics, live trace and optional exports omit raw inputs, file contents, page bodies, credentials and sensitive URL parameters.
