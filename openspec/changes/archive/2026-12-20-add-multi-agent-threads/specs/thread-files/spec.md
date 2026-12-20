# thread-files Specification

## MODIFIED Requirements

### Requirement: Deliver immutable files inside the current thread

An authorized main Agent SHALL use `export_file(path)` to deliver a bounded snapshot of an ordinary supported text file (from its private working root or the thread's `/shared/` directory) or a validated generated image as a downloadable thread file. Access MUST follow current thread visibility rules, rejecting protected sources, oversized output and URLs, and keeping delivered snapshots immutable.

#### Scenario: Turn a data attachment into a downloadable report

- **WHEN** a member attaches a CSV containing `A,7` and `B,11`, asks for a Markdown total, then asks the Agent to edit the working copy
- **THEN** the Agent can read the text via `read_file`, deliver a report containing 18 and change its working file. The original download still contains 18 after refresh, while an unauthorized member cannot retrieve it.

#### Scenario: Deny a protected export and retry with a working file

- **WHEN** an Agent tries to export a skill, raw receipt, another scope's file or a remote URL and then exports its own valid text report
- **THEN** only the valid snapshot appears in the thread, with a safe display name and download disposition. No public link or external upload is created.

#### Scenario: Export a collaborative /shared/ report after peer edits

- **WHEN** `@architect` writes `/shared/summary.md`, `@security-reviewer` updates `/shared/summary.md` via `apply_patch`, and `@architect` calls `export_file("/shared/summary.md")` before editing `/shared/summary.md` again
- **THEN** the exported thread download captures the exact post-review bytes at export time, later mutations to `/shared/summary.md` leave the downloaded artifact unchanged, and each file mutation and export records attributable receipts under its executing Agent's run.

### Requirement: Route attachments only to compatible Agents

For automatic assignment (workspace-wide or within an existing thread's `task_agents` roster) the Router SHALL consider only authorized candidate versions that can read the complete attachment set on their effective primary connection. When a message explicitly targets one or more Agents, every targeted Agent MUST satisfy the same media eligibility rule at selection, submission and dispatch without sending media to Router.

#### Scenario: Filter candidates by the whole attachment set

- **WHEN** a message has one PNG and one PDF and the workspace offers an image-only Agent, a PDF-only Agent and an Agent with file read access, image input and either permitted PDF mode
- **THEN** only the third Agent qualifies and is assigned directly. An Agent lacking `read_file` cannot qualify for this media request. If several qualify, the normal selection rules operate exclusively on those candidates. The routing model's own media settings do not determine eligibility.

#### Scenario: Report when no single Agent can accept the files

- **WHEN** the member combines individually supported files for which no one eligible Agent supports the full set
- **THEN** the composer immediately reports the conflict and offers removal or a compatible selection. The server rejects submission with HTTP 422, preserves the unsent draft and stages no new unsupported file. No routing or Agent call occurs. Removing the conflicting attachment permits revalidation.
- **WHEN** the final compatible candidate loses permission after the message was accepted but before assignment
- **THEN** no incompatible Agent receives the files. The existing task reports the routing error and recovery action without creating another submission or pretending the accepted message was unsent.

#### Scenario: Validate attachments across multi-Agent thread mentions and roster routing

- **WHEN** a multi-Agent thread contains multimodal `@architect` (`image` enabled) and text-only `@backend` (`input_media = []`), and a member attaches a PNG first with `"@architect @backend Review this diagram"` and then retries with no `@mention` (or with `"@architect"` alone)
- **THEN** the explicit `"@architect @backend"` submission is rejected with HTTP 422 naming `@backend` and its incompatible model while preserving the draft and staged PNG, whereas the unmentioned submission routes directly to `@architect` (the sole eligible active thread Agent) and a subsequent text-only `@backend` turn that attempts `read_file` on that earlier PNG receives a safe text limitation notice without raw binary blocks.
