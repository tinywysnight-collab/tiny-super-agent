## ADDED Requirements

### Requirement: Account for delegated work as one input budget

Native Workers SHALL share the dispatching Agent's input allowance across a delegation batch including the dispatch, child runs, summaries, compaction, evaluation and synthesis. They SHALL reserve estimated in-flight input before concurrent requests, reconcile with observed input, preserve per-run limits and reserve capacity for final delivery. Estimates SHALL NOT appear as billed usage.

#### Scenario: Competing children approach the collection boundary
- **WHEN** simultaneous requests could together consume the remaining collection allowance
- **THEN** Workers serialize admission, stop excess collection and retain room for bounded synthesis and verification
- **AND** a replacement Worker sees the same reservations and an independent request starts with its own allowance

#### Scenario: A summary would leave too little room for collection
- **WHEN** a native summary fits the applicable run or shared collection ceiling but the estimated summary and next collection request together would exceed it
- **THEN** the Worker checks both estimates against current reservations in one admission decision, records a budget skip, preserves retrieval references and sends no summary request
- **AND** when both fit, only the summary counts at admission and the actual next request undergoes its own admission check
- **AND** if the collection deadline expires before dispatch, no provider call occurs and a known unsent request consumes no budget

#### Scenario: A rejected attempt and an uncertain failure have different costs
- **WHEN** the provider rejects a request with HTTP 429 before generation and usage is unavailable
- **THEN** the Worker retains the audited failure and releases only that request's estimate wherever pending input is counted, including verification admission
- **AND** timeouts, interrupted streams, ambiguous failures and missing receipts retain their estimates until reported input replaces each estimate once, including usage received before a summary stream fails

### Requirement: Share immutable evidence within an authorized context batch

Isolated native Workers SHALL support bounded reads of saved successful read-only observations from the same batch and authorization scope, with receipt identity and without initiating a remote operation. An explicit fresh request SHALL remain live.

#### Scenario: A sibling needs the same observation
- **WHEN** an authorized child requests a window of a captured observation from the dispatch or a peer
- **THEN** it receives that window and a source reference while unrelated tasks, changed grants, disallowed tools and mutable live operations cannot be substituted

### Requirement: Preserve usable context when native history reduction is insufficient

The native Worker SHALL adapt semantic summary capacity to the effective model and input. It SHALL retain tool pairing and references to saved evidence when the last batches alone exceed the usable model window.

#### Scenario: A large recent exchange and a failed summary
- **WHEN** a summary fails or is truncated and even recent tool results exceed available space
- **THEN** the Worker records degradation, projects eligible observations to bounded references, preserves their originals and rejects any remaining irreducible overflow before dispatch

### Requirement: Bound native semantic compaction by provider progress

The native Worker SHALL request streaming semantic summaries on the active model when supported. It SHALL independently bound time to first meaningful output, time without further output and total time within the remaining collection interval. Only a complete, valid summary MAY enter history or the summary cache.

#### Scenario: A summary progresses beyond the previous timeout
- **WHEN** the model continues to deliver content or reasoning within the progress limits and finishes before the overall deadline
- **THEN** the Worker accepts the complete summary text, accounts for the attempt once and preserves the latest paired exchanges and retrieval references
- **AND** a provider returning a complete compatible JSON response can still supply a valid bounded summary

#### Scenario: A summary waits, stalls or reaches its overall deadline
- **WHEN** the first meaningful output is late, output stalls or the overall or collection deadline expires
- **THEN** the Worker distinguishes the timeout stage, discards partial output and uses deterministic compaction without another summary attempt for that reduction
- **AND** heartbeat traffic and empty events cannot extend progress limits, and continuing output cannot extend the overall deadline
