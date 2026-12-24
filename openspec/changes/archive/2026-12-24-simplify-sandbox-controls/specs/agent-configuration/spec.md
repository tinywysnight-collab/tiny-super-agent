# Spec Delta

## MODIFIED Requirements

### Requirement: Opt in to the general sandbox on an Agent version

Only a workspace administrator SHALL grant the general profile revision to an immutable Agent version. This separate control MUST default off for existing and new Agents and require both file capability groups. The five groups alone SHALL never imply `execute`. An effective grant permits shell access as sandbox root only within a valid assignment. The editor SHALL use one switch for the normal case and preserve the pinned policy when saving unrelated changes.

#### Scenario: Save a version without widening existing access
- **WHEN** the administrator enables the general profile and later edits unrelated settings
- **THEN** the selected revision is preserved on omission, the editor explains root access, network policy and shared visibility, and earlier threads keep their pinned grants. A new version with explicit removal has no grant.

#### Scenario: Reject invalid sandbox settings
- **WHEN** a member directly changes execution settings, or an administrator requests an unavailable revision or omits a required file capability while retaining the grant
- **THEN** the member receives 403 or the invalid configuration receives 422 without partial mutation. Disabling the grant and file capabilities together succeeds. No tool, Skill or plugin can impersonate the reserved command name.

#### Scenario: Enable the available General profile
- **WHEN** an administrator edits an ungranted Agent with file read and write enabled and only one eligible General revision
- **THEN** the switch starts off, identifies the actual network policy and shell authority and pins that revision only on explicit opt-in and save. Turning it off and saving removes the grant from the new version only.
- **AND** enabling a Skill alone never changes the switch. The editor identifies missing file permissions without silently adding them.

#### Scenario: Preserve a policy choice when profiles change
- **WHEN** no revision is usable, multiple eligible revisions have different access or a pinned revision becomes paused
- **THEN** the editor explains the unavailable state or requires an explicit policy choice when granting. It never selects a broader revision automatically. An unchanged pin survives an unrelated save and members cannot edit grants.
