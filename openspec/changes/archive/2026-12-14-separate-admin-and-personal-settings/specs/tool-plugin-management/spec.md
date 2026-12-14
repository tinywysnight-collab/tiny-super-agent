# tool-plugin-management Specification

## MODIFIED Requirements

### Requirement: Plugin administrator uploads tool packages

The configured `AGENTOS_PLUGIN_ADMIN` account MUST be able to upload Python wheels, inspect per-Worker installs, and retry failures on the Plugins page, while all workspace members SHALL be able to view published plugin summaries read-only without Worker diagnostics or upload/retry controls. Target Workers fetch, install, and load uploaded wheels without restarting. Management mutations require `plugin_admin` authorization, localized in English and Simplified Chinese.

#### Scenario: Upload once and see the deployment targets

- **WHEN** two Workers are serving on one machine with separate IDs and Python plugin environments and the plugin administrator uploads a wheel containing a time-zone conversion tool once
- **THEN** the management page shows the package name, version, both target Workers and the ready count. Installation progress updates automatically. Switching languages keeps the same rollout in view.

#### Scenario: An ordinary account requests administrative operations directly

- **WHEN** an ordinary signed-in account (`plugin_admin=false`) opens the Plugins page or directly requests a package upload or an installation retry
- **THEN** the Plugins page renders a read-only summary of plugin releases without upload or retry controls or raw Worker error strings, and the server rejects `POST /api/plugins` and `POST /api/plugins/{digest}/retry/{worker_id}` with HTTP 403 (`access_denied`), leaving packages, installation tasks and the tool catalog unchanged.
