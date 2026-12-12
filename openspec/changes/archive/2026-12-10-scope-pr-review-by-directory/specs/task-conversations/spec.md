## ADDED Requirements

### Requirement: Directory-scoped PR evidence

The GitHub PR reader SHALL support per-call repository directories and supply only matching file patches to the reviewing agent when that scope is selected.

#### Scenario: Review selected directories

- **WHEN** the user requests a review limited to one or more directories
- **THEN** the tool guidance instructs the model to pass the requested scope, use matching patches directly and report its coverage, and scoped reads exclude unrelated files from the returned evidence

#### Scenario: Continue to the next page

- **WHEN** a full upstream page has no matches
- **THEN** the reader identifies the next page so later matching files remain discoverable

#### Scenario: Unrestricted review

- **WHEN** no directory filter is selected
- **THEN** the reader preserves the requested method and the full unfiltered business receipt and the model-facing view may render its contents for paging

### Requirement: Pageable PR patches and bounded review context

The Worker SHALL retain retrievable review evidence and bound the size of evidence text replayed to the model.

#### Scenario: Read a late hunk in an initially unfiltered result

- **WHEN** a file list arrives as a single MCP text block containing compact JSON with escaped multiline patches
- **THEN** the model can locate the filename and read a late hunk by physical line without fetching the full file, and the stored business receipt preserves the original result

#### Scenario: Review repeated file windows

- **WHEN** many reads from the same PR revision exceed the documented evidence budget
- **THEN** the outgoing request fits that evidence budget, retains recent relevant text, findings and coverage, and identifies earlier windows by retrievable reference with valid tool-call/result pairing

### Requirement: Streamed model turns during a review

The Worker SHALL consume supported model streams incrementally and assemble one model turn and its usage from the resulting events.

#### Scenario: A long generation keeps producing data

- **WHEN** total generation exceeds the configured read timeout but the interval between received data stays within it
- **THEN** the turn can complete, fragmented tool calls are assembled by index and validated before execution, and reported usage is counted once

#### Scenario: A stream stalls or ends prematurely

- **WHEN** no initial data arrives before the read deadline, the stream stalls, or it closes with an incomplete tool call
- **THEN** the execution log distinguishes the observed failure and records available first-data and last-data timings, incomplete calls never execute, and missing usage remains unreported

### Requirement: Run-local reuse of authorized MCP sessions

The Worker SHALL reuse initialization across calls to the same MCP server within a run and effective authorization identity, and release the session when that scope ends.

#### Scenario: Repeat reads and change identity

- **WHEN** one run reads several files with the same credential revision and another run or a changed credential accesses the same server
- **THEN** the first group initializes once, the new scope initializes separately, and the log distinguishes initialization time from operation time while preserving receipt order

### Requirement: Resume incomplete file reviews

The Worker SHALL preserve reviewed-file evidence, outstanding gaps and the reviewed revision when an individual read fails.

#### Scenario: An independent file read fails

- **WHEN** file B cannot be read and files A and C are reviewable
- **THEN** the assistant returns supported findings for A and C, identifies B and the reason for the gap, and a continuation on the same revision retries B using the saved results for A and C

#### Scenario: The revision or authorization changes

- **WHEN** a partial review resumes after the PR head changes or a credential expires
- **THEN** the Worker rechecks the revision before reusing findings and pauses operations requiring the credential until the authorized member reconnects

#### Scenario: A write has an unknown outcome

- **WHEN** an external publication loses its response after submission
- **THEN** the Worker reconciles the publication outcome before any repeat submission and exposes unresolved status if the outcome cannot be established
