# Spec Delta

## ADDED Requirements

### Requirement: Assign at most one project to each participating Agent

A thread owner SHALL be able to select dedicated, shared or none for each participant. One thread supports one shared group and multiple dedicated projects. Ineligible versions, existing threads and new invitations default to none. An eligible Agent explicitly selected at thread creation defaults to dedicated. A mention SHALL use the target's own assignment.

#### Scenario: Configure a mixed roster
- **WHEN** the owner creates a thread with a developer and tester sharing a project, a dedicated reviewer and an unassigned coordinator
- **THEN** only the first two share files and services. The sidebar shows assignments and instance state. Neither a second simultaneous assignment, an unauthorized roster edit nor a foreign project reference succeeds.

#### Scenario: Change the membership of a live project
- **WHEN** a peer is invited, removed or re-invited during an active session
- **THEN** an invitation alone grants no project. Removal invalidates further dispatch and publication by that peer, stops access to the old instance and preserves permitted project files. Re-invitation retains the pinned version but requires fresh explicit assignment.

### Requirement: Share one execution environment only within a common access boundary

Every participant in a shared project MUST be authorized for the same profile revision, network policy, exposed Skill releases and staged inputs. The owner SHALL see what sharing exposes before confirming. Incompatible membership changes MUST preserve the prior configuration and offer isolation.

#### Scenario: Reject incompatible participants or inputs
- **WHEN** the owner adds an Agent with a different Skill release, or a participant stages an attachment available to only one member of the group
- **THEN** the incompatible assignment or transfer is rejected before exposure. The owner can choose a dedicated project instead. Private Agent files and checkpoints remain isolated even between compatible peers.

#### Scenario: Separate roster rights from project management
- **WHEN** an authorized non-owner thread member invites an Agent or removes an assigned peer using the existing roster controls
- **THEN** existing roster rules apply. The invite has no project, and a permitted removal triggers the same immediate revocation fence and instance retirement as owner removal. The member cannot directly allocate, rebind, recycle, acknowledge or delete a project.

#### Scenario: Assign an existing Channel participant
- **WHEN** an existing Channel thread has no assignment and an administrator other than the recorded thread owner requests one
- **THEN** access to the Channel alone grants no management rights. Only the currently authorized recorded owner can opt in eligible participants, including when ownership originally defaulted to the provisioned owner.
