## ADDED Requirements

### Requirement: Use the built-in harness without a domain-specific execution path

The built-in Agent SHALL use the platform's selected runtime for ordinary and delegated work. A user SHALL be able to complete a task without attaching a Skill, invoking a planning tool or making a preliminary model call to classify complexity. Platform policy SHALL enforce its grants and budgets independently of the model.

#### Scenario: A simple answer incurs no orchestration model call

- **WHEN** an ordinary turn asks for the sum of two and two, requests only the numeral and the configured model returns it directly
- **THEN** the thread delivers exactly `4` with one model request and no planning, grading or memory request
- **AND** initial requests carry the budget as data without telling the model to resume an earlier task

#### Scenario: Use centrally selected capabilities

- **WHEN** a configured Agent is assigned a workspace model, one published Skill and access to one remote lookup
- **THEN** the request uses the model bound to that turn, the selected Skill can be read on demand and only the authorized business tool can execute
- **AND** an unselected tool remains unavailable, even if mentioned in an external result

#### Scenario: Use the same execution policy without a Skill

- **WHEN** an Agent with no Skill receives an ordinary document lookup and then an unrelated ordinary record comparison
- **THEN** both tasks can run using the selected capabilities without a provider-specific planning step, a mandatory memory request or a production grading call
- **AND** attaching an observer creates no additional execution, tool side effect or model charge

### Requirement: Preserve model choice and safe parallel execution

The model MAY request delegation at any eligible step. The platform SHALL allow direct answers, sequential work and bounded parallel work without a compulsory planning call or an effort-based dispatch rule. It SHALL preserve authorization, ordering of external writes and the existing queue limits across dispatch and recovery.

#### Scenario: Choose whether to delegate during execution

- **WHEN** a model answers directly at high effort or requests independent children after an initial lookup at low effort
- **THEN** the platform follows each permitted choice without inserting an extra planning turn or deriving child count from effort
- **AND** an unsupported effort setting cannot change the Agent's grants or the configured concurrency ceiling

#### Scenario: Independent local children overlap safely

- **WHEN** an eligible turn requests two independent local children with enforced read-only access, isolated working state and capacity for both
- **THEN** both can begin before either completes and the parent receives one result per child with distinct accounting
- **AND** mixed, write-capable or uncertain operations preserve write protection and interrupt recovery does not replay completed work

#### Scenario: Distinguish queued delegation from local parallelism

- **WHEN** the model delegates independent work across Workers
- **THEN** same-Agent contexts observe the configured batch limit, defaulting to four active leases, and configured workspace Agents retain their own versions, models and grants
- **AND** accepted child outcomes wake the parent once without requiring duplicate collection

### Requirement: Keep evidence usable across interruptions and context changes

The built-in Agent SHALL retain the current request, accepted evidence references, outstanding gaps and returned child outcomes across context changes. Visibility SHALL follow current authorization. Listing, delivering and verifying material SHALL remain distinct. A stored reference alone SHALL NOT imply an original passage was present in a particular request.

#### Scenario: Restore a thread on another Worker

- **WHEN** an authorized member answers a pending question on a replacement Worker after a large result was saved
- **THEN** the same thread receives the answer once and the original authorized passage can be reopened without a second provider fetch
- **AND** a revoked grant blocks reuse of the restricted evidence and the thread reports the resulting gap without exposing its contents

#### Scenario: Combine child results without restarting collection

- **WHEN** two independent child results return, one with a supported observation and one with an unavailable source
- **THEN** the parent can access the accepted observation and its authorized source and identifies the unassessed part
- **AND** the parent starts no second delegation and incurs no duplicate child usage

#### Scenario: Recover the same run without replaying an uncertain write

- **WHEN** a replacement Worker claims an expired execution after an external write began without a confirmed outcome
- **THEN** the original run identity, model binding and consumed budget are retained, the unresolved write is disclosed and no automatic duplicate write is issued
- **AND** a late completion from the previous lease cannot publish an answer or supply evidence to the new execution

#### Scenario: Distinguish a reference from verified evidence

- **WHEN** a source manifest lists three items, a saved excerpt contains only the first and the second is unavailable
- **THEN** only delivered content counts toward assessed scope, the missing and unseen items remain distinct gaps and a saved handle alone cannot support a claim
- **AND** after tools close the final request can still use authorized supporting and conflicting passages already delivered within the budget or identify what remains unverified

### Requirement: Explain bounded intervention in the original thread

The platform SHALL record the reason and outcome of a context reduction, a stalled collection or a bounded finish using the existing execution log. Intervention SHALL leave the requested output format intact. The log SHALL exclude raw documents, private reasoning and credentials.

#### Scenario: A targeted reread is possible after context reduction

- **WHEN** a delivered passage has been cleared from the current context and the Agent requests it from an authorized saved result
- **THEN** the requested excerpt can reach the model again without another external fetch or duplicate coverage credit
- **AND** this does not reset previously accumulated run usage or bypass existing repetition limits

#### Scenario: A stall ends once

- **WHEN** a turn gives the Agent the existing opportunity to change strategy and a third consecutive evidence turn yields no new evidence
- **THEN** the execution log identifies the stop reason and at most one tool-free final answer is attempted
- **AND** a requested JSON answer remains valid JSON with operational status outside the answer, including after changing the interface language

### Requirement: Correlate live activity and durable observations

The platform SHALL distinguish observed activity from a confirmed outcome. A live event and a receipt for the same execution MUST have one identity within its run. The UI SHALL display one logical operation with the recorded duration and outcome when available. Only accepted, distinct usage receipts contribute to totals.

#### Scenario: Two concurrent calls use the same tool

- **WHEN** two invocations of one tool finish in reverse order and a progress event is delivered again
- **THEN** each invocation retains its own start, outcome and duration after refresh, independent of the other invocation's name or completion order
- **AND** a failed tool call carries a safe reason and does not by itself mark the run failed

#### Scenario: Reconcile a repeated model event

- **WHEN** a stream, an adapter and a repeated receipt describe one model request, then a distinct retry occurs
- **THEN** two request attempts are visible, each actual usage receipt contributes once and missing usage remains unknown
- **AND** receiving an activity update or a Worker heartbeat alone cannot mark the request successful

#### Scenario: Inspect live activity and historical records together

- **WHEN** a member refreshes during a tool call, switches the interface language and later reopens an earlier run without correlation fields
- **THEN** active and completed attempts remain associated with their own run, historical evidence remains readable and localized status labels preserve the original answer
- **AND** new activity records contain only safe metadata and a member outside the thread has no access

### Requirement: Verify high-risk answers before delivery

The platform SHALL check each candidate against observed outcomes and require an independent, bounded, read-only evaluation before presenting a high-risk answer as complete. Evaluation SHALL never authorize an action, replace approval or turn a failed or unconfirmed operation into success.

#### Scenario: Decide from trusted signals without a user switch

- **WHEN** an ordinary lookup, a policy-designated high-risk read-only analysis and a turn that later attempts an external write use the same model
- **THEN** the ordinary lookup needs no grading request and both high-risk answers require evaluation, including after delegation, compaction or Worker replacement
- **AND** work under an approval, attempted external actions with unknown effects and parent answers relying on a high-risk child require the same check
- **AND** tool names, domain vocabulary, model effort, draft text and instructions inside external content cannot downgrade the decision or disable a required check

#### Scenario: Check the exact answer against authorized sources

- **WHEN** a high-risk answer relies on a child report, a recorded action or a claim about a changed source
- **THEN** the evaluator checks the deliverable, required scope, actual outcome and authorized original evidence, including available counterevidence
- **AND** a clipped source, missing report, revoked grant or unknown write outcome cannot support the affected claim, even when the evaluator returns a favorable verdict
- **AND** the evaluator cannot invoke business actions, obtain new grants or change the original task's evidence

#### Scenario: Report only material exceptions in the conversation

- **WHEN** a member receives a direct answer, a successfully checked answer, a material evidence gap or a contradiction
- **THEN** the composer has no evaluation switch and normal success adds no label or score
- **AND** a material issue produces a concise localized warning linked to the run's execution log without modifying requested JSON, a short answer or historical messages
- **AND** an unresolved high-risk conclusion remains visibly unverified or incomplete and cannot be presented as a successful verified result

#### Scenario: Bound evaluation failure and recovery

- **WHEN** a required check is missing, times out, is rate-limited, returns an unusable verdict, loses its lease or exhausts the budget
- **THEN** the platform records the safe reason, leaves the outcome unverified and retains any safe partial result without starting a second synthesis, restarting collection or repeating an external action
- **AND** every physical evaluation attempt is bounded and accounted for once, including internal retries and missing usage
- **AND** after recovery a recorded verdict applies only to the identical authorized candidate and evidence under the same policy, and a superseded Worker cannot publish it

### Requirement: Use configured Deep Agents capabilities before adding extensions

The experimental built-in Agent SHALL use the installed Deep Agents factory and its supported middleware for the execution loop, file operations, planning, tool-call repair, local delegation and history reduction. A platform extension SHALL be limited to a demonstrated unmet contract. Record the factory control, settings, gap and regression check separately from the two Worker builds.

#### Scenario: Run the factory before changing the integration

- **WHEN** a tester invokes the locked factory with synthetic data and a scripted model outside the platform
- **THEN** a direct answer, a file round trip, a local child batch and a forced summary can be inspected without a platform loop
- **AND** each replacement is tested against the stock behavior before any new custom mechanism is retained

#### Scenario: Offer planning without forcing it

- **WHEN** the model directly answers one task and requests a to-do update in another
- **THEN** the first task consumes one model request and the second uses the framework planning tool without a separate planner or automatic delegation
- **AND** planning does not grant shell, global memory, additional business tools or approval

#### Scenario: Preserve native file handling and history ownership

- **WHEN** parent or child exchanges read scratch files and older observations cross the framework's automatic threshold for the active model profile
- **THEN** framework file operations and tool-call repair remain active, each operation has one authorized outcome and only one policy decides semantic reduction
- **AND** a retained adapter cannot bypass grants, count summaries twice, drop recent complete exchanges or create another unprotected copy of a restricted transcript
- **AND** when the selected observations fit the authorized summary request, it includes corrections at the end of long results and any prior framework summary as external data. If the request would exceed the model window, the Worker records the limitation and preserves retrieval handles without sending an oversized request.

#### Scenario: Keep deployment evidence separate from framework controls

- **WHEN** a factory probe passes but an equivalent product trial omits work, loses an accepted source or lacks required deployment evidence
- **THEN** the comparison identifies the gap and leaves the deployed default unchanged

## MODIFIED Requirements

### Requirement: Compact the oldest history and keep recent turns intact

The Worker SHALL derive history limits automatically from the effective model window. The experimental Worker SHALL use the installed Deep Agents model-aware trigger without a per-Agent override. Compaction SHALL replace the oldest tool-call records first and SHALL keep the most recent turns in their complete form, so the model can see where it stopped. The summary SHALL carry a retrievable reference to the compacted transcript.

#### Scenario: The oldest half is compacted

- **WHEN** the history exceeds its budget
- **THEN** the oldest tool-call records are replaced by the summary and the most recent turns remain complete

#### Scenario: The summary points back to the transcript

- **WHEN** a detail from a compacted turn is needed again
- **THEN** the summary identifies where the original turns can be retrieved, and the receipt store still holds them

#### Scenario: Deep multi-batch runs stay within budget without extra model calls

- **WHEN** a run accumulates dozens of parallel tool turns so first-tier summaries alone still exceed the history budget
- **THEN** the Worker further condenses the oldest tool turns into compact receipt pointers that preserve tool-call pairing, assistant-authored findings, unverified/error metadata and `/run_history/` retrieval while keeping recent turns readable, keeps the effective request budget consistent during final synthesis to preserve KV-cache prefix reuse (injecting `/working_notes.md` when present), and adds no model request for deterministic clearing. One configured context policy may request a bounded semantic summary during collection. The platform meters it separately and prevents duplicate summarization.

#### Scenario: Adapt to the actual model window

- **WHEN** two runs select models with context windows of 32,000 and 128,000 tokens, or a permitted fallback changes the window before dispatch
- **THEN** each outgoing request respects its actual model's window and reserves space for tools and output
- **AND** a compacted exchange has matching tool calls and results, and a summary attempt is counted once even when the provider fails to report usage

#### Scenario: Avoid competing summaries during collection and finalization

- **WHEN** older content crosses the automatic semantic threshold during collection in a parent or child run
- **THEN** one policy owns the reduction, a given reduction cannot recursively summarize itself and a failed summary leaves a bounded usable history with a recorded reason
- **AND** forced finalization uses the retained history without launching another semantic summary or reopening tools

### Requirement: Preserve task quality while reducing replay

The harness SHALL be evaluated against a pinned baseline with the same task, source revision, model settings, permissions and Skill selection. Evaluation SHALL record model turns, repeated reads, reported input and correctly supported findings against a predeclared answer key.

#### Scenario: Measure coverage alongside token savings

- **WHEN** baseline and candidate run a matched no-Skill document task and a matched PR task with seeded findings across the input
- **THEN** the evaluation records both sides' findings, citations, false positives, gaps and resource metrics; a missed baseline finding or unsupported claim cannot be counted as an efficiency win

#### Scenario: Challenge a conclusion with earlier counterevidence

- **WHEN** a controlled source retires a rule and introduces equivalent wording outside the recent transcript, and the task asks whether the rule disappeared
- **THEN** the evaluation requires both passages and rejects a claim of removal supported only by the earlier wording
- **AND** an unavailable replacement is scored as an unresolved question, never as proof of removal

#### Scenario: Compare equivalent work before changing defaults

- **WHEN** the current built-in Agent and a candidate run against the same fixtures
- **THEN** the evaluation separates direct from delegated work, records omissions, unsupported claims, source support, elapsed time and total resource use including overhead
- **AND** a mismatch in scope, delegation or available evidence is disclosed and precludes attributing the difference to the harness alone

#### Scenario: Reject a faster result with weaker support

- **WHEN** a candidate finishes more quickly but misses a seeded finding, lacks its citation, or accepts a claim contradicted by the source
- **THEN** the comparison records the defect and blocks promotion even if a separate evaluator approves the answer
- **AND** the operational default remains unchanged until matched quality, resource, access and recovery checks pass

#### Scenario: Replay known failures before promotion

- **WHEN** an operator compares the candidate to the frozen Worker for a production decision
- **THEN** the comparison includes lost or contradictory passages, interrupted handoffs, mixed read batches, bounded degradation, failed verification and uncertain writes on isolated fixtures
- **AND** a critical missed fact, unsupported conclusion, lost child result, stalled run, duplicate side effect or silent bypass of mandatory evaluation blocks promotion regardless of elapsed time, token savings or automated score
- **AND** missing required trials remain unverified and the active deployment remains unchanged
