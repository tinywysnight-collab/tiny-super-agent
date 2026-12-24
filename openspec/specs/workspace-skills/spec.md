# workspace-skills Specification

## Purpose

Workspace administrators can publish reusable text procedures, and Agent authors can select the exact releases their assistants may read.

## Requirements

### Requirement: Preview and publish text skills

A workspace administrator (`admin`) SHALL be able to upload a ZIP containing one `SKILL.md` with a name, description and instructions, plus optional text references, supported script source and dependency files, while all workspace members SHALL be able to view published skill releases read-only. Preview SHALL show the contents before publication. Published releases SHALL be immutable and scoped to the workspace. A rejected upload SHALL leave the catalog unchanged.

#### Scenario: Review a new release

- **WHEN** a workspace administrator (including the default provisioned `owner` when `AGENTOS_PLUGIN_ADMIN` is unset) previews an archive, reads its contents and confirms publication
- **THEN** administrators can select the released skill on Agents, ordinary members can inspect the published release read-only but receive HTTP 403 (`access_denied`) on direct `POST /api/skills/preview` or `POST /api/skills/publish` requests, and a default `owner` with `plugin_admin=false` still receives HTTP 403 on Python wheel uploads. Publishing identical content twice returns the same release.

#### Scenario: Reject an invalid archive

- **WHEN** an upload includes a binary, an executable file mode, an unsafe path or lacks required metadata
- **THEN** the UI reports the error and offers no publish action for the upload. Missing manifests, invalid folder layouts and unsupported files have distinct localized messages.
- **AND** the upload error is visible within the form. The administrator can use the account menu with a pointer and switch languages while the error is displayed.

#### Scenario: Preview a skill compressed with macOS Finder

- **WHEN** an administrator previews a valid skill bundled with Finder's .DS_Store files and AppleDouble sidecars under __MACOSX
- **THEN** the preview and release digest match the same skill packaged without those entries. Archive size, entry count and path safety checks still apply.

#### Scenario: Preview the complete PPTX bundle
- **WHEN** an administrator uploads the example PPTX Skill with its two Python scripts and requirements file
- **THEN** preview shows every accepted path and its text, marks script files for review and publishes an immutable digest covering all files. A changed script after preview fails publication against the old digest. Preview and publish never execute the contents.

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

### Requirement: Prepare version-pinned Skill scripts in the assigned environment

The catalog SHALL accept UTF-8 Python and JavaScript source under `scripts/` and root dependency declarations in addition to existing text files. The authorized release MUST be available read-only at its discovered path. The command runner SHALL support ordinary documented commands with relative script paths from that root. Skill binding alone MUST NOT supply execution, network or dependency privileges.

#### Scenario: Read a script bundle on a disabled deployment
- **WHEN** a file-authorized Agent with the pinned PPTX Skill and no project receives a request to summarize the procedure on a disabled generation-2 deployment
- **THEN** the Worker claims the turn. The Agent can read SKILL.md, requirements.txt and the bound script as read-only virtual text and respond without provisioning a mount in OpenSandbox. The model cannot invoke execute or install dependencies.

#### Scenario: Use the pinned release without rebuilding an image
- **WHEN** a permitted Agent reads the pinned SKILL.md, invokes a script's help, installs its declared dependencies and generates a deck after a newer Skill was published
- **THEN** the original version runs through `execute` using the same image. Instructions, scripts and dependency files stay unchanged. Rebuilt sandboxes can repeat the declared setup. No additional script tool or platform manifest is required.

#### Scenario: Fail closed during preparation
- **WHEN** a user supplies an unsafe archive, a peer requests an unbound release or a package source is denied
- **THEN** the platform rejects the unsafe archive, withholds unauthorized files or reports the denied dependency as applicable. It never silently changes the pinned Skill, widens access or installs packages on the Worker.

#### Scenario: Enforce source locations, dependency formats and upload limits
- **WHEN** a release contains non-executable UTF-8 .py, .js, .mjs or .cjs files under scripts at any safe depth, including scripts/lib/helper.py, and valid package.json or package-lock.json objects at the bundle root
- **THEN** preview preserves canonical relative paths and accepts the bundle subject to existing archive limits.
- **WHEN** script source appears outside scripts, JSON appears outside the two root names, JSON is malformed or has a non-object root, or expanded content exceeds 2 MiB
- **THEN** preview returns HTTP 422 with a localized reason. A streamed request over 2 MiB returns HTTP 413 before archive parsing. Neither failure creates a release.
