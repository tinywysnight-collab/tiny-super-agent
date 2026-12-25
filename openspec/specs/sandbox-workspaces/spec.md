# sandbox-workspaces Specification

## Purpose

A thread can retain project files across disposable sandboxes and let selected participants collaborate without exposing private Agent state or other projects.

## Requirements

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

### Requirement: Give commands and project tools the same working tree

Authorized file tools and commands SHALL observe the same bytes under the assigned project root. The logical root defaults to `/workspace` and MUST avoid collisions with prior private data. Project tools SHALL reject escapes, special files and mixed project and virtual mutations before writing. Existing private and shared virtual operations retain their atomicity.

#### Scenario: Round trip a file through tools and a command
- **WHEN** an assigned Agent writes a project file, changes it with a command, locates it with ls, glob and grep, then reads, edits, patches and deletes it through file tools
- **THEN** each step sees the preceding result, including after a Worker change. A legacy private file with a colliding prefix remains privately readable at its old path and the Agent receives the alternative project path.

#### Scenario: Reject unsafe or mixed edits
- **WHEN** a patch mixes a project file with a private or shared path, has a stale hunk, or a file operation attempts traversal or follows a link outside the project
- **THEN** it fails without partially updating the named files. A valid project-only patch succeeds. Normal private and shared patches still work without a sandbox.

#### Scenario: Report the state of an assigned but blocked root
- **WHEN** an authorized participant accesses its own resolved project root or a descendant while the project is quarantined, storage is missing or access is temporarily disabled
- **THEN** the platform returns the recoverable reason `sandbox_quarantined`, `sandbox_volume_missing` or `sandbox_unavailable` respectively. It never treats the path as a private file, an empty directory or an unmounted repository. It performs no project data access while blocked.
- **WHEN** verified storage is restored and access remains valid
- **THEN** the same logical prefix resolves the retained files. An unassigned or revoked participant has no project route and receives no project-specific status.

### Requirement: Exchange selected revisions across isolation boundaries

The platform SHALL let authorized participants exchange selected text with the versioned thread share and let a thread owner seed an independent project from an explicitly selected immutable revision. Access to both source and destination MUST be current. No implicit synchronization or live cross-thread volume mount is permitted.

#### Scenario: Publish a text revision without clobbering a peer
- **WHEN** a developer imports a shared brief, a peer updates the original and the developer submits an edit against the stale revision
- **THEN** publication reports a conflict and retains both the project copy and current shared text. Re-reading and submitting against the new revision publishes once.

#### Scenario: Review a frozen selection or start another thread
- **WHEN** an owner selects a published project revision for an isolated reviewer or an independent new thread in the same tenant
- **THEN** only the selected regular files are copied. A reviewer sees a read-only baseline and can work separately. Changing the new project cannot change the source. Later source edits, running services, other files and credentials are absent.
- **WHEN** the requester loses source access before copying, uses a foreign tenant or selects an unverified or changed revision
- **THEN** no files or partial destination are exposed.

### Requirement: Bound project traversal and binary reads

Project listing and search SHALL visit at most 2,000 entries per call. Recursive searches MUST skip dependency trees and non-text content by default. Text search MUST inspect at most 10 MiB per call. Each regular file read is limited to 5 MiB and each text or listing response to 32 KiB. Partial results MUST indicate truncation and a way to narrow or continue.

#### Scenario: Inspect a large project without decoding binary artifacts
- **WHEN** a project contains node_modules, a virtual environment, a presentation, a large log and thousands of source files
- **THEN** listing and search stay bounded. Text search skips binary and oversized files. Reading the presentation returns a recoverable binary-file notice. Narrowing to a source file returns its text.

### Requirement: Validate presentation XML safely and accept template-independent printer settings

When validating sandbox-produced `.pptx` archives, the platform SHALL parse all `.xml` and `.rels` members with DTD, entity, and external-reference processing disabled, enforce decompressed byte budgets via bounded streaming reads rather than archive header sizes, and accept bounded non-executable printer-settings parts referenced by the package without requiring a single hardcoded template digest.

#### Scenario: Export a presentation with non-default printer settings and reject XML entity payloads

- **WHEN** a sandbox command generates a valid `.pptx` deck containing a bounded `ppt/printersettings/printersettings1.bin` from a non-default slide template, and separately outputs a `.pptx` containing a `<!DOCTYPE>` / `<!ENTITY>` XML payload or forged uncompressed header size
- **THEN** the valid `.pptx` passes verification and exports cleanly, while the XML entity payload and forged archive size are rejected without entity expansion or unbounded memory allocation.
