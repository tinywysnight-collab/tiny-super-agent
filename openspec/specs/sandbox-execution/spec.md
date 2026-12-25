# sandbox-execution Specification

## Purpose

Authorized Agents run commands in a disposable environment that can survive handoffs, while the platform retains control over access, evidence, expiry and recovery.

## Requirements

### Requirement: Authorize a single sandbox command runner

The Worker SHALL expose only `execute` for shell and Skill commands when deployment, tenant policy, pinned version grant, current membership, assignment and Run authority permit the operation. It MUST recheck before dispatch and publication. No command may run on the Worker host or silently fall back to another runtime.

#### Scenario: Run an attributed command
- **WHEN** an eligible participant executes a command with a permitted working directory that prints standard output and standard error and exits with status 17
- **THEN** the result includes the distinct bounded streams, exit code, duration and truncation indicators. Redacted evidence identifies the thread, Agent version, Run, tool call, workspace and instance generation. The Agent can issue a corrected command.

#### Scenario: Refuse forged execution
- **WHEN** a caller lacks a grant, supplies a foreign instance, host mount, network setting or control credential, or attempts to execute after removal
- **THEN** the platform rejects the request before dispatch, discloses no foreign content and records a safe reason. A built-in helper can use only its caller's effective assignment, restrictions and budget.

### Requirement: Acquire and recycle instances on demand

The first authorized project operation SHALL create or reconnect one instance. Chat and procedure discovery alone MUST NOT allocate compute. The default idle interval SHALL be 15 minutes after the last active operation or explicit bounded handoff. Work in progress SHALL respect command and Run deadlines. Reclaiming an instance MUST NOT remove project data.

#### Scenario: Observe idle expiry and recovery
- **WHEN** a participant chats, runs a project command, reuses the instance and remains idle through expiry
- **THEN** no instance exists during chat alone, both operations use the same generation, the sidebar shows expiry and a later operation creates one new generation with an environment-reset notice.

#### Scenario: Handle provider failure and uncertain creation
- **WHEN** a create response is lost, an image is unavailable or the profile is revoked
- **THEN** the platform reconciles any live allocation before retry, reports a recoverable failure or denial, never attaches two instances to one writable project and never substitutes a less isolated profile.

### Requirement: Serialize foreground work and recover interrupted calls

Each project SHALL allow one foreground operation at a time across all Workers, including helper calls. Completed operations MUST reuse their recorded results on replay. A stale owner MUST NOT publish results. Unknown effects MUST prevent automatic repetition, including through checkpoint rerun. A new writer SHALL wait until the prior command is confirmed stopped or its instance is terminated.

#### Scenario: Compete for project access
- **WHEN** two Agents request writes in the same project while a third works in another project
- **THEN** the first two do not overlap, the third can proceed and a blocked request reaches a bounded busy result or acquires within its remaining budget.

#### Scenario: Recover after a Worker dies
- **WHEN** the Worker disappears after a command starts but before its outcome is durably recorded
- **THEN** a replacement reconciles the original operation. It reuses proven completion or reports an unknown outcome requiring human inspection. Neither takeover, tool retry nor rerun repeats an uncertain command. The old attempt cannot deliver a late result.

#### Scenario: Time out or cancel a command
- **WHEN** the caller cancels or the smaller of the command limit and remaining Run budget expires
- **THEN** the Worker requests termination, records the cause, distinguishes confirmed termination from uncertainty, stops further writes until safe and permits unrelated work to continue.

### Requirement: Isolate unresolved operations by project and preserve their history

An unconfirmed sandbox mutation MUST quarantine the affected project for all its participants. Quarantine SHALL block project operations at acquisition. Other projects and non-project work in different Runs MUST remain available. Only the current owner may acknowledge an inspected unknown outcome after confirmed termination. Acknowledgment MUST never authorize replay of the original operation or failed Run.

#### Scenario: Clear an alert without retrying the uncertain effect
- **WHEN** a developer loses the outcome of a dispatched command in shared project A and a tester tries to write to A
- **THEN** the tester and helpers receive `sandbox_quarantined` before dispatch for project files and commands, including forged calls. A dedicated reviewer in project B continues under Watchdog, and one active unknown is counted for A. A non-owner or premature acknowledgment fails.
- **WHEN** the owner confirms the stopped generation, inspects the retained state and acknowledges the incident
- **THEN** the active alert clears once when no other incident remains. A new deliberate operation is permitted. Rerun of the originating failed Run remains HTTP 409 with `rerun_write_outcome_unknown`, even after a later successful turn.

### Requirement: Stage named inputs through the same runner

The `execute` operation SHALL accept `inputs` as an ordered list of objects with `source` (an authorized virtual path) and `destination` (a unique relative path under the project inputs directory). It MUST allow staging alone by omitting `command`, report each source, destination, logical path, shell path, digest and source identity and reject empty requests, collisions and unauthorized sets before running a command or exposing partial copies.

#### Scenario: Stage duplicate display names without a shell
- **WHEN** two distinct previously read sources named input.csv are staged to a/input.csv and b/input.csv without a command
- **THEN** the result lists both unique logical and shell destinations in input order and records a staging receipt without starting a shell. An invalid or duplicate destination fails the batch.
- **WHEN** a shared text path is staged after a versioned read and a peer changes the text before write-back
- **THEN** import and write-back use the reader's checkpointed revision. The stale write returns `shared_file_conflict` even after Worker replacement. An explicit reread enables a deliberate revised submission.

### Requirement: Preserve head and tail diagnostics when truncating large command outputs

When a sandbox command's standard output or standard error exceeds `32 KiB`, the runner SHALL apply streaming lookahead credential redaction across incoming chunks before slicing head and tail buffers so secrets spanning the truncation boundary are scrubbed, retaining leading context, an explicit middle-truncation marker, and trailing diagnostics within `32,768` UTF-8 bytes.

#### Scenario: Capture both command startup header and final traceback from an oversized log

- **WHEN** an authorized sandbox command emits credentials both in its startup banner and straddling the `12 KiB` head truncation boundary, followed by over `64 KiB` of log lines and a final failure traceback
- **THEN** the returned stream reports `truncated=true`, redacts both the startup credential and the boundary-spanning credential without leaking trailing token characters, includes the middle-truncation marker and final traceback lines, and stays within `32,768` UTF-8 bytes.
