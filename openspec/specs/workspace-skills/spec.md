# workspace-skills Specification

## Purpose

Workspace administrators can publish reusable text procedures, and Agent authors can select the exact releases their assistants may read.

## Requirements

### Requirement: Preview and publish text skills

A workspace administrator (`admin`) SHALL be able to upload a ZIP containing one `SKILL.md` with a name, description and instructions, plus optional text references, while all workspace members SHALL be able to view published skill releases read-only. Preview SHALL show the contents before publication. Published releases SHALL be immutable and scoped to the workspace. A rejected upload SHALL leave the catalog unchanged.

#### Scenario: Review a new release

- **WHEN** a workspace administrator (including the default provisioned `owner` when `AGENTOS_PLUGIN_ADMIN` is unset) previews an archive, reads its contents and confirms publication
- **THEN** administrators can select the released skill on Agents, ordinary members can inspect the published release read-only but receive HTTP 403 (`access_denied`) on direct `POST /api/skills/preview` or `POST /api/skills/publish` requests, and a default `owner` with `plugin_admin=false` still receives HTTP 403 on Python wheel uploads. Publishing identical content twice returns the same release.

#### Scenario: Reject an invalid archive

- **WHEN** an upload includes an executable, an unsafe path or lacks required metadata
- **THEN** the UI reports the error and offers no publish action for the upload. Missing manifests, invalid folder layouts and unsupported files have distinct localized messages.
- **AND** the upload error is visible within the form. The administrator can use the account menu with a pointer and switch languages while the error is displayed.

#### Scenario: Preview a skill compressed with macOS Finder

- **WHEN** an administrator previews a valid skill bundled with Finder's .DS_Store files and AppleDouble sidecars under __MACOSX
- **THEN** the preview and release digest match the same skill packaged without those entries. Archive size, entry count and path safety checks still apply.

### Requirement: Select skills on Agent versions

The Agent creation and editing forms SHALL allow workspace administrators (`admin`) to select multiple skills and explicit skill releases when saving Agent versions, while ordinary members can view each Agent's bound skill releases read-only. Publishing a new skill release SHALL preserve all prior Agent version selections.

#### Scenario: Upgrade one Agent

- **WHEN** a workspace administrator selects a new skill release on an existing Agent and any member starts another thread
- **THEN** the new thread uses the selected release. An older thread continues with its bound version on any Worker.

### Requirement: Read selected procedures on demand

With `files_read` (`read_file`) enabled, the Worker SHALL mount the executing Agent version's bound skill releases under `/skills/main/<name>/SKILL.md` (shared read-only with the built-in `general-purpose` helper when `collaboration` is enabled) and allow reading instructions and packaged reference files on demand via `read_file`. Skill mounts SHALL be read-only, grant no business tools, and deny paths outside that version's selected releases.

#### Scenario: Read a reference for the current task

- **WHEN** an Agent needs a selected procedure and reads `/skills/main/<name>/SKILL.md` and its packaged reference file via `read_file`
- **THEN** the Worker returns the pinned release text, records the read receipt on the run, rejects write or edit operations under `/skills/`, and refuses paths outside that Agent version's selected releases.

#### Scenario: Enforce per-agent skill read isolation across subagents

- **WHEN** a main Agent binds skill release A under `/skills/main/` and delegates to its built-in `general-purpose` helper
- **THEN** both the main Agent and `general-purpose` can read `/skills/main/...` while receiving permission denied on any write, edit, patch, or delete under `/skills/` or any legacy `/skills/sub-.../` path.

#### Scenario: Keep selections while file reads are disabled

- **WHEN** an administrator saves a pinned skill while clearing `files_read`
- **THEN** the editor shows the missing dependency and preserves the release. The executing version cannot load or search the skill's contents. Re-enabling `files_read` for a later version restores that release without changing earlier threads.
