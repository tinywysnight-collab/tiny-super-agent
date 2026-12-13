## ADDED Requirements

### Requirement: Recover a missing mandatory evidence call

For any task using native evidence verification, the platform SHALL allow at most one extra metered request per evaluation round when a normally completed response omits the sole mandatory lookup. The retry SHALL use the same lookup phase, authorized snapshot and prior results. An omitted call SHALL NOT count as a search, evidence delivery or a verdict. The platform SHALL retain all existing evidence, access and budget checks.

#### Scenario: Recover a missing initial lookup

- **WHEN** a mandatory initial lookup receives a normal stop with zero tool calls and admission still succeeds
- **THEN** the grader can repeat that step once, with a reminder to call the required tool
- **AND** a complete lookup permits a verdict within three physical requests including the omitted call

#### Scenario: Recover a missing follow-up lookup

- **WHEN** some checks matched and the mandatory follow-up ends normally without a call
- **THEN** the grader can retry just that step if the round still has its omission allowance, preserving the previous matches and gaps
- **AND** only two complete complementary searches permit a verdict within four physical requests including the omitted call

#### Scenario: Restrict recovery to an omitted call

- **WHEN** the response contains a wrong, premature, mixed, malformed or rejected call, an incomplete stream, a refusal or a transport failure, or the step allows a direct verdict
- **THEN** it earns no omission retry
- **AND** searches that run but miss evidence retain their existing follow-up rules and cannot earn a retry for an omitted call

#### Scenario: Guard the round limit across steps and replacement

- **WHEN** another omission occurs in the same round, admission fails or a Worker is replaced
- **THEN** no second omission retry can be sent, all prior physical requests still count and unresolved evidence cannot pass or start revision
- **AND** every new send checks current authority, snapshot, lease, budget, context, cooldown and deadline and each reported usage is counted once
- **AND** a separately admitted recheck after correction has a fresh round and cannot reuse previous search results

### Requirement: Explain mandatory evidence call outcomes

The execution log SHALL identify the required phase, whether the attempt is a retry, the outbound tool constraint and a bounded response classification. It SHALL exclude generated text, private reasoning, evidence, search terms, tool arguments, unknown names and raw response or error values.

#### Scenario: Inspect the omission and the next attempt

- **WHEN** a member inspects an evaluation with a missing call, a returned call or an unexpected response
- **THEN** the member can distinguish initial and follow-up attempts, omitted and returned calls and any retry in English and Simplified Chinese
- **AND** older events without diagnostics remain readable and an unverified answer remains visible
