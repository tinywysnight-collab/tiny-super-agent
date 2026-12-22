## MODIFIED Requirements

### Requirement: Upgrade and remove an application release safely

Operators SHALL have a documented upgrade, compatibility check, recovery and removal procedure. Application release operations MUST preserve external database state and operator-managed credentials. Database restore decisions MUST be explicit.

#### Scenario: Upgrade and roll back compatible revisions

- **WHEN** an operator upgrades a workspace with an unanswered question to a compatible release and rolls the application back
- **THEN** the previous image and settings can run against the retained schema. The original thread accepts its answer once and saved model access still works. A persistent schema generation must match the release compatibility metadata. Unknown or incompatible generations stop preflight and the corresponding Helm hook before workload replacement. API and Worker startup also refuse unsupported schemas.

#### Scenario: Reinstall after uninstall

- **WHEN** an operator removes the application release and reinstalls using the same schema and Secrets
- **THEN** application resources are removed, operator-owned dependencies survive, and the original workspace reopens with its history and no duplicate account. Retained installation requires a compatible ready generation marker (whether originally recorded by `bootstrap` or a historical `import`).
