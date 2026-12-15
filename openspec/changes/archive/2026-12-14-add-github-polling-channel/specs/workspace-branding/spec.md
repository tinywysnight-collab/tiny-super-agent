# workspace-branding Specification

## MODIFIED Requirements

### Requirement: Group sidebar navigation into Workspace, Platform, and Personal sections

The signed-in sidebar SHALL organize navigation links into three localized sections visible to all authenticated members: **Workspace** (Conductor, Tasks, Agents), **Platform** (Channels, Models, MCP Servers, Skills, Plugins), and **Personal** (Personal Settings). The Personal Settings page (`#settings`) SHALL provide interface language selection, personal-level MCP credential management, and account identity with sign-out.

#### Scenario: Navigate grouped sections as an ordinary member or administrator

- **WHEN** an ordinary member or an administrator signs in and views the sidebar in English or Simplified Chinese
- **THEN** both accounts see the localized **Workspace**, **Platform** (including **Channels**), and **Personal** navigation groups in the same order, can open every Platform page (read-only for ordinary members, with Channels filtered to their YAML-authorized repositories; editable for workspace administrators on Channels, Agents, Models, MCP Servers, and Skills, and editable for `plugin_admin` on Plugins), and can open **Personal Settings** to change language or manage their own personal MCP connections.

### Requirement: Keep the account menu provider-neutral

The account menu SHALL NOT contain an action bound to one provider. Personal preferences and personal credential management SHALL be reached through a generic Personal Settings entry (`#settings`) alongside the language selector and sign-out action, presented as distinct tiers with the shared control gap.

#### Scenario: A workspace with no GitHub connection

- **WHEN** a user opens the account menu in a workspace that has no GitHub connection configured
- **THEN** no GitHub-specific action is shown, and activating Personal Settings opens `#settings`

#### Scenario: Manage interim polling from Connections

- **WHEN** a member opens Personal Settings (`#settings`) and Platform Channels (`#channels`)
- **THEN** personal-level MCP execution connections (`bearer` and `oauth`) are managed in Personal Settings without retired personal GitHub Sync controls, while repository event polling is managed separately under Platform Channels
- **AND** the account menu remains provider-neutral

#### Scenario: The menu tiers are distinct

- **WHEN** a user opens the account menu
- **THEN** the language selector, Personal Settings, and sign-out are visually distinct, separated by the shared gap, and each action has a visible control boundary
