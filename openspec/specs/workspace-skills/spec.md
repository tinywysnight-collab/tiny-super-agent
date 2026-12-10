# workspace-skills Specification

## Purpose

Workspace administrators can publish reusable text procedures, and Agent authors can select the exact releases their assistants may read.

## Requirements

### Requirement: Preview and publish text skills

A plugin administrator SHALL be able to upload a ZIP containing one SKILL.md with a name, description and instructions, plus optional text references. Preview SHALL show the contents before publication. Published releases SHALL be immutable and scoped to the workspace. A rejected upload SHALL leave the catalog unchanged.

#### Scenario: Review a new release

- **WHEN** an administrator previews an archive, reads its contents and confirms publication
- **THEN** workspace authors can select the released skill. Publishing identical content twice returns the same release.

#### Scenario: Reject an invalid archive

- **WHEN** an upload includes an executable, an unsafe path or lacks required metadata
- **THEN** the UI reports the error and offers no publish action for the upload. Missing manifests, invalid folder layouts and unsupported files have distinct localized messages.
- **AND** the upload error is visible within the form. The member can use the account menu with a pointer and switch languages while the error is displayed.

#### Scenario: Preview a skill compressed with macOS Finder

- **WHEN** an administrator previews a valid skill bundled with Finder's .DS_Store files and AppleDouble sidecars under __MACOSX
- **THEN** the preview and release digest match the same skill packaged without those entries. Archive size, entry count and path safety checks still apply.

### Requirement: Select skills on Agent versions

The creation and editing forms SHALL support multiple skills and explicit release selection. Agent authors SHALL be able to use published releases without permission to publish. Publishing an update SHALL preserve all prior selections.

#### Scenario: Upgrade one Agent

- **WHEN** an author selects a new skill release on an existing Agent and starts another thread
- **THEN** the new thread uses the selected release. An older thread continues with its bound version on any Worker.

### Requirement: Read selected procedures on demand

The Worker SHALL initially expose names and descriptions of selected releases and allow reading their instructions and packaged references when relevant. A skill SHALL grant no tools or access to other releases.

#### Scenario: Read a reference for the current task

- **WHEN** an Agent needs the selected procedure and requests its referenced text file
- **THEN** the Worker returns the pinned text, records the read on the run and refuses files outside that Agent's selection.
