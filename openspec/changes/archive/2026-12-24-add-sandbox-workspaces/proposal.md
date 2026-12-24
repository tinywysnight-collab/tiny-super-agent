# Proposal

## Why

Agents can exchange text and read pinned procedures, but they cannot run a project, hand a running service to a teammate, or return a checked PowerPoint deck. Local OpenSandbox trials verified these building blocks separately. The missing product behavior is a controlled connection between a thread, durable project files and disposable execution.

## What Changes

- Offer one opt-in Ubuntu profile. Let an administrator grant execution on an Agent version and let a thread assign eligible participants to a dedicated project, one shared project or no project.
- Run commands through one `execute` tool in OpenSandbox on gVisor. Preserve files on a project volume across Worker replacement and idle recycling. Serialize changes, release ownership on waits and prevent replay after uncertain writes.
- Keep existing virtual roots and add a distinct project root. Transfer selected inputs, keep published copies immutable and support isolated review of a chosen revision.
- Allow reviewed script source and dependency declarations in immutable Skills. Use the general image with LibreOffice and Chinese fonts, install Python or Node dependencies on demand and support validated PPTX and PDF downloads.
- Add localized configuration, roster, state, recovery and evidence surfaces. Keep deployment optional and use separate network rules for cached public packages and approved HTTPS destinations.

## Capabilities

### New Capabilities

- `sandbox-workspaces` — Thread assignment, project files, revisions, retention and access boundaries.
- `sandbox-execution` — Command authority, instance lifecycle, exclusive access, handoff and recovery.

### Modified Capabilities

- `agent-configuration` — Separate execution opt-in from the existing five capability groups.
- `agent-context` — Match command discovery to actual authority and expose safe project and grading evidence.
- `multi-agent-threads` — Persist participant assignments and constrain shared access.
- `peer-result-waits` — Release workspace ownership on suspension and revalidate on resume.
- `workspace-skills` — Publish, pin and read script bundles without granting execution or requiring a sandbox Worker for text access.
- `watchdog` — Limit pre-model interruption to the originating sandbox Run and preserve assigned project errors during path checks.
- `thread-files` — Import eligible inputs and publish checked project files.
- `postgresql-storage` — Persist and fence workspace assignments, instance lifetimes, queue requirements and operation receipts.
- `kubernetes-deployment` — Enable the optional OpenSandbox connection, local volumes and Squid policies.
- `interface-localization` — Localize the new controls, status and error paths.

## Impact

Deployment requires a drained migration to schema generation 2 even when execution stays disabled. Routine rollback uses a compatible disabled generation-2 release. It preserves queued work admitted for a sandbox Worker while allowing ordinary turns and read-only Skill use. Returning to generation 1 requires offline recovery.

Affects the Agent editor, task composer, thread sidebar, file delivery, API, PostgreSQL migrations, Worker tool routing, dependency lock, deployment chart and operator tests. Existing versions and installations stay disabled by default. The general image and PPTX example are available for integration testing. This change excludes a custom controller, per-Skill images, a dependency compatibility catalog, private Git credentials, live cross-thread mounts, VM snapshots and a general-purpose file browser.
