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

With file reads enabled, the Worker SHALL mount each executing Agent or specialist subagent's bound releases under its isolated `/skills/<scope>/<name>/SKILL.md` path and allow reading its instructions and packaged reference files on demand via `read_file`. Skill mounts SHALL be read-only, SHALL grant no business tools, and SHALL deny reads across different Agents' skill scopes or unselected releases.

#### Scenario: Read a reference for the current task

- **WHEN** an Agent needs a selected procedure and reads `/skills/<scope>/<name>/SKILL.md` and its packaged reference file via `read_file`
- **THEN** the Worker returns the pinned release text, records the read receipt on the run, rejects write or edit operations under `/skills/`, and refuses paths outside that Agent version's selected releases.

#### Scenario: Enforce per-agent skill read isolation across subagents

- **WHEN** a parent Agent binds skill release A under `/skills/main/` and delegates to a specialist subagent that binds skill release B under `/skills/sub-<agent_id>/`
- **THEN** the parent Agent can read `/skills/main/...` but receives permission denied when attempting `read_file`, `ls`, `glob`, or `grep` on `/skills/sub-<agent_id>/...`, and the specialist subagent can read `/skills/sub-<agent_id>/...` while receiving permission denied on `/skills/main/...`.

#### Scenario: Keep selections while file reads are disabled

- **WHEN** an administrator saves a pinned skill while clearing `read_file`
- **THEN** the editor shows the missing dependency and preserves the release. The executing version cannot load or search the skill's contents. Re-enabling reads for a later version restores that release without changing earlier threads.
