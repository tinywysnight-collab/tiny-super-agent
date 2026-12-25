# kubernetes-deployment Specification

## Purpose

Operators can install, verify, scale, upgrade and remove an AgentOS release on Kubernetes while preserving workspace data and the existing execution guarantees.

## Requirements

### Requirement: Deliver a runnable release

One versioned Linux image SHALL run initialization, the API with the live UI, and the Worker. Each bundle MUST include a loadable image archive, packaged Helm chart, source revision, platform, image ID, current and supported schema generations and checksums. Separate output directories MUST preserve both bundles for rollback. The image MUST use locked dependencies and exclude local configuration, runtime data, credentials, fixtures and development tools.

#### Scenario: Build and import the release on minikube

- **WHEN** an operator builds the documented revision for the cluster architecture and imports the resulting archive into a clean minikube profile without a registry
- **THEN** the operator can verify the checksums, install the packaged chart and run all three commands with the same image. The application runs as a non-root user without the source checkout, a shared application disk or access to the container engine.

#### Scenario: Detect an unusable release before rollout

- **WHEN** the archive checksum differs, the platform is incompatible or the specified local image is absent
- **THEN** the release check identifies the mismatch or missing image and reports failure. No successful rollout is reported and the local profile cannot silently pull another build.

### Requirement: Separate test, development and acceptance environments

The local deployment SHALL use exactly ten reusable test slots named `test-1` through `test-10` plus separate `dev` and `uat` namespaces. Provisioning MUST create only missing namespaces and leave existing namespaces intact. Releases SHALL use namespace-local configuration and Secrets. Tests MUST use disposable schemas in `agentos_test`. Development and UAT SHALL use `agentos_dev` and `agentos_uat` respectively. The release and test harness MUST NOT own or delete namespaces.

#### Scenario: Allocate two test environments concurrently

- **WHEN** two operators or worktrees start test sessions on the same cluster, including an attempt to reserve the same slot
- **THEN** each successful session owns a different test namespace and schema until cleanup. A collision cannot overwrite resources. When all ten are busy allocation fails clearly without creating another namespace or falling back to development or UAT.

#### Scenario: Protect long-lived environments and neighboring trials

- **WHEN** an operator targets `dev`, `uat`, an unknown context, an unlisted namespace, a mismatched database or another session's test slot with test setup or cleanup
- **THEN** the operation stops before changing application data or resources. Valid cleanup removes only the caller's trial resources, releases the reservation last and preserves all twelve namespaces, unrelated workloads and operator-owned data.

### Requirement: Install a workspace from explicit configuration

The chart SHALL deploy a separately scalable API and Worker tier using the same PostgreSQL database, non-public schema and stable credential key. It MUST use existing Secret references for sensitive values. The operator SHALL retain ownership of the database and Secrets. The default installation MUST expose only the API through an internal Service and require no Kubernetes API access from application Pods.

#### Scenario: Initialize an empty workspace and restart it

- **WHEN** an operator installs with an empty dedicated schema and a bootstrap account, then replaces both API and Worker Pods
- **THEN** exactly one initial workspace and owner exist. The original login, Agent versions, encrypted connection, messages, shared files and pending question remain usable. Only the initial installation Job receives the bootstrap password. Runtime Pods and upgrade Jobs do not receive it. Removing its Secret after seeding does not invalidate the login or prevent a later upgrade or reinstall with bootstrap disabled.

#### Scenario: Reject missing or unsafe configuration

- **WHEN** a required Secret reference or key is missing, the database URI is missing or empty, the bootstrap password is empty on explicit bootstrap, the credential key is empty or malformed, the database is unreachable during initialization, or the schema is public or conflicts with the DSN search path
- **THEN** installation fails visibly before new replicas can serve traffic or claim work. An empty bootstrap password identifies the missing field before database access. Without explicit bootstrap, initialization rejects missing or incomplete targets without creating a schema, applying DDL or seeding. No default local database or generated replacement credential is used. After correction a failed first install can be removed and retried without losing dependencies or duplicating seed records. Rendered resources, release values, probe bodies and diagnostic logs exclude secret values.

#### Scenario: Use the workspace through a supported endpoint

- **WHEN** a member signs in through local port forwarding or an explicitly configured TLS ingress and submits a task
- **THEN** the live UI, API, authenticated WebSocket and downloads work through the same origin. The member can see a completed reply, actual tool evidence for a tool-using task and reported usage. An unauthenticated client cannot read the thread or its stream. The Worker has no public endpoint. TLS ingress requires explicit trusted proxy sources. Only those sources can supply the forwarded scheme for HTTP and WebSocket origin checks. Port forwarding alone trusts only loopback.

### Requirement: Operate independent workloads

Operators SHALL be able to configure resource requests, limits, replica counts and shutdown grace by role. Health signals MUST distinguish availability for work from process liveness. Each Worker MUST identify its own instance. Replication SHALL retain the existing queue, permission, checkpoint and heartbeat semantics.

#### Scenario: Scale Workers while the API continues serving

- **WHEN** the operator scales standalone Workers from one to two, runs a parallel review with a dependent summary, then drains the pool to zero
- **THEN** the reviews can overlap on separate Workers and the summary starts once after both complete. The API continues serving history. Newly submitted work remains queued until a Worker is available. Scaling Workers alone does not roll the API.

#### Scenario: Distinguish a dependency outage from a stalled process

- **WHEN** the test database becomes unavailable or stops responding after startup with an active WebSocket and standalone or managed Workers, then recovers
- **THEN** affected instances stop reporting readiness. The API and Workers stay live without restarts. Managed Workers suspend claims on transport errors and server failures until eligibility is restored. Probes do not execute model requests or mutate the workspace. The service becomes available again after recovery.

#### Scenario: Replace a managed plugin Worker

- **WHEN** a managed Worker with a published test tool is replaced with an empty plugin directory
- **THEN** the replacement registers with its assigned identity, reloads published tools before claiming eligible work and serves a successful tool call. No two configured replicas share one identity or writable plugin directory. Duplicate identities and mismatched token mappings fail validation. Distribution requires verified HTTPS to an approved Service in the same namespace. With ingress disabled, the configured plugin administrator can publish through the API, managed Workers verify the internal TLS endpoint and external calls retain their usual public trust roots.

### Requirement: Preserve work through replacement

The release SHALL deliver termination signals to the existing Worker drain path and preserve database-backed recovery after abrupt loss. Only an active lease MAY publish a result. Recovery MUST respect the existing prohibition on automatically retrying uncertain external writes.

#### Scenario: Drain a Worker with an active task

- **WHEN** normal termination begins during a short task with another task queued
- **THEN** the draining Worker stops claiming new work, finishes the active task within the configured grace period and exits. A replacement processes the queued task.

#### Scenario: Recover a lost Worker from a checkpoint

- **WHEN** a Worker disappears after a confirmed tool effect and before publishing the final answer
- **THEN** after lease expiry a different Worker resumes the same Run on a new attempt. The completed effect is retained once and only one final answer is published. An interrupted write with unknown outcome is surfaced for intervention without automatic replay.

### Requirement: Upgrade and remove an application release safely

Operators SHALL have a documented upgrade, compatibility check, recovery and removal procedure. Application release operations MUST preserve external database state and operator-managed credentials. Database restore decisions MUST be explicit.

#### Scenario: Upgrade and roll back compatible revisions

- **WHEN** an operator upgrades a workspace with an unanswered question to a compatible release and rolls the application back
- **THEN** the previous image and settings can run against the retained schema. The original thread accepts its answer once and saved model access still works. A persistent schema generation must match the release compatibility metadata. Unknown or incompatible generations stop preflight and the corresponding Helm hook before workload replacement. API and Worker startup also refuse unsupported schemas.

#### Scenario: Reinstall after uninstall

- **WHEN** an operator removes the application release and reinstalls using the same schema and Secrets
- **THEN** application resources are removed, operator-owned dependencies survive, and the original workspace reopens with its history and no duplicate account. Retained installation requires a compatible ready generation marker (whether originally recorded by `bootstrap` or a historical `import`).

### Requirement: Assess sandbox runtime support independently

The local acceptance procedure SHALL record a separate result for a disposable gVisor workload. Application installation and execution MUST remain independent of that runtime and require no privileges to create sandbox Pods.

#### Scenario: Check the runtime without enabling Agent sandboxes

- **WHEN** the operator runs the optional check with a working runtime, an unavailable runtime or an unsupported local profile
- **THEN** the result reports success with runtime evidence, failure with diagnostics or a documented skip. The check leaves no test workload behind, exposes no workspace credentials and does not change the application's runtime or permissions.

### Requirement: Discover local Ingresses across reusable environments

A single local Traefik controller SHALL continuously watch dev, uat and test-1 through test-10 with namespace-scoped read access. Operator-owned access MUST survive trial cleanup. The allocator SHALL accept the designated persistent reader binding in an otherwise empty test namespace and reject unrelated or mismatched bindings. Application Ingress remains opt-in.

#### Scenario: Reuse a slot with a persistent reader

- **WHEN** the operator reserves and releases a slot containing only namespace defaults and the expected permanent Traefik reader
- **THEN** the reservation is exclusive, cleanup retains the same reader and the slot becomes available again.

#### Scenario: Reject an unexpected occupant

- **WHEN** another object, a reservation, a trial-owned binding or a binding with the wrong release, role or subjects is present
- **THEN** automatic allocation skips that slot and explicit allocation refuses it without changing the occupant.

#### Scenario: Discover and retire a test route

- **WHEN** an operator creates a matching Traefik Ingress and Service in a reserved test namespace and then removes them
- **THEN** the selected test host serves and retires the route without a controller restart or a change to development. The initial conversion retains the development release image, data, Workers, exact proxy trust and HTTPS access after the agreed transition.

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

### Requirement: Configure public web DNS independently for Workers

The chart SHALL expose a validated Worker setting for direct public web DNS. Standalone and managed Workers MUST use system DNS on omission and support explicit selection of Google Public DNS over HTTPS. An upgrade MUST NOT opt an installation into external DNS without operator action.

#### Scenario: Select or roll back Worker web DNS
- **WHEN** an operator renders a fresh release, enables encrypted DNS for Worker web tools and later restores system mode
- **THEN** the selected mode applies consistently to all Workers in that release. Only Worker configuration changes. The API, Jobs, sandbox Pods, cluster DNS, package proxy, network policies and stored projects retain their existing settings.
- **AND** the deployment guide explains disclosure of requested hostnames to the selected resolver, required connectivity, how to verify live web receipts independently of model and sandbox activity, and how to revert the choice without data loss.

#### Scenario: Reject an invalid resolver configuration
- **WHEN** an operator supplies an empty or whitespace-only value, an arbitrary resolver URL, an unknown mode or a value of the wrong type
- **THEN** release validation rejects it before rollout. A Worker launched with an invalid mode fails configuration validation without contacting a resolver or silently changing the selection.

### Requirement: Provide a restricted GitHub CONNECT service on explicit opt-in

The local support release SHALL optionally provide a separate CONNECT service reachable only by `agentos-role: execute` sandboxes with `approved_https`, attested by `sandbox-inventory` when active, allowing only `github.com:443` with client TLS verification, while the application chart SHALL offer optional `NetworkPolicy` templates isolating API and Worker tiers.

#### Scenario: Clone an allowed repository and deny other traffic
- **WHEN** an approved execution sandbox clones the public octocat Hello-World repository after `sandbox-inventory` attests both package cache and `osb-squid` endpoints, and attempts other hosts, subdomains, IP literals, ports, or direct egress
- **THEN** the verified clone succeeds through the attested proxy, missing `osb-squid` endpoints fail attestation before command dispatch, and all off-policy requests fail while package endpoints remain intact.

#### Scenario: Preserve package-only isolation
- **WHEN** an unapproved package-only sandbox or a non-`execute` (`prepare` or `snapshot`) workload knows the proxy address, or an operator renders optional application `NetworkPolicy` templates
- **THEN** non-approved and non-`execute` sandbox workloads cannot reach `osb-squid:3128`, and enabled application `NetworkPolicy` templates deny Worker ingress, restrict API ingress, and block cloud metadata (`169.254.169.254/32`) egress without breaking disabled-by-default renders.
