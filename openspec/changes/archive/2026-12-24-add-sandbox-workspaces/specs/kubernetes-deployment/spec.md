# Spec Delta

## ADDED Requirements

### Requirement: Connect Workers to an optional isolated execution provider

Sandbox integration SHALL default off and use operator-provided configuration and existing Secret references for authorized Workers. The API and Workers MUST retain their existing lack of Kubernetes API privileges. The supported local profile SHALL use OpenSandbox with gVisor, bounded compute and a disposable Ubuntu root with LibreOffice, CJK fonts and PDF rendering tools.

#### Scenario: Enable or disable the local integration
- **WHEN** a deployment has no integration, an invalid provider configuration or an unavailable runtime
- **THEN** normal chat remains usable with the integration disabled. An invalid enabled configuration is rejected or shows an unavailable sandbox feature. No shell falls back to the host or a weaker runtime. Disabling access preserves project data.

#### Scenario: Inspect the running environment
- **WHEN** an authorized project starts on the local profile
- **THEN** runtime evidence confirms gVisor, non-privileged execution, UID 0 inside the sandbox, resource limits, a dedicated local claim and no host control socket, arbitrary host path, service account token or AgentOS secrets. LibreOffice can render Chinese slides without apt installation.

### Requirement: Restrict outbound access and reuse public downloads

Network enforcement SHALL deny direct external and unrelated internal access. Only approved workloads may access the internal apt, pip and npm download endpoints. A separate HTTPS proxy grant MUST gate allowlisted destinations such as public GitHub. The cache SHALL retain eligible public artifacts on a local volume separate from projects and preserve TLS and package verification.

#### Scenario: Exercise permitted and denied destinations
- **WHEN** an authorized sandbox installs packages with ordinary commands and attempts direct egress, an unlisted destination, a private service and a public Git clone
- **THEN** installs use approved endpoints. Direct and disallowed attempts fail. The allowed clone works only through the separately granted proxy. An unassigned workload cannot reach either proxy. Revocation closes existing access before reuse.

#### Scenario: Replace the package proxy
- **WHEN** the operator warms known cacheable deb, wheel and npm tarball files, replaces the proxy Pod on the same node retaining its claim and requests those files from a new sandbox
- **THEN** the proxy log confirms package hits with matching digests. Index revalidation is allowed. Authenticated requests and uploads are denied, and no sandbox can mount the cache volume.

### Requirement: Gate sandbox-capable schema upgrades and rollback

The sandbox-capable release SHALL use schema generation 2 with runtime support limited to generation 2. Compatible generation-2 releases SHALL permit feature-disabled rollback while preserving durable state. Crossing from generation 1 requires a separate drained migration. A generation-1 binary MUST never claim work on an upgraded schema.

#### Scenario: Migrate a drained deployment explicitly
- **WHEN** the operator stops all writers and runs `agentos init --migrate-generation-2` with the generation-2 image on a backed-up ready generation-1 schema
- **THEN** the isolated migration preserves the origin and data, rolls back atomically on failure and becomes a verified no-op on repeat success. Missing, ambiguous, incomplete or unsupported markers fail closed.
- **AND** startup and Helm hooks cannot select this mode. Combining it with any other initialization flag fails before database changes.

#### Scenario: Refuse an incompatible rollback with queued work
- **WHEN** the enabled release queues work with an active project assignment, with and without a script Skill, and separate work with only a script Skill, then the operator tries generation 1 and rolls back to a compatible disabled generation-2 release
- **THEN** preflight, Helm admission and direct old binary startup reject generation 1 against the ready generation-2 schema. After the drain, disabled Workers leave the two project-targeted Runs queued without attempts. They claim the unassigned Run and ordinary new turns, including a follow-up submitted while disabled in another previously assigned thread. These turns have no execution access.
- **AND** on re-enablement a capable Worker rechecks the original binding and current authority before using either queued project. No pinned Skill alone can force a queue hold.

### Requirement: Bind package defaults to the approved image revision

The approved profile SHALL identify one matching set of package Service address, trusted certificate fingerprint and image digest. A mismatch MUST block activation. Rotating the address or certificate requires a matching rebuilt image and a tested revision.

#### Scenario: Verify an isolated package route
- **WHEN** the operator pairs a trial-only package Service with a global image, then with its dedicated rebuilt image
- **THEN** the mismatch fails preflight. Ordinary apt, pip and npm requests from the valid revision appear only in that trial's proxy logs, including after replacing its Pod behind the same Service.
