# Spec Delta

## ADDED Requirements

### Requirement: Configure per-version tool approval policies

Each Agent version SHALL persist an `approval_policy` (`none`, `external_writes`, or `sandbox_and_writes`, defaulting to `none`). Administrators MAY configure `approval_policy` when creating or updating an Agent (`POST /api/agents`, `PUT /api/agents/{id}`), and Workers SHALL enforce the version's pinned `approval_policy` across both the main Agent and its built-in `general-purpose` helper without affecting earlier threads.

#### Scenario: Gate external writes or sandbox mutations by Agent version policy

- **WHEN** an administrator configures one Agent version with `approval_policy="external_writes"` and another version with `approval_policy="sandbox_and_writes"` while keeping existing Agents at the default `approval_policy="none"`
- **THEN** `GET /api/agents` exposes `approval_policy` on every Agent, `approval_policy="none"` executes authorized tools without extra prompts, `approval_policy="external_writes"` pauses non-read-only external and MCP operations before execution while allowing read-only operations to run directly, and `approval_policy="sandbox_and_writes"` additionally gates `execute`, `write_file`, `edit_file`, `delete`, `apply_patch`, and `generate_image`.
