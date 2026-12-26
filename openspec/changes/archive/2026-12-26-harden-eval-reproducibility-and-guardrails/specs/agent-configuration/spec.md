# Spec Delta

## MODIFIED Requirements

### Requirement: Configure per-version tool approval policies

Each Agent version SHALL persist an `approval_policy` (`none`, `external_writes`, or `sandbox_and_writes`, defaulting to `none`) enforced by Workers across the main Agent and built-in `general-purpose` helper without affecting earlier threads. When non-read-only external tools are selected in the Agent editor while `approval_policy` is `none`, the UI SHALL display a localized inline risk advisory with a one-click switch to `external_writes`.

#### Scenario: Gate external writes or sandbox mutations by Agent version policy

- **WHEN** an administrator configures one Agent version with `approval_policy="external_writes"` and another version with `approval_policy="sandbox_and_writes"` while keeping existing Agents at the default `approval_policy="none"`
- **THEN** `GET /api/agents` exposes `approval_policy` on every Agent, `approval_policy="none"` executes authorized tools without extra prompts, `approval_policy="external_writes"` pauses non-read-only external and MCP operations before execution while allowing read-only operations to run directly, and `approval_policy="sandbox_and_writes"` additionally gates `execute`, `write_file`, `edit_file`, `delete`, `apply_patch`, and `generate_image`.

#### Scenario: Warn and offer external-write approval in the Agent editor

- **WHEN** an administrator opens `#new` or `#edit/{id}` in English or Simplified Chinese with `approval_policy="none"`, checks a non-read-only external MCP or plugin tool (while entering unsaved name and instructions edits), and then clicks the advisory's one-click switch to `external_writes` (or unchecks all non-read-only external tools)
- **THEN** selecting a non-read-only external tool under `approval_policy="none"` immediately reveals the localized inline risk advisory (`data-approval-write-warning`) without losing input focus or unsaved draft values, read-only MCP tools and MCP resources do not trigger the warning, and switching `approval_policy` to `external_writes` (via the one-click action or selector) or clearing non-read-only external tools hides the warning while preserving API compatibility for `approval_policy="none"`.
