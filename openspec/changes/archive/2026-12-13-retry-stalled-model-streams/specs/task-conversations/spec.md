## MODIFIED Requirements

### Requirement: Retry a recoverable model call

For eligible collection requests the Worker SHALL retry a timeout that produced no output, a read timeout on an unfinished privately buffered event stream, a rate limit and a transport error with exponential backoff, and SHALL NOT retry an authentication failure or a content rejection. Reported usage SHALL be counted once per receipt. The reserved final summary SHALL make at most one provider attempt, including across retries, fallback and Worker replacement.

#### Scenario: A rate-limited call is retried

- **WHEN** the provider returns HTTP 429 for an eligible collection request
- **THEN** the Worker retries it with backoff, records the rate-limit class and the attempt count, and continues the run when a later attempt succeeds

#### Scenario: An authentication failure is not retried

- **WHEN** the provider rejects the model credential
- **THEN** the Worker records the authentication class, makes no further attempt and ends the run with that reason

#### Scenario: A retried call counts its usage once

- **WHEN** a model call is retried and a later attempt completes
- **THEN** the reported input and output of the completed attempt are counted once, and attempts that produced no output add nothing

#### Scenario: Replace a stalled collection response before delivery

- **WHEN** an eligible collection stream stalls on a read after the adapter has buffered text, reasoning or tool fragments and before a finish signal
- **THEN** the Worker discards the partial response and retries the same model decision with a fresh request ID under the existing backoff and fallback policy
- **AND** no partial answer, reasoning or tool arguments reach history, checkpoints, diagnostics or tool dispatch

#### Scenario: Preserve prior actions on a stream retry

- **WHEN** the preceding decision completed a tool action and the current unfinished stream includes another proposed call
- **THEN** the retry keeps the accepted exchange and never replays the earlier tool or executes the discarded proposal
- **AND** only a complete replacement can supply a new action through the existing authorization and dispatch mechanisms

#### Scenario: Enforce admission on every replacement

- **WHEN** a stalled response qualifies for another attempt
- **THEN** each send remains subject to the current lease, evidence access, cooldown, deadline, attempt window, task limits and applicable shared budget, including on a configured fallback
- **AND** denial or exhaustion cannot create unbounded retries or bypass the reserved summary limit

#### Scenario: Keep terminal and noncollection decisions closed

- **WHEN** a refusal, finish signal, known malformed action, nonstreaming partial body or non-timeout interruption occurs, or the operation is outside eligible collection
- **THEN** the new partial stream retry does not apply
- **AND** cancellation, content rejection, truncation, reserved synthesis, grading and compaction retain their existing policies

#### Scenario: Account for a stalled attempt without publishing its content

- **WHEN** the stream stalls with reported usage or with no input receipt
- **THEN** the Worker records the failure against its own request, counts any reported usage once and retains the input estimate when input usage is missing
- **AND** a replacement has a separate request and usage record, fresh remaining balances and no duplicate completed decision
