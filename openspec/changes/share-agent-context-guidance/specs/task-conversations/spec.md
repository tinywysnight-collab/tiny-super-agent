## ADDED Requirements

### Requirement: Share context and budget guidance across native task stages

For any task type the Worker SHALL show the main Agent and native Grader the estimated free context of the selected model and remaining input, time and step allowances on each decision request. It SHALL increase guidance as context pressure rises, separately from cumulative input usage. The estimates SHALL NOT allocate additional budget or replace reported usage.

#### Scenario: Preserve the stable prefix on successive decisions

- **WHEN** the main Agent or Grader makes another decision
- **THEN** changing status and closing instructions are confined to the outgoing request tail, outside tool data
- **AND** the Worker leaves the system prefix and previous exchanges unchanged by these notices and does not accumulate them in conversation history

#### Scenario: Recalculate context for the actual request

- **WHEN** tools, results, reasoning, native compaction or a change of model alter the request size or window
- **THEN** the estimated free space and guidance reflect the projected request and selected window
- **AND** guidance progresses from normal operation through focused collection to closing with explicit gaps without disabling main Agent tools solely on this signal

#### Scenario: Share input across execution and verification

- **WHEN** a native run approaches its cumulative input limit
- **THEN** the Worker accounts for receipts and outstanding reservations, shows any narrower shared allowance and warns the main Agent at 20 percent remaining
- **AND** grading, compaction, correction and rechecks draw on the same ledger without a fixed per-stage split or a reset on recovery

### Requirement: Preserve grading evidence under context pressure

The Worker SHALL use the native rubric and read-only evidence tools within the frozen round allowance. It SHALL retain the original grading task and protect the newest complete inspection exchange, preserve output room and count only evidence present in the admitted view for the verdict and any correction.

#### Scenario: Reduce old inspection history by complete batches

- **WHEN** the projected grading request approaches the context limit
- **THEN** the Worker validates the full history before reducing it, removes only whole older batches and preserves call IDs, reasoning and paired results in order
- **AND** removed body rows do not support a verdict or enter correction as evidence and the Worker records numeric diagnostics without raw content

#### Scenario: Reserve the last affordable verdict

- **WHEN** the final physical slot is reached, context becomes critical or remaining input cannot fund another comparable request after this one
- **THEN** the Worker offers only the structured verdict, explicitly invites an unsupported verdict for gaps and rejects further file calls
- **AND** early grading is still allowed and no extra model send is granted

#### Scenario: Fail closed when protected inputs cannot fit

- **WHEN** the task, newest exchange and reserved verdict room cannot fit or the lease, source, deadline or available input disallows the request
- **THEN** the Worker does not send the inadmissible request, fabricate evidence, expose unauthorized data or claim successful verification
- **AND** the outcome distinguishes an exhausted context window from cumulative input exhaustion
