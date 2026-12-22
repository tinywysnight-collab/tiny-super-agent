# workspace-skills Specification Delta

## MODIFIED Requirements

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
