# Spec Delta

## MODIFIED Requirements

### Requirement: Own project data independently of compute

A SandboxWorkspace SHALL belong to exactly one thread in one tenant and pin one authorized general profile revision. It MUST have a distinct project volume on first use. Recycling compute SHALL retain project data. Deleting project data SHALL require separate owner confirmation and a stopped instance. Reconnecting an Agent SHALL prefer its compatible retained dedicated files without silently replacing inaccessible storage.

#### Scenario: Recycle and reopen a project
- **WHEN** an owner recycles a quiescent project with source, a lockfile, an installed system package, temporary dependencies and a local HTTP service
- **THEN** the next authorized use reports a new instance with the same source and lockfile, a clean installation environment and no previous service. The pinned image and Skill releases remain stable.

#### Scenario: Lose or delete a volume
- **WHEN** a previously provisioned volume is missing or its binding cannot be verified
- **THEN** reopening fails visibly without creating an empty replacement. An owner can retry after restoration or confirm deletion. Deletion blocks further access, reports pending or failed cleanup until confirmed and preserves existing thread downloads.

#### Scenario: Reuse the same dedicated workspace
- **WHEN** the thread owner restores dedicated access to the same eligible participant with one compatible retained project containing files and no blocked meaningful history
- **THEN** that project and its verified primary volume are reused. Empty unstarted records never take priority over existing files. Authorization checks include the current roster, tenant, profile revision, Skill releases and staged input rights.
- **AND** when no meaningful history exists, the oldest compatible unused empty record is reused by creation time and ID. If none is compatible, one new project is created. Incompatible empty records remain unchanged in History and never block this choice. Neither action provisions compute or a volume.

#### Scenario: Resolve ambiguous or blocked history
- **WHEN** multiple eligible retained projects have meaningful contents, a saved import, or a previous generation
- **THEN** the owner must choose before changing assignments. History identifies each by participant, date and distinct project reference. The UI never presents a retained project as the active participant.
- **AND** even one eligible meaningful project requires explicit selection if another meaningful record is blocked. The owner receives 409 `sandbox_choice_required` and can refresh authorized choices. No project, assignment, revision or request journal entry changes until a valid choice succeeds.

#### Scenario: Prevent silent replacement of unavailable storage
- **WHEN** a meaningful candidate is busy, stopping, quarantined, missing storage or incompatible
- **THEN** it cannot be silently replaced, exposed or restored. An explicit incompatible or cross-thread choice fails atomically. The owner can inspect permitted history and recover through existing authorized controls. Foreign project contents remain private.
- **AND** if all meaningful records are blocked and at least one exists, automatic restoration returns 409 `sandbox_history_unavailable`. Baselines and uninstalled copies require current source access and intact revisions. Installed independent copies remain independent.

#### Scenario: Find published files without waking compute
- **WHEN** a participant opens View files on a sleeping project
- **THEN** they can find the authorized thread downloads with the publishing Agent when known and the thread download scope identified. Only proven sandbox exports receive a sandbox origin label. Unknown origins retain thread attribution. Opening this list never launches compute or implies access to the entire private project volume. The empty state explains how files become available.
- **AND** saved selections, read-only imports and copies remain subject to source access and destination eligibility. Only the owner may confirm project deletion. Published downloads survive deletion.
