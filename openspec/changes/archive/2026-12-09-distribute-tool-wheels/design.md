# Design

## Context

The API and Worker run as separate Python processes and currently exchange tasks through SQLite. A Worker run lease identifies the owner of one execution. It cannot enumerate all Workers in service. `/api/tools` and the Agent save endpoint use a fixed set of tool names. The model adapter defines their parameters and the execution adapter has separate branches for invoking them. The existing WebSocket sends updates for task activity visible to the account. The Agent editor reads the tool catalog only when it loads.

## Goals / Non-Goals

The first release supports uploading trusted wheels containing read-only tools to Worker processes on virtual machines or a local machine through a management page. Distribution delivers the artifact to Workers. Catalog publication depends on the target version, reports of what Workers actually loaded and their eligibility to claim work. Agent execution keeps the existing loop, version binding and usage accounting. A future Kubernetes deployment could install plugins when building the Worker image and use the same catalog publication conditions during a rolling deployment. Cluster deployment and CI/CD are left for a later design. Plugin upgrades, uninstalling plugins, general role management and production database migration are separate changes.

## Decisions

### 1. Administrator identity and uploaded artifacts

The deployment configuration (proposed name `AGENTOS_PLUGIN_ADMIN`) identifies one existing workspace account. The API compares the identity from the authenticated session with this setting whenever a user opens the management page, uploads a wheel, views release details or retries an installation. Administrative operations are disabled if no administrator is configured. Ordinary members retain access to the published catalog and their existing Agent editing permissions. Each Worker uses a deployment-provided service identity bound to its stable Worker ID to claim installations, download artifacts and report results. A browser cannot report readiness on a Worker's behalf.

The API accepts the wheel, reads its distribution metadata and computes a content digest. It stores the original artifact under that digest and serves identical bytes to every Worker. The API does not import Python code from the wheel. Uploading the same artifact returns the original release record. A different artifact with the same distribution name and version must be rejected explicitly. The API provides a download URL accessible to Workers, so installation works across servers with different local paths. The first release keeps the project's existing SQLite deployment for the task queue.

### 2. Target Workers and publication conditions

A Worker registers a stable ID, identifies its current process instance and sends heartbeats. When a wheel is uploaded for a virtual machine deployment, the service records the Workers then in service to distribute the artifact and display progress per instance. A selected target that temporarily loses contact remains in the denominator. During an orderly shutdown, the service first revokes the instance's eligibility to claim new work. The instance can then finish work already in progress. The management page retains a record of its departure, and the instance stops blocking publication. A new or restarted process must install both published tools and tools currently being distributed before it becomes eligible to claim work.

Every load report identifies the artifact digest, Worker ID and current instance. A restarted Worker must report again. The publication transaction requires at least one online instance that has loaded the artifact and can claim work. Every instance still eligible to claim work must confirm the same target artifact and tool definitions. The transaction then publishes all tools in the wheel and updates the catalog revision together. When there are zero instances, the release waits. The first instance to load the wheel can become eligible and trigger publication in the same transaction. A task claim checks the current instance's eligibility and set of loaded releases to prevent stale instances from claiming work. A Worker finishes an already claimed task under its existing run lease.

Target selection checks both eligibility to claim work and heartbeat freshness. A selected target continues to count toward progress after it loses contact. An instance already offline at upload must install missing tools when it returns. Each installation has an attempt number that increments on every manual retry. The API accepts only reports for the current attempt on the current instance and tells the Worker whether it accepted the load report. A Worker repeats a report with the same attempt number.

### 3. Worker installation and tool contract

Each Worker pulls pending artifacts and installs and loads them under its ordinary service account in a separate Python plugin environment. Download, installation and import run outside database transactions. New read-only tools use the Python entry point group `agentos.tools`. Each entry exposes a stable tool ID, display name, model-facing description, object parameters described by JSON Schema and an async function that accepts the arguments and returns a JSON-serializable result. The Worker reports readiness only after loading all entries in the wheel. A collision with a built-in tool, reserved entry such as `ask_user` or previously registered tool preserves the existing mapping and displays the reason. An installation retry targets only the specified failed Worker.

The Worker maps built-in tools and authorized plugins to the same invocation interface. It gives the model the descriptions and parameter schemas from the bound Agent version, checks authorization again before execution and records results through the existing tool receipt and usage accounting paths. GitHub keeps its check against the repository specified by the user, and `ask_user` continues to suspend execution. The API reads published descriptions directly to display and validate the options.

At load time the Worker checks that the entry accepts one positional argument as required by the runtime. If the server rejects a load, the Worker must remove the local tool mappings for that package. Other accepted packages remain available.

### 4. Installation progress and catalog updates

The administrator sees the release status, ready count, per-Worker progress, failure reasons and a retry control for each failed installation. Users with catalog access receive a notification about new tools only after successful publication. The existing WebSocket gains a catalog revision signal and continues to filter conversation notifications by account. Agent creation and editing pages fetch the catalog on receiving the signal or reconnecting and update only the tool options. They preserve the name, instructions, model, checked options and input focus. Reading Worker installation logs and failure details requires administrator access.

## Risks / Trade-offs

- Publication waits for a selected target that temporarily loses contact. The management page keeps its Worker ID and status so the operator can restore it. A target may be removed from the waiting list only after the service confirms that the instance can no longer claim work.
- Plugins run with the permissions of the Worker service account. The first release accepts new wheels trusted by the deployment administrator. Replacing code or dependencies already in use requires a future upgrade workflow.

## Migration Plan

Add persistent records for releases, Workers, installations and the tool catalog. Preserve existing tool IDs, Agent versions and historical receipts. Deploy the API and all Workers with support for the protocol, configure the plugin administrator and then upload the first wheel. For acceptance, run one API and two Worker processes on one machine using a shared temporary SQLite database, separate Worker IDs and separate Python plugin environments. Upload the timezone wheel, observe readiness at 1/2 and 2/2, then use a third independent environment to verify installation of missing tools.
