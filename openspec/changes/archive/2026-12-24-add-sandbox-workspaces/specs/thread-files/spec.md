# Spec Delta

## MODIFIED Requirements

### Requirement: Deliver immutable files inside the current thread

An authorized main Agent SHALL use `export_file(path)` to deliver a bounded snapshot of an ordinary supported text file (from its private working root or the thread's `/shared/` directory), a validated generated image or a validated project deliverable as a downloadable thread file. Access MUST follow current thread visibility rules, rejecting protected sources, oversized output and URLs, and keeping delivered snapshots immutable.

#### Scenario: Turn a data attachment into a downloadable report

- **WHEN** a member attaches a CSV containing `A,7` and `B,11`, asks for a Markdown total, then asks the Agent to edit the working copy
- **THEN** the Agent can read the text via `read_file`, deliver a report containing 18 and change its working file. The original download still contains 18 after refresh, while an unauthorized member cannot retrieve it.

#### Scenario: Deny a protected export and retry with a working file

- **WHEN** an Agent tries to export a skill, raw receipt, another scope's file or a remote URL and then exports its own valid text report
- **THEN** only the valid snapshot appears in the thread, with a safe display name and download disposition. No public link or external upload is created.

#### Scenario: Export a collaborative /shared/ report after peer edits

- **WHEN** `@architect` writes `/shared/summary.md`, `@security-reviewer` updates `/shared/summary.md` via `apply_patch`, and `@architect` calls `export_file("/shared/summary.md")` before editing `/shared/summary.md` again
- **THEN** the exported thread download captures the exact post-review bytes at export time, later mutations to `/shared/summary.md` leave the downloaded artifact unchanged, and each file mutation and export records attributable receipts under its executing Agent's run.

#### Scenario: Deliver a project presentation and its proof
- **WHEN** an authorized main Agent exports a validated project PPTX and PDF, then revises the source file or recycles the sandbox
- **THEN** the current thread retains the exact two delivered snapshots under its existing download checks. Replaying an acknowledged call creates no duplicate. Neither working copies nor preview images are published implicitly.

#### Scenario: Reject an unsafe project export
- **WHEN** a caller targets a symlink, foreign scope, invalid or disguised file, unsupported format, path outside the assigned project, file exceeding 5 MiB, changed source during capture or expired lease
- **THEN** no snapshot is published, the source stays intact and the caller receives a safe reason. A valid corrected file can be submitted in a new call.

## ADDED Requirements

### Requirement: Stage authorized input copies without exposing virtual roots

Staging attachments or generated media as project inputs SHALL require explicit selection, current authorization and a successful scoped read of each source. Shared text staging SHALL use the reader's checkpointed revision. Staging MUST preserve the original, media restrictions and read evidence. A text-extraction-only grant MUST NOT be upgraded into raw PDF access. An entire virtual root, checkpoint or receipt tree MUST NOT be mounted for convenience.

#### Scenario: Stage selected files and preserve originals
- **WHEN** an Agent with effective read access selects two allowed inputs with equal display names and a generated image in its own scope
- **THEN** independent input paths are returned and record their source identities. Editing project copies never changes an original. A later unauthorized attempt to stage a peer's generated image, unbound upload or raw restricted PDF transfers nothing.

### Requirement: Read project previews within the active media grant

An authorized project `read_file` SHALL validate the captured bytes of PNG, JPEG and PDF files before applying current model media settings. It MUST bind delivery to a successful scoped read and MUST NOT publish, create a thread file, accept markers in untrusted content or supply unsupported raw media.

#### Scenario: Inspect a rendered deck without widening access
- **WHEN** the Agent reads each rendered slide PNG and a PDF on a compatible connection
- **THEN** each read has a distinct receipt and delivers that verified revision to the model. No upload or download is created. An extraction-only connection receives bounded PDF text only.
- **WHEN** media is disabled, a file exceeds the byte, pixel or page limit, a marker is forged, a read is replayed under another scope or authorization expires before delivery
- **THEN** the model receives no unauthorized bytes or derived text. The reader gets a safe limitation or stale reference notice. Ordinary marker-like text remains text.
