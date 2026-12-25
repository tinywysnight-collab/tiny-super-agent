# tool-plugin-management Specification

## Purpose

Operators can distribute a trusted Python tool package once to the entire Worker pool, check what each Worker instance actually loaded, and let workspace members configure and use the target version once all Workers eligible to claim tasks can execute it.

## Requirements

### Requirement: Plugin administrator uploads tool packages

The configured `AGENTOS_PLUGIN_ADMIN` account MUST be able to upload Python wheels, inspect per-Worker installs, and retry failures on the Plugins page, while all workspace members SHALL be able to view published plugin summaries read-only without Worker diagnostics or upload/retry controls. Target Workers fetch, install, and load uploaded wheels without restarting. Management mutations require `plugin_admin` authorization, localized in English and Simplified Chinese.

#### Scenario: Upload once and see the deployment targets

- **WHEN** two Workers are serving on one machine with separate IDs and Python plugin environments and the plugin administrator uploads a wheel containing a time-zone conversion tool once
- **THEN** the management page shows the package name, version, both target Workers and the ready count. Installation progress updates automatically. Switching languages keeps the same rollout in view.

#### Scenario: An ordinary account requests administrative operations directly

- **WHEN** an ordinary signed-in account (`plugin_admin=false`) opens the Plugins page or directly requests a package upload or an installation retry
- **THEN** the Plugins page renders a read-only summary of plugin releases without upload or retry controls or raw Worker error strings, and the server rejects `POST /api/plugins` and `POST /api/plugins/{digest}/retry/{worker_id}` with HTTP 403 (`access_denied`), leaving packages, installation tasks and the tool catalog unchanged.

### Requirement: Publish when all target Workers are ready

The platform MUST publish a version to the catalog only when at least one Worker is online and eligible to claim new tasks and every Worker still eligible to claim new tasks has actually loaded the tool definitions and entry points for that version. In the scenarios below, eligibility means the platform actually permits the Worker to claim new tasks. Delivery of the artifact or successful installation reports progress but does not establish readiness for publication.

#### Scenario: The final Worker loads the wheel successfully

- **WHEN** both target Workers receive the same wheel, A has loaded it, and B has installed it but has yet to load its entry point
- **THEN** the management page shows one Worker ready and the ordinary tool catalog still lists only the existing tools. Once B also loads the wheel successfully, the management page shows 2/2 ready and each tool from the package appears once in the catalog.

#### Scenario: A target Worker fails installation or goes offline

- **WHEN** A is ready and B fails to load the wheel or goes offline before reporting readiness
- **THEN** B remains on the list of targets awaiting readiness after an installation failure or a temporary disconnect, and publication continues to wait. For a load failure, the administrator can inspect the reason and retry B individually. When B recovers and loads successfully, publication completes without reinstalling on A.

#### Scenario: A Worker goes offline before upload

- **WHEN** A's heartbeat had already expired before upload, A could not claim tasks and no other Worker was online, and B later comes online and loads the wheel successfully
- **THEN** the target count at upload is zero. B becomes a target and completes the rollout. Even if A resumes heartbeats with its original instance ID, it must catch up on the tools before claiming another task.

#### Scenario: Retry an installation and handle a late report

- **WHEN** the administrator retries a failed installation and a success or failure report for the previous attempt arrives after the retry starts
- **THEN** the state of the new installation attempt stays unchanged. Repeated reports for the current attempt receive the same decision, and each package is published once.

#### Scenario: Different wheels declare the same tool ID

- **WHEN** A has registered a tool for the original package, B fails to download that package, and B then loads a different wheel that declares the same ID and the server rejects that load
- **THEN** the rejected package does not reserve the local tool ID on B. After a retry, B can load the original package. Its rollout reaches 2/2 and the original entry point executes.

#### Scenario: The entry point cannot accept the argument dictionary

- **WHEN** the asynchronous function exported by the wheel cannot accept the tool argument dictionary as a single positional argument
- **THEN** the Worker reports that the package failed to load, and the tool catalog does not publish its tools.

#### Scenario: Switch the display language of an installation error

- **WHEN** the management page shows an AgentOS-generated reason for an installation failure and the administrator switches to English or Simplified Chinese
- **THEN** the visible reason switches to the selected language. Tool IDs, package names and third-party diagnostics retain their original text.

#### Scenario: A Worker leaving service finishes its current task

- **WHEN** A has loaded the target version and can claim tasks, while B is finishing a task it claimed earlier and the platform has revoked B's eligibility to claim new tasks
- **THEN** the catalog can publish the tool. B can finish its existing task but is denied any new task claim.

#### Scenario: Installation has completed and no Worker can claim tasks

- **WHEN** a pending release has a successful load report, but all Workers have stopped accepting tasks when the platform checks the publication conditions
- **THEN** the release stays pending. Once a Worker that has loaded the target version becomes eligible to claim tasks again, the platform rechecks the publication conditions.

#### Scenario: No Worker is serving at upload time

- **WHEN** the plugin administrator uploads a package while no Workers are serving, and the first Worker subsequently comes online
- **THEN** the upload shows a waiting-for-Workers status and the new tools are absent from the catalog. The first Worker automatically fetches and loads the package. Its tools become selectable once the publication conditions are met.

### Requirement: Load required tools before accepting work

A new or returning Worker MUST obtain and load all currently published tools before claiming workspace tasks. A Worker that joins during a rollout must also obtain that batch of tools before it can claim a task.

#### Scenario: Scale up or recover after publication

- **WHEN** the time-zone tool has been published and a third Worker with a separate Python environment comes online for the first time, or a Worker restarts and rejoins
- **THEN** the Worker automatically checks for and loads any missing tools. It claims zero tasks before it is ready. Once ready, it can accept a task and complete a real time-zone conversion. Existing users can continue selecting the published tools.

#### Scenario: A new Worker comes online during a rollout

- **WHEN** only one of the two original target Workers is ready and a third Worker comes online
- **THEN** the new Worker automatically synchronizes with the current rollout and remains in the preparing state until it has loaded both the published tools and the tools in this release. The readiness of the two original targets can still be checked.

### Requirement: Bound wheel upload sizes and isolate plugin subprocesses

The API SHALL reject wheel uploads exceeding 25 MiB with HTTP 413 (`wheel_too_large`) before buffering or persisting package bytes. Workers SHALL install and execute wheel plugins in isolated subprocesses with scrubbed environments (`env={}` excluding database, credential, Worker, and model secrets), offline `--no-deps --no-index` installation, bounded concurrency, CPU and memory limits, and wall-clock timeouts.

#### Scenario: Reject an oversized wheel upload before persistence

- **WHEN** the plugin administrator submits a `POST /api/plugins` request whose body exceeds 25 MiB
- **THEN** the API aborts reading the stream at the byte limit, returns HTTP 413 (`wheel_too_large`), writes zero rows to `plugin_wheels`, and keeps existing Worker rollouts unchanged.

#### Scenario: Scrub secrets, block PyPI network resolution, and time out hung plugin calls

- **WHEN** a Worker installs a wheel declaring an unbundled external dependency or executes a published wheel tool that inspects `os.environ` and blocks beyond the tool execution deadline
- **THEN** offline installation fails deterministically without outbound PyPI traffic, the executing tool subprocess sees zero `AGENTOS_*`, database DSN, master key, or model API key variables in `os.environ`, and the hung subprocess is killed on timeout and reported as a bounded tool error without hanging the Worker thread.

### Requirement: Enforce streaming archive decompression and plugin output byte caps

When validating uploaded Python wheel metadata or Skill ZIP archives, the platform SHALL enforce decompressed per-entry and cumulative byte caps by streaming bounded chunks rather than trusting ZIP header sizes, and Workers SHALL cap plugin subprocess standard-output bytes so runaway output terminates the subprocess immediately without exhausting Worker memory.

#### Scenario: Reject forged ZIP headers and oversized plugin subprocess stdout

- **WHEN** an upload supplies a ZIP entry whose declared `file_size` header is small while its compressed stream expands past the permitted byte cap, or an executed wheel tool writes more than 4 MiB to standard output
- **THEN** archive inspection aborts at the byte cap with HTTP 422 without buffering the full decompressed payload, and the Worker terminates the runaway plugin subprocess and returns a bounded tool error without crashing the Worker process.
