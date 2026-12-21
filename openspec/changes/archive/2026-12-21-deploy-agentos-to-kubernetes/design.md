# Design

## Context

The [proposal](proposal.md) targets the existing [multi-Agent runtime](../../../specs/multi-agent-threads/spec.md) on release baseline `b00ab6e`. The [deployment contract](specs/kubernetes-deployment/spec.md) also applies once the sibling peer-wait change lands. Neither branch depends on unreleased code from the other.

The CLI in `src/agentos/main.py` calls `Store.initialize()` before starting either service. The API serves the packaged UI and defaults to loopback. Every Worker runs one execution slot, heartbeat and Channel poller. PostgreSQL serializes schema bootstrap and holds the queue, checkpoints, shared files and leases. Managed Workers also register with the API and install published wheels in writable directories.

## Goals / Non-Goals

Reproduce the operator journey on one minikube profile, with independent API and Worker rollouts, no application volume dependency and a clear recovery path. Keep host execution and current Agent behavior intact. Exclude autoscaling, managed database operations, cluster-wide controllers, production availability guarantees and any Agent-facing sandbox API.

## Decisions

### 1. Ship one identifiable release

Use an allowlisted build context and a multi-stage root `Dockerfile`. Install the project and locked runtime dependencies from `pyproject.toml` and `uv.lock` with a pinned uv toolchain. Match the build and runtime Python versions and Linux ABI. Include CA certificates, time zone data, SQLite import support, PostgreSQL drivers, the plugin host, Python venv and pip support, schema and static assets. Exclude the host environment, Git metadata, linked worktrees, prototype, test dependencies, databases and local secrets from all layers. Use a numeric non-root user and an exec-form `agentos` entrypoint so SIGTERM reaches the process directly. This avoids coordinating three independently versioned images.

Define `scripts/build-release.sh` to accept a clean revision, a Linux platform, an image reference and a chart version. Label the image with the actual revision and the unique build tag so two builds of one revision can be distinguished. Build for the node architecture, including Linux ARM64 on an ARM64 minikube node. Use a local OCI-compatible builder such as Podman. Export `agentos-image.tar`, the packaged `deploy/helm/agentos` chart, `release.json` and `SHA256SUMS` to `--output-dir` (default `dist/kubernetes/`). Refuse to overwrite a bundle. Checksum the archive, chart and manifest relative to that directory. Keep the two builds for a rollback drill in separate directories. Generate `schemaGeneration` and `supportedSchemaGenerations` in the manifest from the same constants shipped in the image. The first release declares `1` and `[1]`. Include the generation contract in the chart metadata and verify agreement during packaging. Keep binaries out of Git. Document the builder version, base image digest, platform, tag, image configuration ID and chart version. Verify the image after [minikube import](https://minikube.sigs.k8s.io/docs/commands/image/). A local tag is unique per revision and build, with pull policy `Never`. Verify node image identity against the loaded configuration, accounting for runtime-specific ID formats. For a registry path support an immutable digest and existing pull Secrets. Publishing remains separate.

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
| `AGENTOS_DEPLOYMENT_MODE=kubernetes` | Fixed in the image for every command. Exclude it from user-supplied chart overrides. Unset on the host by default. |
| `AGENTOS_DB`, `AGENTOS_CREDENTIAL_KEY` | Existing runtime Secret shared by the release. Keep the credential key stable across upgrades and backups. |
| `AGENTOS_DB_SCHEMA` | One explicit non-public schema shared by every process, consistent with any DSN search path. |
| `AGENTOS_USER`, `AGENTOS_PASSWORD` | Separate existing bootstrap Secret. Only a fresh install with explicit bootstrap enabled can inject it into the install Job. |
| Model and metrics credentials | Optional component-specific Secret key references. Pass provider secrets only to processes that use them. |
| `FORWARDED_ALLOW_IPS`, `AGENTOS_HTTPS` | API only. Derive proxy trust and secure cookies from the endpoint settings below. |
| `AGENTOS_PLUGIN_ADMIN`, `AGENTOS_WORKER_TOKENS` | API only. Explicit administrator username and one Secret key containing the JSON token map in managed mode. |
| `AGENTOS_WORKER_ID`, `AGENTOS_WORKER_TOKEN`, `AGENTOS_API_URL`, `AGENTOS_API_CA_FILE` | Managed Worker only. Use its own token Secret, the API Service HTTPS origin and a mounted CA certificate. |
| `AGENTOS_CHANNEL_MAP` | Optional read-only mount from an operator-supplied ConfigMap on both tiers. Preserve file reload and existing missing-map behavior. |
| Other settings | Per-role env allowlist, including model endpoint, Watchdog mode, hop limit and optional logging configuration. Prevent overrides of secret-backed keys. |

Never put a credential value into a chart default, Helm argument, hook annotation or generated example. Validate required references and schema in values validation. Let Kubernetes resolve referenced keys.

In `AGENTOS_DEPLOYMENT_MODE=kubernetes`, apply strict configuration checks to all commands, including `import-sqlite` and compatibility checks. Before `Settings.environment()` or any pool creation, validate the raw inputs. Require an explicit nonempty PostgreSQL URI naming the intended database, a valid non-public schema and a nonempty `AGENTOS_CREDENTIAL_KEY` accepted by the existing Fernet constructor. Reject a missing database before the host default and compare the original DSN options before `resolve_scoped_dsn()` rewrites them. Allow an omitted search path or exactly one `-csearch_path` equal to `AGENTOS_DB_SCHEMA`. Reject conflicting, repeated, ambiguous or multi-schema paths. Fail with only a safe category and field name. Keep host defaults unchanged.

Preserve the same Secret through rollback. Replacement of a credential key is a separate migration. Check a saved connection through a controlled request before admitting traffic after any operator key change.

### 3. Make startup and ownership explicit

Use bounded [Helm hooks](https://helm.sh/docs/v3/topics/charts_hooks/). In deployment mode, `agentos init` requires exactly one of the three flags below. Reject missing or conflicting flags before opening a database connection. Choose the operation from the hook and install values, independently of the password. Host `agentos init` keeps its existing behavior. Every chart revision, including the first, also contains a read-only `pre-rollback` Job. [Helm uses the target revision's hooks](https://github.com/helm/helm/blob/v3.19.0/pkg/action/rollback.go#L127-L175), so this Job must be present in the stored revision even when it was installed with seeding enabled. It never references bootstrap credentials.

| Hook and selection | Command | Allowed effects |
| --- | --- | --- |
| `pre-install` with `.Release.IsInstall` and `bootstrap.enabled=true` | `agentos init --bootstrap` | Only this Job references `bootstrap.existingSecret`. Validate nonempty `AGENTOS_USER` and `AGENTOS_PASSWORD` before database access. Name the missing field in the error. Create the owner and salted password hash once. |
| `pre-install` with bootstrap disabled | `agentos init --require-ready` | Require an existing compatible workspace. Preserve accounts and logins. |
| `pre-upgrade` even with reused seed values | `agentos init --require-ready` | Apply compatible initialization only after verifying readiness. Never seed. |
| `pre-rollback` in every revision | `agentos init --check-only` | Check compatibility read-only. |

**Failed first install.** Inspect history, Job diagnostics and the database before retrying. If rendering failed before Helm recorded a release, correct the inputs and install. If the only revision is a failed first install, save sanitized evidence, verify reservation and ownership, uninstall that failed release without keeping history, clean its remaining hook Jobs and confirm the release name is free. Preserve the database and Secrets. Retry as a new install with bootstrap only when unseeded. If seeding already committed, use the retained-data path. Never uninstall an established release for an upgrade failure.

The bootstrap Secret is operator-owned. The chart neither rotates nor deletes it. Retain the administrator login in the operator's password manager. Removing the bootstrap Secret after seeding has no effect on a stored login. Database credentials and the credential encryption key remain necessary for both runtime roles. Changing the bootstrap Secret does not change an existing account's password. Preserve the existing host seed guard in `src/agentos/store.py`. In the image check the explicit mode and inputs first.

Use a bounded Job running against the configured database. The hook can depend only on pre-existing objects. Use the same image, schema, service identity policy and Secret references as the workloads. Set an active deadline and bounded retries. Delete successful Jobs and clean old hook resources before retry, retaining redacted failure evidence for a bounded period. Include failed-hook cleanup in the runbook. Runtime Pods omit the password and cannot seed an empty database. Keep current initialization privileges and the existing serialization in `src/agentos/store.py`.

**Schema compatibility.** Keep a single row in `agentos_schema_version` recording generation, state and origin (`bootstrap` or `import`). Acquire `Database.schema_init_lock` before deciding whether a schema can be created. Only explicit bootstrap or the separate offline import may create a missing schema or start with an empty one. Record `initializing` before application DDL, retaining the existing autocommit checkpointer setup. Only the same operation and generation can resume incomplete initialization. Reject existing unmarked tables. Bootstrap commits `ready` together with the seed rows. If the same Job retries after commit, verify the ready workspace without creating or resetting accounts.

**Offline SQLite import.** The image supports `agentos import-sqlite <path>` on a stopped workspace with the matching credential key. This is an operator command outside the Helm hooks. Keep schema-only setup and the existing [atomic import guarantees](../../../specs/postgresql-storage/spec.md). Reuse the held initialization lock through import without taking it twice. Never seed. In `src/agentos/sqlite_import.py`, validate the imported workspace and owner and set `ready` in the same PostgreSQL transaction as the rows, checkpoints and sequence updates. On failure, a fresh target stays unready and a prior successful import stays intact. Allow an identical import to repeat against its compatible ready target under the existing conflict checks. A successful import can start through the retained-data path without a bootstrap Secret. Never run a live migration as part of deployment.

Before upgrades or rollbacks, the operator's `check-upgrade` or `check-rollback` verifies both bundles, target hook presence, the running release identity and the live database/schema. Require a ready marker supported by both images and a tested release pair. For the isolated compatibility drill, select two builds from the same clean revision with identical generation metadata. Record the successful pair before promotion. This release supports same-generation changes only. Refuse unknown, missing, incomplete or incompatible metadata before invoking Helm. Repeat the target image's generation check in the upgrade Job before initialization, and use `agentos init --check-only` for rollback. The latter reads the marker without creating a schema, applying DDL or seeding. Refuse a mismatch before Helm replaces any workload. Never bypass hooks.

In deployment mode, `serve`, `worker` and `add-member` use the same readiness gate as `--require-ready` before `Store.initialize()` applies compatible changes. Separate advisory lock acquisition from schema creation in `src/agentos/db.py`. Under that lock check for a compatible `ready` marker and existing workspace before any DDL. Missing schemas, absent or incomplete markers and unsupported generations must leave catalogs and data unchanged. These paths never seed, even if a password is present. A failed check must prevent serving and claiming even if the database changed after preflight.

Name both the API Deployment and its port 5184 ClusterIP Service `<release>-api`. Name the standalone Deployment `<release>-worker`. For `agentos` these are `agentos-api` and `agentos-worker`. Run `serve --port 5184` with `AGENTOS_HOST=0.0.0.0` and run `worker` separately. Use release-specific selectors, configurable resources, replica counts, termination grace and pod-level settings. No privileged mode, host paths, engine sockets, RBAC grants or automatic service account token mounts. Provide writable temporary space, plugin workspace and optional per-Pod log paths. Only API Pods match the Service.

Use port forwarding by default. With ingress disabled, set API `FORWARDED_ALLOW_IPS=127.0.0.1,::1`. For TLS ingress require an existing controller, configured host, TLS Secret and explicit `ingress.trustedProxyCIDRs` containing only the immediate controller source addresses seen by the API. Reject empty, malformed, wildcard and all-address ranges in rendering and startup. Use a comma-separated IP/CIDR list for Uvicorn. Isolate the proxy sources if forwarding changes the peer address. Do not trust a shared node or Pod range.

The controller must preserve the external Host including any non-default port, replace forwarded headers with the actual scheme (`X-Forwarded-Proto: https`) and support WebSocket upgrades. Set `AGENTOS_HTTPS=1` and use that public origin for OAuth callbacks. Keep HTTP and WebSocket origin checks intact. Test both paths with a trusted non-loopback proxy and an untrusted peer on the plain HTTP backend.

### 4. Use two explicit Worker modes

Standalone mode is the default. PostgreSQL claims and process-specific heartbeat instances make identical replicas appropriate. Scaling the Worker Deployment changes only its own template or replica count. Allow zero replicas for maintenance. Size connection pools and rollout surge against the database connection limit.

Managed mode replaces the standalone pool with one single-replica Deployment per configured Worker ID using Recreate updates. Select the mode at installation. In managed mode mount an existing TLS Secret read-only on the API alone. Pass its certificate and key paths to Uvicorn through `agentos serve` and use HTTPS on port 5184 for the Service, API probes and port forwarding. Set secure cookies. The certificate must cover `<release>-api.<namespace>.svc` and the local test certificate also covers `127.0.0.1`. No ingress is required. If enabled, ingress must verify its HTTPS backend.

Default to `AGENTOS_API_URL=https://<release>-api.<namespace>.svc:5184`. Allow only an operator-selected Service name in `managed.apiServiceName`, a single DNS label. Derive the HTTPS scheme, namespace from the release and port 5184 in the chart. Prevent raw URL overrides. Validate the resulting `https://<service>.<namespace>.svc:5184` origin at startup against the configured name and Pod namespace. Reject cleartext, IP literals, wildcards, external or cross-namespace hosts, extra URL components and missing TLS inputs. For the default name, preflight checks the rendered API Service. For an override, verify the existing ClusterIP and its selected Pods belong to the reserved trial. Reject external aliases. Use a dedicated [HTTPX client with a verified SSL context](https://www.python-httpx.org/advanced/ssl/) for `WorkerService` with the mounted CA and hostname verification. Close it on shutdown. Keep the model, MCP and GitHub client on its existing public trust roots. Do not export a process-wide private `SSL_CERT_FILE`.

Require unique IDs and Secret references. The operator creates one distinct token per ID, writes each to its own Secret key `AGENTOS_WORKER_TOKEN` and supplies the same ID-to-token mapping as JSON in a separate API Secret key `AGENTOS_WORKER_TOKENS`. The operator preflight compares exact IDs, distinct nonempty values and per-ID equality in memory before installation or upgrade. Output only mismatched IDs. Helm renders references only. Fail closed on a missing identity or failed authentication. To enable uploads, set `AGENTOS_PLUGIN_ADMIN` on the API to the exact username of the authorized workspace user. Without this setting even the owner cannot upload. The test names the bootstrap username `owner`.

**Managed trial controls.** Only `deploy/minikube/` provisions the trial-owned `qa-gate` ClusterIP and its HTTPS forwarding fixture. Set `managed.apiServiceName=qa-gate` in the managed trial overlay. Issue separate certificates for the gate and API from the trial CA. The Worker verifies the gate, which verifies the fixed upstream API Service and forwards the original authenticated Worker requests. Keep control local to the fixture via the operator helper. Limit it to the reserved trial and synthetic credentials. Record only sanitized counts, status, Worker ID and gate state. Leave the API selector, application image, routes and production defaults unchanged.

For K8-06, return selected 500/503 responses on `POST /api/worker/qa-a/register` and `POST /api/worker/qa-a/heartbeat` until released. For K8-08, delay only the replacement's `GET /api/worker/qa-a/wheels/{digest}`, preserving its instance query and allowing heartbeats to continue. Give the operator a 60-second hold from the first matching download and verify the Worker download timeout exceeds 60 seconds. Expiry fails the test and clears the hold. The fixture expires its own holds even if the operator helper exits. Clear them on release or cleanup. No process suspension is needed.

Use the normal plugin reload protocol. Give each Pod a private executable `emptyDir` at `AGENTOS_PLUGIN_DIR`. Discarding the cache costs startup time but exercises the existing reload and eligibility checks. Per-ID Deployments avoid sharing a static token across replicas. Database registration and lease fencing still arbitrate a late old process.

### 5. Keep probes cheap and respect leases

Use separate [startup, readiness and liveness probes](https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/). After initialization, liveness measures only event loop progress. Return generic API health responses. Give readiness a one-second application deadline inside a two-second probe timeout. Bound concurrent off-loop database checks to one per process, including any still blocked after a timeout. Mark readiness false on error, timeout or stale success. A late completion cannot certify recovery without a fresh check.

A dedicated Worker event loop timer atomically updates a Pod-local status file even while `WorkerHeartbeatDaemon.sync_now()` or a provider call is pending. Never queue this timer behind database work. An exec probe checks the current process identity and start time, monotonic tick age and startup state. Ignore stale files across container restarts. Readiness additionally requires recent successful database publication, no drain and, in managed mode, fresh eligibility. Age out blocked publications independently. A stopped loop fails liveness. A failed dependency alone must leave the loop live.

Handle the following outage paths inside their owning tasks. Back off with a capped delay, allow cancellation and retry after recovery. Do not suppress permanent errors.

- In `WorkspaceEvents.poll_commits()`, isolate transient database failures in both session and catalog sampling. Skip that sample, retain authorization checks and resume polling without terminating the API lifespan task group.
- Protect the first and subsequent Worker heartbeat writes, queue and Channel polling from transient database errors. Suspend new claims while unavailable. Keep existing lease checks and recovery rules for work already in progress.
- In `WorkerService.serve()`, clear `eligible` on transport failures, timeouts and API 5xx responses. Retry registration or heartbeat with the same instance. Preserve the attempt on transient wheel or report failures. Require a fresh positive eligibility response before claims. A 409 revocation stops that instance and an authorization failure remains visible. Never fall back to standalone operation.

On SIGTERM call the existing drain path immediately. Let current work finish within a configurable grace period. Abrupt loss relies on lease expiry, checkpoint cloning and existing uncertainty handling. Never infer exactly-once provider execution from one published reply. Verify the stable Run ID, changed lease attempt, tool effects and terminal message independently.

### 6. Separate runtime feasibility from product behavior

Use a disposable, credential-free test Pod in its own reserved test slot with an explicit [RuntimeClass](https://kubernetes.io/docs/concepts/containers/runtime-class/). Follow the [minikube gVisor guide](https://minikube.sigs.k8s.io/docs/handbook/addons/gvisor/) for a supported local profile. Record the class, handler, Pod status, test command output and runtime evidence where available. Never accept a fallback to the default runtime as a gVisor pass. A missing class or unsupported profile is a recorded skip. A declared class that cannot run the test is a failure of the check. Neither changes the application install result. The chart never installs cluster add-ons.

## Risks / Trade-offs

- **Old Workers can process new state during a rollout.** Allow mixed versions only for a tested pair within the same generation. Block generation changes pending a separate migration plan.
- **A failed hook may already have changed the database.** Back up the schema and credential key separately before upgrades. Treat unknown compatibility as a reason to stop rollback and inspect the recovery plan.
- **An unreachable external provider can mask deployment issues.** Use deterministic model and tool fixtures for fault tests. Report real-provider results separately.
- **The two branches may pass independently and fail together.** Rebuild from the combined revision and repeat the replacement tests with a parked caller after both branches land.

## Migration Plan

1. Build and verify the bundle, select the explicit cluster context and namespace, prepare dependencies, run chart lint and offline rendering, then verify that every target node can use the selected image.
2. Use [Helm upgrade with install](https://helm.sh/docs/helm/helm_upgrade/) and a bounded wait. Inspect initialization, readiness, Worker heartbeats and an authenticated task. Record application and chart revisions. Keep the previous image available.
3. Run the compatibility checks in Decision 3 before every upgrade or rollback. For an incompatible pair, stop the rollout and plan maintenance with drained Workers, quiesced writes and a verified backup. Choose a forward fix or separately authorized restore. Never downgrade a schema through Helm.
4. Remove the Helm release and inspect hooks and namespaced resources. Keep the database and Secrets. The separate fixture cleanup command may remove only resources owned by the selected test run.
