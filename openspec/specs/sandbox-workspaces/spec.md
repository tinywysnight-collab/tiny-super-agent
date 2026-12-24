# sandbox-workspaces Specification

## Purpose

A thread can retain project files across disposable sandboxes and let selected participants collaborate without exposing private Agent state or other projects.

## Requirements

### Requirement: Own project data independently of compute

A SandboxWorkspace SHALL belong to exactly one thread in one tenant and pin one authorized general profile revision. It MUST have a distinct project volume on first use. Recycling compute SHALL retain project data. Deleting project data SHALL require separate owner confirmation and a stopped instance.

#### Scenario: Recycle and reopen a project
- **WHEN** an owner recycles a quiescent project with source, a lockfile, an installed system package, temporary dependencies and a local HTTP service
- **THEN** the next authorized use reports a new instance with the same source and lockfile, a clean installation environment and no previous service. The pinned image and Skill releases remain stable.

#### Scenario: Lose or delete a volume
- **WHEN** a previously provisioned volume is missing or its binding cannot be verified
- **THEN** reopening fails visibly without creating an empty replacement. An owner can retry after restoration or confirm deletion. Deletion blocks further access, reports pending or failed cleanup until confirmed and preserves existing thread downloads.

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
