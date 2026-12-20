# Design

## Context

The [proposal](proposal.md) targets the existing [multi-Agent runtime](../../specs/multi-agent-threads/spec.md) on release baseline `b00ab6e`. The [deployment contract](specs/kubernetes-deployment/spec.md) also applies once the sibling peer-wait change lands. Neither branch depends on unreleased code from the other.

The CLI in `src/agentos/main.py` calls `Store.initialize()` before starting either service. The API serves the packaged UI and defaults to loopback. Every Worker runs one execution slot, heartbeat and Channel poller. PostgreSQL serializes schema bootstrap and holds the queue, checkpoints, shared files and leases. Managed Workers also register with the API and install published wheels in writable directories.

## Goals / Non-Goals

Reproduce the operator journey on one minikube profile, with independent API and Worker rollouts, no application volume dependency and a clear recovery path. Keep host execution and current Agent behavior intact. Exclude autoscaling, managed database operations, cluster-wide controllers, production availability guarantees and any Agent-facing sandbox API.

## Decisions

### 1. Ship one identifiable release

Use an allowlisted build context and a multi-stage root `Dockerfile`. Install the project and locked runtime dependencies from `pyproject.toml` and `uv.lock` with a pinned uv toolchain. Match the build and runtime Python versions and Linux ABI. Include CA certificates, time zone data, SQLite import support, PostgreSQL drivers, the plugin host, Python venv and pip support, schema and static assets. Exclude the host environment, Git metadata, linked worktrees, prototype, test dependencies, databases and local secrets from all layers. Use a numeric non-root user and an exec-form `agentos` entrypoint so SIGTERM reaches the process directly. This avoids coordinating three independently versioned images.

Define `scripts/build-release.sh` to accept a clean revision, a Linux platform, an image reference and a chart version. Record the actual revision in the image label. Build for the node architecture, including Linux ARM64 on an ARM64 minikube node. Use a local OCI-compatible builder such as Podman. Export a loadable image tar and package `deploy/helm/agentos` into `dist/kubernetes/` with a release manifest and SHA-256 checksums. Keep binaries out of Git. Document the builder version, base image digest, platform, tag, image configuration ID and chart version. Verify the image after [minikube import](https://minikube.sigs.k8s.io/docs/commands/image/). A local tag is unique per revision and build, with pull policy `Never`. Verify node image identity against the loaded configuration, accounting for runtime-specific ID formats. For a registry path support an immutable digest and existing pull Secrets. Publishing remains separate.

### 2. Keep PostgreSQL and secrets outside the release

The platform operator provisions namespaces separately from the chart. On the local `minikube` context, create missing entries with a create-only command and verify they are Active. Never adopt, relabel, purge or delete an existing namespace. A Helm release named `agentos` may run in each namespace. Always specify context and namespace. Namespaces separate namespaced objects. Database permissions, workload access and network policy require their own configuration.

| Namespace | Database | Lifecycle |
| --- | --- | --- |
| `test-1` through `test-10` | `agentos_test`, fresh `test_<random>` schema per trial | One operator reservation per slot. Provision dependencies only on demand. |
| `dev` | `agentos_dev` | Persistent, operator-approved deployments only |
| `uat` | `agentos_uat` | Independent persistent data, explicit promotion of an identified image and chart |

Use identical chart templates, separate database roles, the same release name and release bundle with separate non-sensitive values overlays for test, dev and UAT. Promote a verified digest by explicitly targeting one namespace at a time. Keep the corresponding Secret and database independent. Include the namespace in any shared hostname. Keep the chart free of cluster-scoped permissions and namespace ownership. The local operator helper checks context, allowlisted namespace and actual database before making changes. It atomically creates a fixed-name reservation ConfigMap per slot with a unique trial ID. A concurrent create conflict means busy. Skip slots with unrelated releases or foreign resources. Fail cleanly when none are free. Keep local state per worktree and trial. Validate the live reservation and its UID against local state before every mutation. Use explicit resource identities and ownership labels, preserve dependencies across application uninstall, and remove the reservation last with a UID precondition. On failure retain the reservation for safe retry. Never automatically steal a stale reservation. An operator can recover a confirmed abandoned trial after checking ownership and stopping its processes.

Use an operator-provided PostgreSQL 16+ endpoint. A separate minikube test fixture under `deploy/minikube/` provisions an isolated PostgreSQL instance with dedicated storage, database `agentos_test`, random non-public schema, model endpoint and test Secrets. It survives application uninstall. Reserve a test slot before creating resources and track ownership for cleanup. Never reuse development or UAT DSNs. This makes data retention independent of Helm uninstall and avoids a bundled database upgrade lifecycle.

| Input | Scope and source |
| --- | --- |
| `AGENTOS_DB`, `AGENTOS_CREDENTIAL_KEY` | Existing runtime Secret shared by the release. Keep the credential key stable across upgrades and backups. |
| `AGENTOS_DB_SCHEMA` | One explicit non-public schema shared by every process, consistent with any DSN search path. |
| `AGENTOS_USER`, `AGENTOS_PASSWORD` | Separate existing bootstrap Secret. Only a fresh install with explicit bootstrap enabled can inject it into the install Job. |
| Model, metrics and managed Worker credentials | Optional component-specific Secret key references. Pass provider secrets only to processes that use them. |
| `AGENTOS_CHANNEL_MAP` | Optional read-only mount from an operator-supplied ConfigMap on both tiers. Preserve file reload and existing missing-map behavior. |
| Other settings | Per-role env allowlist, including model endpoint, Watchdog mode, hop limit and optional logging configuration. Prevent overrides of secret-backed keys. |

Never put a credential value into a chart default, Helm argument, hook annotation or generated example. Validate required references and schema in values validation. Let Kubernetes resolve referenced keys. Check required values for emptiness and format without printing them. Preserve the same Secret through rollback. Replacement of a credential key is a separate migration. Check a saved connection through a controlled request before admitting traffic after any operator key change.

### 3. Make startup and ownership explicit

Run a short-lived `agentos init` Job before the first install and a separate invocation on each upgrade. The Job exits after initialization. The initial password continues to work after it exits.

| Operation | Bootstrap inputs | Result |
| --- | --- | --- |
| First install into an empty schema | Set `bootstrap.enabled=true` and reference `bootstrap.existingSecret` on the install Job only. | Create the configured owner and save a salted password hash. Missing input fails the install. |
| Reinstall with retained data | Leave bootstrap disabled. | Keep the existing owner, login and workspace. An empty target fails without creating a new owner. |
| Upgrade | Omit the bootstrap Secret reference from the upgrade Job even if old values are reused. | Initialize compatible schema changes. The existing account is never reset. |

The bootstrap Secret is operator-owned. The chart neither rotates nor deletes it. Retain the administrator login in the operator's password manager. Removing the bootstrap Secret after seeding has no effect on a stored login. Database credentials and the credential encryption key remain necessary for both runtime roles. Changing the bootstrap Secret does not change an existing account's password. The current seed guard in `src/agentos/store.py` checks workspace and user existence before requiring a password.

Use a bounded Job running against the configured database. The hook can depend only on pre-existing objects. Use the same image, schema, service identity policy and Secret references as the workloads. Set an active deadline and bounded retries. Delete successful Jobs and clean old hook resources before retry, retaining redacted failure evidence for a bounded period. Include failed-hook cleanup in the runbook. Existing CLI initialization remains idempotent under `schema_init_lock` in `src/agentos/store.py`. The Job gives operators an early failure signal. It does not eliminate the runtime's current initialization privileges. Runtime Pods omit the password and cannot seed another empty database by accident.

The chart creates an API Deployment, a ClusterIP Service on port 5184, and a standalone Worker Deployment. Run `serve --port 5184` with `AGENTOS_HOST=0.0.0.0` and run `worker` separately. Use release-specific selectors, configurable resources, replica counts, termination grace and pod-level settings. No privileged mode, host paths, engine sockets, RBAC grants or automatic service account token mounts. Provide writable temporary space, plugin workspace and optional per-Pod log paths. Only API Pods match the Service. Use port forwarding by default. Optional ingress requires an existing controller, configured host and TLS Secret, original host and scheme, WebSocket upgrades and `AGENTOS_HTTPS=1`. Document forwarding trust and the public OAuth callback origin.

### 4. Use two explicit Worker modes

Standalone mode is the default. PostgreSQL claims and process-specific heartbeat instances make identical replicas appropriate. Scaling the Worker Deployment changes only its own template or replica count. Allow zero replicas for maintenance. Size connection pools and rollout surge against the database connection limit.

Managed mode replaces the standalone pool with one single-replica Deployment per configured Worker ID using Recreate updates. Require unique IDs, a separate token reference for each, the matching API token map and an explicit in-cluster `AGENTOS_API_URL`. Restrict that traffic to a trusted encrypted path as required by the existing plugin runbook. Configure a trusted CA for an internal HTTPS endpoint when needed. Do not silently downgrade to unauthenticated standalone mode. Give each Pod a private executable `emptyDir` at `AGENTOS_PLUGIN_DIR`. Discarding the cache costs startup time but exercises the existing reload and eligibility checks. Per-ID Deployments avoid sharing a static token across replicas. Database registration and lease fencing still arbitrate a late old process.

### 5. Keep probes cheap and respect leases

Use [startup, readiness and liveness probes](https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/) with separate thresholds. Add small API health routes returning generic status. Liveness checks the event loop and readiness uses a bounded off-loop database check after initialization. For Workers, use an exec probe reading a Pod-local status file atomically refreshed by the live heartbeat loop. Tie the record to the current process instance and invalidate stale records on restart. Record loop progress separately from successful heartbeat publication, drain state and managed eligibility. A stale loop fails liveness. Database loss alone fails readiness. Back off and retry transient database failures without reporting a healthy claim path. Readiness alone cannot stop queue polling, so preserve the program's eligibility and lease checks. A long provider request must not make a responsive heartbeat fail liveness.

On SIGTERM call the existing drain path immediately. Let current work finish within a configurable grace period. Abrupt loss relies on lease expiry, checkpoint cloning and existing uncertainty handling. Never infer exactly-once provider execution from one published reply. Verify the stable Run ID, changed lease attempt, tool effects and terminal message independently.

### 6. Separate runtime feasibility from product behavior

Use a disposable, credential-free test Pod in its own reserved test slot with an explicit [RuntimeClass](https://kubernetes.io/docs/concepts/containers/runtime-class/). Follow the [minikube gVisor guide](https://minikube.sigs.k8s.io/docs/handbook/addons/gvisor/) for a supported local profile. Record the class, handler, Pod status, test command output and runtime evidence where available. Never accept a fallback to the default runtime as a gVisor pass. A missing class or unsupported profile is a recorded skip. A declared class that cannot run the test is a failure of the check. Neither changes the application install result. The chart never installs cluster add-ons.

## Risks / Trade-offs

- **Old Workers can process new state during a rollout.** For incompatible revisions, drain Workers and stop API writes before initialization. Test mixed versions only when explicitly compatible.
- **A failed hook may already have changed the database.** Back up the schema and credential key separately before upgrades. Treat unknown compatibility as a reason to stop rollback and inspect the recovery plan.
- **An unreachable external provider can mask deployment issues.** Use deterministic model and tool fixtures for fault tests. Report real-provider results separately.
- **The two branches may pass independently and fail together.** Rebuild from the combined revision and repeat the replacement tests with a parked caller after both branches land.

## Migration Plan

1. Build and verify the bundle, select the explicit cluster context and namespace, prepare dependencies, run chart lint and offline rendering, then verify that every target node can use the selected image.
2. Use [Helm upgrade with install](https://helm.sh/docs/helm/helm_upgrade/) and a bounded wait. Inspect initialization, readiness, Worker heartbeats and an authenticated task. Record application and chart revisions. Keep the previous image available.
3. Use a tested compatibility matrix for each release pair. Before an incompatible upgrade, enter a maintenance window, drain work, quiesce writes and verify a recoverable backup. Prevent accidental mixed-version startup. An operator runs rollback only after compatibility is established. Otherwise keep traffic stopped and choose a forward fix or a separately authorized restore.
4. Remove the Helm release and inspect hooks and namespaced resources. Keep the database and Secrets. The separate fixture cleanup command may remove only resources owned by the selected test run.
