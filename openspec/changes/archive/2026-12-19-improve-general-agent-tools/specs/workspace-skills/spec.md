# Workspace skills

## MODIFIED Requirements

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
