## ADDED Requirements

### Requirement: Isolate unanswered MCP requests

The Worker SHALL bound individual MCP response waits independently of transport inactivity and the run deadline. A timed-out read SHALL leave an identifiable failed receipt and permit other authorized work to proceed. A submitted write without an acknowledgment SHALL keep its existing reconciliation or unknown-outcome protection.

#### Scenario: A shared session stops answering one read

- **WHEN** a server accepts one read without a reply and answers its sibling
- **THEN** the read fails by the individual deadline and the sibling result remains available in declaration order
- **AND** subsequent calls use a fresh session after a transport timeout

#### Scenario: A submitted write times out

- **WHEN** a remote tool may have performed a mutation before the deadline
- **THEN** the Worker retains the write fence and does not repeat the mutation

### Requirement: Share confirmed model quota exhaustion across Workers

Workers SHALL temporarily suppress new model calls for the affected workspace and credential binding after a confirmed usage, spend or credit limit. They SHALL preserve the observed quota reason, leave unrelated bindings usable and permit later requests after the cooldown.

#### Scenario: Two Workers share a depleted binding

- **WHEN** one Worker receives a hard quota error and another Worker subsequently uses the same binding
- **THEN** the later request is blocked before contacting the provider and records the quota reason
- **AND** after cooldown a new request can proceed

#### Scenario: Independent credentials and transient rate limits

- **WHEN** a second binding remains healthy or the response indicates a short rate limit
- **THEN** the healthy binding remains usable and transient failures retain the existing bounded retry policy

### Requirement: Preserve a readable partial outcome on synthesis failure

The Worker SHALL keep failed synthesis visible as failed and preserve a bounded summary of available child answers, evidence references and gaps. Generic recovery messages SHALL omit raw tool payloads and unauthorized material.

#### Scenario: A parent cannot synthesize a large batch

- **WHEN** child assignments return mixed outcomes and parent synthesis fails
- **THEN** the thread shows a bounded partial account, missing assignments and the failure reason
- **AND** original tool receipts remain available under their existing access checks

### Requirement: Recover synthesis in a separate authorized run

An authorized initiating member SHALL be able to explicitly request a new synthesis run for the latest eligible failure using only retained evidence. The Worker SHALL retain model attribution, verification policy and source access checks. Each recovery run SHALL allow at most one synthesis request, no tool calls, no new delegations and no external action replay.

#### Scenario: Retry after quota recovery

- **WHEN** the original member requests synthesis after a failed final summary or parent merge with retained evidence
- **THEN** the task receives one separate metered synthesis run in its original thread
- **AND** duplicate requests for that failure and replacement Workers cannot create a second attempt

#### Scenario: Reject unsafe recovery

- **WHEN** another member requests recovery, the failure has been superseded, the source is revoked or an action remains unresolved
- **THEN** no synthesis request is sent to the model and no external work is dispatched
