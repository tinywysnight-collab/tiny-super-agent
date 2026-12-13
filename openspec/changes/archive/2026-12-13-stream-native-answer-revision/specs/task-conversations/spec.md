## ADDED Requirements

### Requirement: Stream and recover one tool-free answer revision

A valid native rubric request on an eligible draft SHALL allow at most one logical revision followed by at most one fresh grading round with the frozen criteria. The Worker SHALL reuse the bound model and the same authorized task, draft, feedback and observations without enabling tools. The single-reservation transport policy for revision is extended only for one metered timeout replacement within the same lease. No other grading or collection allowance is extended.

#### Scenario: Stream a revision and recheck only its completed answer

- **WHEN** a native evaluation requests a permitted revision on a stream-capable connection
- **THEN** the adapter requests streamed usage, buffers the output privately and admits only complete, nonempty tool-free text to the fresh evaluation
- **AND** a complete compatible JSON response and the previously negotiated JSON-only mode remain supported
- **AND** only a passing recheck may replace the original draft, with no further revision after any second verdict

#### Scenario: Replace one timed-out revision attempt

- **WHEN** the first revision times out before receiving output or stalls while buffering unfinished text or reasoning
- **THEN** the same Worker MAY make one replacement request for the identical revision input under the original lease and deadline
- **AND** the adapter discards all fragments, does not restart collection or the first grade and never sends a third revision request
- **AND** each streaming attempt allows 30 seconds to first meaningful output and 30 seconds of inactivity with at most 300 seconds total per request, bounded by the remaining task time

#### Scenario: Keep terminal revision failures closed

- **WHEN** a revision reaches its total deadline, is cancelled, refuses, truncates, signals completion before a trailing stall, attempts a tool, returns a partial nonstreaming body or fails outside the eligible timeout cases
- **THEN** no timeout replacement is granted and no unverified text or partial action is delivered
- **AND** failure or timeout of the replacement preserves the original draft and cannot consume another evaluation

#### Scenario: Meter each revision attempt under current admission

- **WHEN** an original revision or its replacement is about to be sent
- **THEN** the platform checks the lease, evidence, model binding, cooldown, context, remaining time, turn and input limits including any shared allowance
- **AND** the execution log distinguishes physical attempts with unique request IDs, stage, timing and a replacement link, and accounts once for reported usage or reserves the input estimate if input usage is unknown
- **AND** the log excludes prompts, fragments, reasoning and feedback, and grading request counts stay independent

#### Scenario: Preserve the revision boundary across Worker replacement

- **WHEN** the Worker loses its lease or a replacement Worker finds an existing revision reservation
- **THEN** the replacement cannot repeat the revision, claim a timeout retry or publish an unchecked correction
- **AND** an already committed passing answer remains available and protected drafts retain their existing restrictions
