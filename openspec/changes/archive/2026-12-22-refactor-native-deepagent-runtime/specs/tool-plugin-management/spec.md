# tool-plugin-management Specification Delta

## ADDED Requirements

### Requirement: Bound wheel upload sizes and isolate plugin subprocesses

The API SHALL reject wheel uploads exceeding 25 MiB with HTTP 413 (`wheel_too_large`) before buffering or persisting package bytes. Workers SHALL install and execute wheel plugins in isolated subprocesses with scrubbed environments (`env={}` excluding database, credential, Worker, and model secrets), offline `--no-deps --no-index` installation, bounded concurrency, CPU and memory limits, and wall-clock timeouts.

#### Scenario: Reject an oversized wheel upload before persistence

- **WHEN** the plugin administrator submits a `POST /api/plugins` request whose body exceeds 25 MiB
- **THEN** the API aborts reading the stream at the byte limit, returns HTTP 413 (`wheel_too_large`), writes zero rows to `plugin_wheels`, and keeps existing Worker rollouts unchanged.

#### Scenario: Scrub secrets, block PyPI network resolution, and time out hung plugin calls

- **WHEN** a Worker installs a wheel declaring an unbundled external dependency or executes a published wheel tool that inspects `os.environ` and blocks beyond the tool execution deadline
- **THEN** offline installation fails deterministically without outbound PyPI traffic, the executing tool subprocess sees zero `AGENTOS_*`, database DSN, master key, or model API key variables in `os.environ`, and the hung subprocess is killed on timeout and reported as a bounded tool error without hanging the Worker thread.
