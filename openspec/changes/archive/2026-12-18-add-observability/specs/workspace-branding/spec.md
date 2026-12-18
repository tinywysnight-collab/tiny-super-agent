# workspace-branding Specification

## MODIFIED Requirements

### Requirement: Group sidebar navigation into Workspace, Platform, and Personal sections

The signed-in sidebar SHALL organize navigation links into three localized sections visible to all authenticated members: **Workspace** (Conductor, Tasks, Agents), **Platform** (Observability, Channels, Models, MCP Servers, Skills, Plugins), and **Personal** (Personal Settings). The Personal Settings page (`#settings`) SHALL provide interface language selection, personal-level MCP credential management, and account identity with sign-out.

#### Scenario: Navigate grouped sections as an ordinary member or administrator

- **WHEN** an ordinary member or an administrator signs in and views the sidebar in English or Simplified Chinese
- **THEN** both accounts see the localized **Workspace**, **Platform** (including **Observability** at `#observability` and **Channels** at `#channels`), and **Personal** navigation groups in the same order, can open every Platform page (read-only for ordinary members, with Channels and Observability Channel rows filtered to their YAML-authorized repositories; editable for workspace administrators on Channels, Agents, Models, MCP Servers, and Skills, and editable for `plugin_admin` on Plugins), and can open **Personal Settings** to change language or manage their own personal MCP connections while preserving current thread, trace drawer expansion, and unsent drafts.
