# Spec Delta

## ADDED Requirements

### Requirement: Release project access on suspension and revalidate on resume

Suspending for a peer, member or consent SHALL persist the wait and release exclusive foreground access and the Worker. A shared service may continue for one bounded handoff window. Resumption MUST recheck the pinned assignment, current grants, Run lease, generation and relevant project revisions. Parked time MUST NOT consume active budgets.

#### Scenario: Test a live service with one Worker
- **WHEN** a developer starts a local service and waits for an assigned tester using `mention_agent(wait=true)` on a single Worker
- **THEN** the tester can acquire the same project, check the service and release ownership. The developer resumes once with an attributed result and a fresh view of any changed files.

#### Scenario: Resume after expiry or revocation
- **WHEN** a caller waits for a member or consent across expiry, or loses project access while parked
- **THEN** a permitted caller is told to re-establish dependencies and services on the new generation. A revoked caller cannot reconnect. Neither result restores an old lease, impersonates consent or repeats a pending write.

#### Scenario: Revoke a Channel initiator during work or handoff
- **WHEN** a mapped initiating member without independent access loses effective Channel thread access during a command or a parked handoff
- **THEN** the next authorization check fences the affected operation, stops renewal and retires the affected instance. No late result is delivered. Waits cancel with `channel_access_revoked`. Unresolved effects remain quarantined and restoring the mapping never replays them.
