# Spec Delta

## MODIFIED Requirements

### Requirement: Assign at most one project to each participating Agent

A thread owner SHALL be able to select dedicated, shared or none for each participant. One thread supports one shared group and multiple dedicated projects. Ineligible versions, existing threads and new invitations default to none. An eligible Agent explicitly selected at thread creation defaults to dedicated. A mention SHALL use the target's own assignment. Reapplying the current assignment SHALL preserve project identity, revisions, running processes and leases.

#### Scenario: Configure a mixed roster
- **WHEN** the owner creates a thread with a developer and tester sharing a project, a dedicated reviewer and an unassigned coordinator
- **THEN** only the first two share files and services. The sidebar shows assignments and instance state. Neither a second simultaneous assignment, an unauthorized roster edit nor a foreign project reference succeeds.

#### Scenario: Change the membership of a live project
- **WHEN** a peer is invited, removed or re-invited during an active session
- **THEN** an invitation alone grants no project. Removal invalidates further dispatch and publication by that peer, stops access to the old instance and preserves permitted project files. Re-invitation retains the pinned version but requires fresh explicit assignment.

#### Scenario: Start without configuring storage
- **WHEN** the user explicitly selects one eligible Agent and sends a message with default settings
- **THEN** the composer indicates automatic dedicated access without a required selector or Apply action. The thread has one assignment and a plain reply allocates no compute.
- **AND** automatic routing and Channel dispatch do not gain an assignment by default. Explicit opt-out remains available.

#### Scenario: Choose a shared group deliberately
- **WHEN** an owner opens advanced settings with several participants
- **THEN** the owner can keep dedicated access, opt out, or explicitly share with eligible peers. The UI names the participants and explains the visibility of files, inputs and running services before confirmation. Cancelling leaves the draft and effective assignments intact. Incompatible participants cannot join.

#### Scenario: Repeat the effective selection
- **WHEN** an authorized owner requests the same effective assignment again with a fresh request identifier and current revision
- **THEN** there is no extra workspace, detachment, generation, fence increment, revision change or shutdown. Repeating an earlier identical request returns its original result. A conflicting replay or stale edit with a new identifier fails without mutating the roster.
- **AND** an explicit different project requires validation even if the requested mode matches. A member cannot obtain mutation privileges through the no-op path.
- **AND** a fresh dedicated or shared selection against paused, revoked or disabled execution returns 422 `sandbox_unavailable` even if the selection matches. An already unassigned participant can remain unassigned.
