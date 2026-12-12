## ADDED Requirements

### Requirement: Remember delivered tool evidence

The Worker SHALL expose delivered intervals and outstanding evidence to the next turn for any authorized tool. It SHALL merge coverage within a snapshot, or across receipts only when authorized origin, resource ID, immutable revision, representation and source coordinates match. Call signatures identify requests independently of source identity. Delivery alone SHALL NOT establish a review finding.

#### Scenario: Manifest and item windows retain their source coordinates

- **WHEN** the model receives only a collection manifest preview
- **THEN** the Worker credits no source lines for that preview
- **AND** a read of an item contributes only its delivered lines translated to the parent source, with no double credit on overlapping root reads

#### Scenario: Unsuccessful queries do not establish progress

- **WHEN** consecutive queries miss keys or return no matches in a saved collection
- **THEN** each such turn advances the no-progress streak regardless of the key or filter spelling
- **AND** only new nonempty successful results on that source count as new matches

#### Scenario: Read overlapping windows

- **WHEN** an Agent receives lines 1–40 and then 31–60 of the same source at the same revision
- **THEN** its next turn can identify lines 1–60 as delivered, including 20 new lines from the second read
- **AND** a different saved-result handle for the same source and representation preserves that coverage

#### Scenario: Opaque pages have no shared identity

- **WHEN** two independent tools or requests return overlapping plain text without a verified common snapshot or stable versioned resource identifier
- **THEN** the Worker retains separate receipts and does not claim merged source coverage from matching text, arguments or line numbers alone

#### Scenario: Recover coverage within the same run

- **WHEN** a replacement Worker resumes the same run and authorization on the same returned revision
- **THEN** the Worker restores the delivered ranges and consecutive no-progress count
- **AND** another revision, task or authorization scope cannot inherit that coverage

#### Scenario: Track a source that is not a pull request

- **WHEN** an enabled tool from any registered server returns a multi-line document that the Worker saves as evidence and the Agent reads two windows of it
- **THEN** the next model turn identifies the delivered lines of that document, with no pull request URL, provider preset or selected Skill anywhere in the thread

### Requirement: Summarize a run that stops gathering evidence

The Worker SHALL evaluate progress once per completed evidence-gathering model turn. An evidence turn is a turn that returns or reads back saved evidence. Three consecutive evidence turns with no new evidence SHALL end evidence collection and allow at most one tool-free summary request for that run. The thread SHALL retain the trigger, existing evidence and actual model outcome.

#### Scenario: Course correction before synthesis

- **WHEN** two consecutive evidence turns deliver no new evidence
- **THEN** the next ordinary model request includes the repeated references and known gaps with an opportunity to change approach, without an extra model call
- **AND** new evidence resets the streak; one more stale evidence turn triggers the existing synthesis reservation

#### Scenario: Resume productive reading

- **WHEN** two turns repeat earlier evidence and the next batch of reads or searches delivers at least one previously unseen source line
- **THEN** the consecutive count resets to zero, even if other calls in that batch repeat earlier evidence

#### Scenario: Repeated searches and reads trigger synthesis

- **WHEN** three consecutive evidence turns yield only previously delivered lines or matches, empty results, or failed calls
- **THEN** the Worker records the transition once in the execution log and issues a summary request without tools
- **AND** the final reply identifies supported findings, the scope actually assessed and any remaining gaps

#### Scenario: A summary request is rate-limited

- **WHEN** the provider returns HTTP 429 during forced synthesis
- **THEN** the run records the provider failure and retains its available evidence and findings
- **AND** the Worker does not restart evidence collection or report a completed review

#### Scenario: A turn without saved evidence is not an evidence turn

- **WHEN** an Agent completes turns that neither return nor read back saved evidence, or recovers previously unseen non-empty lines of a compacted turn via `/run_history/` alongside a saved-evidence reread
- **THEN** the Worker records no progress penalty for non-evidence turns and resets the no-progress streak only when `/run_history/` delivers new non-empty line intervals (ignoring empty pages or repeated lines requested with different limits)

### Requirement: Continue with an unavailable source

The Agent SHALL continue with available evidence when an authorized source is unavailable and SHALL disclose that source in the thread report. A tool description, an Agent instruction or a selected Skill MAY supply the localized label for an unavailable source; the Worker SHALL NOT derive one from a provider name.

#### Scenario: An optional source is unavailable

- **WHEN** an enabled tool denies access to a source the Agent requested while other evidence is available
- **THEN** the failed call remains visible as a receipt, the Agent can deliver its findings from the available evidence, and the report identifies the source as unverified in the workspace language
- **AND** the Worker does not retry with another credential or infer a result for the unavailable source

#### Scenario: A denied write remains a failed operation

- **WHEN** a publication or other operation outside the read policy is denied
- **THEN** the Worker retains the original failure or approval flow and does not report a successful write

### Requirement: Return an ordinary tool failure to the model

The Worker SHALL return a provider error, an invalid argument or an unreachable endpoint to the model as that call's failed result and SHALL continue the run. Authentication, authorization, approval, lease supersession and unresolved publication outcomes SHALL keep their existing behavior.

#### Scenario: A failing tool call does not end the run

- **WHEN** an enabled tool returns a provider error, an invalid argument or an unreachable endpoint during a multi-step task
- **THEN** the model receives the failure and its reason as that call's result, the run continues, and the final reply reports what the failed call prevented

### Requirement: Bound evidence replay and expose saved results

The Worker SHALL bound the evidence text replayed to the model and SHALL expose the size and outstanding positions of every saved result. It SHALL apply one eviction threshold to tool results and a separate, larger read-back window to reads of saved evidence, and SHALL evict by result size rather than by tool identity.

#### Scenario: Read distinct windows together

- **WHEN** a saved result exceeds the inline limit
- **THEN** the model receives its first bounded window, its total length and the positions of its outstanding windows, and can request several windows by offset in one turn without searching for names first
- **AND** the preview encourages reading large windows or batching multiple `read_file` calls in one turn while treating any raw JSON wrapper as secondary so models avoid tiny serial slices and redundant raw-JSON rereads

#### Scenario: A short result is not paged

- **WHEN** a tool result fits within the inline limit
- **THEN** the model receives it in full and the Worker creates no saved handle for it

#### Scenario: Index and unpack large structured collections

- **WHEN** an enabled tool returns a large JSON object containing multi-line string fields or a JSON collection of structured records exceeding the inline limit
- **THEN** the Worker renders multi-line string fields as physical lines rather than single-line escaped strings, preserves the lossless payload under the raw handle, and for collections of eight or more records exposes a line-offset index handle in the preview derived solely from short scalar attributes without hardcoding provider field names

### Requirement: Reserve one summary at the run input budget

The Worker SHALL transition to at most one tool-free summary when cumulative reported input for that run reaches 1,500,000 tokens, including cached input once and excluding output, and SHALL reserve a default 600-second finalization window (bounded separately by the per-call stream idle read timeout) for that summary. The log and report SHALL explain the collection stop and expose outstanding coverage. A failed parent summary SHALL retain its actual failure cause.

#### Scenario: A final answer arrives at the limit

- **WHEN** the run reaches the input or turn limit on a model response that already provides its final answer
- **THEN** the Worker publishes that answer and records the receipt without requesting another summary

#### Scenario: Cross the limit while proposing tools

- **WHEN** a model receipt brings a run to or above the threshold and requests more tools
- **THEN** the Worker suppresses those calls, records the cumulative input and limit, and attempts one summary using available evidence within the remaining finalization interval
- **AND** a replacement Worker cannot repeat a reserved summary or reset the run budget

#### Scenario: Summary fails after the limit

- **WHEN** the summary fails or is rate limited
- **THEN** the execution log identifies the summary stage and failure cause and the run retains existing evidence

#### Scenario: Missing usage cannot prolong a tool loop

- **WHEN** the provider omits usage and the Agent continues proposing calls with short results
- **THEN** the finite default run turn ceiling applies without a Skill, suppresses the crossing proposal and permits one tool-free summary; missing input remains unreported

#### Scenario: The budget does not depend on the task

- **WHEN** an Agent chats, reads metadata only, or calls an enabled tool that returns no saved evidence
- **THEN** the run input budget still applies and the Worker adds no review guidance or provider instruction to the platform prompt

### Requirement: Execute a tool batch concurrently and keep receipt order

The Worker SHALL execute the tool calls of one model turn concurrently where the tools permit it and SHALL commit their receipts in the order the model declared them. Coverage accounting SHALL treat the batch as one progress decision.

#### Scenario: Batch independent reads

- **WHEN** a model turn proposes several independent reads
- **THEN** their durations overlap, their receipts appear in model-declared order, and the coverage event for that turn is recorded once

#### Scenario: One failing or cancelled call does not disrupt sibling reads

- **WHEN** one call in a concurrent read batch fails on a shared MCP session or is cancelled while waiting to commit its receipt
- **THEN** in-flight sibling reads on that session are not torn down out from under them, teardown errors do not mask authorization failures or leak other open sessions, and later slots in the batch are still released without deadlock

### Requirement: Classify a failed model call

The Worker SHALL classify each model call failure as a timeout, a rate limit, an authentication failure, a content rejection or a transport error, and SHALL record that class and the attempt count in the execution log. The per-call timeout SHALL be separate from the run deadline.

#### Scenario: A call that exceeds the read timeout

- **WHEN** a model call produces no output before the per-call timeout
- **THEN** the Worker records a timeout rather than an undifferentiated model failure, and the run deadline still applies separately

### Requirement: Retry a recoverable model call

For eligible collection requests the Worker SHALL retry a timeout that produced no output, a rate limit and a transport error with exponential backoff, and SHALL NOT retry an authentication failure or a content rejection. Reported usage SHALL be counted once per receipt. The reserved final summary SHALL make at most one provider attempt, including across retries, fallback and Worker replacement.

#### Scenario: A rate-limited call is retried

- **WHEN** the provider returns HTTP 429 for an eligible collection request
- **THEN** the Worker retries it with backoff, records the rate-limit class and the attempt count, and continues the run when a later attempt succeeds

#### Scenario: An authentication failure is not retried

- **WHEN** the provider rejects the model credential
- **THEN** the Worker records the authentication class, makes no further attempt and ends the run with that reason

#### Scenario: A retried call counts its usage once

- **WHEN** a model call is retried and a later attempt completes
- **THEN** the reported input and output of the completed attempt are counted once, and attempts that produced no output add nothing

### Requirement: Back off without amplifying load

The Worker SHALL wait exponentially between retries, SHALL add random jitter to each wait, and SHALL honor a provider's Retry-After indication when one is present. It SHALL bound the attempt count and the total elapsed retry wait time without truncating an already-started retried or non-streaming compatibility response, which SHALL retain its own per-call timeout. It SHALL NOT layer its own retries on a client library that already retries.

#### Scenario: Concurrent runs do not synchronize

- **WHEN** several runs retry the same provider after a rate limit
- **THEN** their waits differ, so they do not arrive together

#### Scenario: A Retry-After indication is honored

- **WHEN** the provider indicates a retry delay
- **THEN** the Worker waits at least that long instead of its own computed delay

#### Scenario: A retried response keeps its full generation timeout

- **WHEN** an eligible collection request retries after HTTP 429 or downgrades from streaming for compatibility, and the subsequent response streams or completes over longer than the retry wait budget
- **THEN** the Worker allows that response to complete under its per-call timeout and also flushes any trailing SSE event before EOF or tool-call delta lacking an explicit index

### Requirement: Separate an exhausted quota from a transient rate limit

The Worker SHALL distinguish a rate limit that clears with time from one that reports an exhausted credit balance, a spend limit or a usage limit. An exhausted limit SHALL NOT be retried and SHALL end the run with a reason that identifies the quota.

#### Scenario: An exhausted credit balance is not retried

- **WHEN** the provider reports an exhausted credit balance, spend limit or usage limit
- **THEN** the Worker makes no further attempt and ends the run with a reason that identifies the quota

#### Scenario: A transient rate limit is retried

- **WHEN** the provider reports a rate limit that does not indicate an exhausted quota
- **THEN** the Worker retries with backoff and records the rate-limit class

### Requirement: Fall back to a configured model connection

For eligible collection calls, the Worker SHALL use a fallback model connection only when the executing Agent version names one and the primary connection has exhausted its retries. It SHALL record the switch and attribute reported usage to the connection that produced it. It SHALL NOT switch for an authentication failure or a content rejection.

#### Scenario: The primary connection is exhausted

- **WHEN** an Agent version names a fallback connection and the primary connection fails every retry
- **THEN** the Worker continues the turn on the fallback connection, records the switch, and attributes the resulting usage to the fallback connection

#### Scenario: No fallback is configured

- **WHEN** the primary connection fails every retry and the Agent version names no fallback
- **THEN** the run ends with the classified reason and no second connection is used

### Requirement: Compact the conversation history

The Worker SHALL bound the message history replayed to the model. When the history exceeds its budget the Worker SHALL replace older turns with a compact summary that retains recorded findings, evidence references, delivered coverage, outstanding gaps and unresolved questions. Compaction SHALL preserve valid tool-call and tool-result pairing and SHALL NOT remove a receipt from the store.

#### Scenario: A long run is compacted without losing coverage

- **WHEN** a run's history exceeds its budget after many evidence turns
- **THEN** the outgoing request carries a summary that still identifies the delivered coverage, the outstanding gaps and the recorded findings, and the next turn can continue from it

#### Scenario: Compaction keeps tool-call pairing valid

- **WHEN** compaction removes turns that contain tool calls
- **THEN** the outgoing request contains no orphaned tool call or orphaned tool result

#### Scenario: Receipts remain retrievable after compaction

- **WHEN** a compacted turn's evidence is needed again
- **THEN** the model can retrieve the original receipt and its saved handle in full

### Requirement: Compact the oldest history and keep recent turns intact

The Worker SHALL express the history budget as a fraction of the effective model context window. Compaction SHALL replace the oldest tool-call records first and SHALL keep the most recent turns in their complete form, so the model can see where it stopped. The summary SHALL carry a retrievable reference to the compacted transcript.

#### Scenario: The oldest half is compacted

- **WHEN** the history exceeds its budget
- **THEN** the oldest tool-call records are replaced by the summary and the most recent turns remain complete

#### Scenario: The summary points back to the transcript

- **WHEN** a detail from a compacted turn is needed again
- **THEN** the summary identifies where the original turns can be retrieved, and the receipt store still holds them

#### Scenario: Deep multi-batch runs stay within budget without extra model calls

- **WHEN** a run accumulates dozens of parallel tool turns so first-tier summaries alone still exceed the history budget
- **THEN** the Worker further condenses the oldest tool turns into compact receipt pointers that preserve tool-call pairing, assistant-authored findings, unverified/error metadata and `/run_history/` retrieval while keeping recent turns readable, keeps the history budget fraction consistent during final synthesis to preserve KV-cache prefix reuse (injecting `/working_notes.md` when present), and overrides any framework-injected LLM summarization middleware so the deterministic projection adds zero extra model requests. Any separately authorized Worker semantic summary above its threshold is metered independently

### Requirement: Detect a non-productive loop

The Worker SHALL treat repeated call signatures as a loop signal. Reuse requires an authorized immutable snapshot covering the requested window. A fresh read of a mutable or unknown source SHALL remain possible. A finite run-level model-turn ceiling SHALL bound collection even when all results are inline or token usage is absent.

#### Scenario: Reread an immutable window

- **WHEN** the Agent repeats a read of a known immutable saved window and the current authorization still permits access
- **THEN** the Worker can supply the earlier evidence and record a reread with zero new lines and no remote dispatch

#### Scenario: Poll a live source with identical arguments

- **WHEN** the same status query returns running twice and the source subsequently changes to done
- **THEN** the next authorized poll within budget can reach the source and deliver the new state; identical arguments alone cannot substitute a stale receipt

#### Scenario: A run reaches its turn ceiling

- **WHEN** a run reaches its configured turn ceiling
- **THEN** the Worker ends evidence collection, records the ceiling, and issues at most one tool-free summary

#### Scenario: In-process task subagents are bounded by the evidence harness

- **WHEN** a model invokes the framework `task` subagent and the subagent stalls on repeated reads, hits its per-subagent turn cap, or reaches a run-wide input/turn/time limit
- **THEN** the subagent enforces the same coverage, repetition, dispatch and budget guards and concludes with one tool-free summary back to the parent without consuming the parent's `review_synthesis` reservation
- **AND** if the subagent's own synthesis times out or fails, the Worker records `review_summary_failed` and returns a recoverable partial/failure message to the parent instead of aborting the parent run

#### Scenario: Nested and late-budget subagent spawns are blocked

- **WHEN** an in-process `task` subagent attempts to invoke `task` recursively, or a parent proposes `task` after spending at least 80% of the run's input-token, model-turn, or collection-time budget
- **THEN** the Worker rejects the `task` call without launching a subagent, records `subagent_blocked` in the execution log, and instructs the model to complete or synthesize directly from gathered evidence

### Requirement: Count a repeated call signature once per turn

The Worker SHALL compare a proposed call with earlier calls by tool identity and normalized arguments, so that argument key order cannot hide a repeat. A repeat SHALL count only when the model has already seen the earlier result, and identical calls within one model turn SHALL count once. A repeat SHALL require an identical result as well as identical arguments.

#### Scenario: Five identical calls in one turn

- **WHEN** one model turn proposes the same call five times
- **THEN** the Worker counts one repetition for that turn rather than five

#### Scenario: Reordered arguments do not hide a repeat

- **WHEN** a model proposes the same call with its argument keys in a different order
- **THEN** the Worker recognizes the same signature

#### Scenario: A retry that returns a different result

- **WHEN** a call with identical arguments returns a different result from the earlier attempt
- **THEN** the Worker does not count it as a repetition and the call executes

### Requirement: Escalate a repeated call signature

The Worker SHALL escalate a repeated signature through an observe tier at two consecutive repetitions, a block tier at three and a stop tier at six. At the block tier the Worker SHALL NOT dispatch the call and SHALL return a tool result stating that repetition will not change the outcome. At the stop tier the Worker SHALL end evidence collection and allow at most one tool-free summary. Escalation SHALL NOT block a mutable source, a live status operation or an operation of unknown freshness.

#### Scenario: The block tier returns an explanatory result

- **WHEN** a signature reaches its third consecutive repetition on an immutable source
- **THEN** the Worker dispatches nothing, returns a tool result stating that repeating the call will not change the outcome, and the run continues

#### Scenario: The stop tier ends collection

- **WHEN** a signature reaches its sixth consecutive repetition
- **THEN** the Worker ends evidence collection, records the reason, and issues at most one tool-free summary

#### Scenario: Escalation never blocks a live source

- **WHEN** a signature repeats against a mutable source, a live status operation or an operation of unknown freshness
- **THEN** the call executes at every tier, because a fresh response can change the outcome

### Requirement: Detect a repeating tool pattern

The Worker SHALL detect an ordered sequence of tool names that repeats across consecutive model turns while delivered coverage does not grow and the ordered response digests repeat. A sequence SHALL count as a cycle when the same ordered sequence appears in at least two consecutive repetitions. The Worker SHALL record the cycle and SHALL end evidence collection, allowing at most one tool-free summary.

#### Scenario: A read-edit-execute cycle repeats

- **WHEN** the same ordered sequence of tool names appears in three consecutive model turns and both delivered coverage and ordered results are unchanged across them
- **THEN** the Worker records the cycle, ends evidence collection and issues at most one tool-free summary

#### Scenario: A productive pattern is not a cycle

- **WHEN** the same ordered sequence of tool names repeats while delivered coverage keeps growing or the tools supply different inline pages
- **THEN** the Worker records no cycle and the run continues

### Requirement: Bound a run by wall clock and tool dispatches

The Worker SHALL enforce a collection deadline and a per-tool dispatch limit. A run-wide limit ends collection and shares a single finalization reservation. A per-tool ceiling disables further dispatches to that tool only. The Worker SHALL report model input once at run level and actual dispatches per tool.

#### Scenario: A run reaches its wall-clock deadline

- **WHEN** a run reaches its collection deadline while still proposing tools
- **THEN** the Worker suppresses those calls, records the deadline, and attempts one summary using available evidence within the remaining finalization interval

#### Scenario: One tool reaches its call ceiling

- **WHEN** one enabled tool reaches its maximum number of calls for the run
- **THEN** further calls to that tool are refused with a recorded reason, other tools remain callable, and the report identifies the limit

#### Scenario: Local evidence readers remain available across large batches

- **WHEN** a run executes more than the default per-tool ceiling of local saved-evidence or child-evidence reads (`read_file`, `grep`, `ls`, `glob`, `read_child_evidence`) without an explicit per-tool override, or closes with dozens of unread saved handles
- **THEN** local evidence and transcript reads remain available under the run-level turn, input, time and repetition guards while external tool dispatches remain bounded by the per-tool ceiling, and unread handle disclosures are bounded rather than dumping unbounded handle lists into prompts or thread messages

#### Scenario: The reached limit is disclosed

- **WHEN** any run budget ends collection
- **THEN** the execution log and the final report identify the limit that was reached and the scope that remains unassessed

### Requirement: Warn before a run limit ends collection

Before a run-wide limit ends evidence collection, the Worker SHALL attach a compact warning to the next ordinary model request that identifies the remaining budget, so the Agent can conclude on its own. The warning SHALL NOT add a model request of its own and SHALL share the single finalization reservation.

#### Scenario: The Agent is warned before the limit

- **WHEN** a run approaches its input, time or turn limit
- **THEN** the next ordinary model request identifies the remaining budget, and an Agent that concludes at that point needs no forced summary

#### Scenario: The warning adds no request

- **WHEN** the Worker attaches a budget warning
- **THEN** the number of model requests is unchanged and the execution log records the warning

### Requirement: Keep tool output separate from instructions

The Worker SHALL present every tool result to the model as data obtained from an external source and SHALL identify its originating tool. Text inside a tool result SHALL NOT change the system prompt, the tool list, the approval scope, a run budget or any Worker decision.

#### Scenario: A fetched source contains instructions

- **WHEN** a tool result contains text that instructs the Agent to change its tools, its approval scope or its budget
- **THEN** the Worker sends the result as data, changes nothing, and the run's configuration is identical to the one before the call

#### Scenario: The boundary is visible in the model request

- **WHEN** a model request carries tool results
- **THEN** each result is delimited as external data and identifies the tool that produced it

### Requirement: Record the provenance of a proposed call

The Worker SHALL record a trust label with every tool receipt. The execution log SHALL retain the chain from the user request through the retrieved content, the tool result, its trust label, the model version, the proposed call and the policy decision.

#### Scenario: The audit chain is retained

- **WHEN** a tool result influences a proposed call
- **THEN** the execution log links the user request, the retrieved content, the tool result, its trust label, the model version, the proposed call and the policy decision

#### Scenario: A receipt carries its trust label

- **WHEN** a tool receipt is stored
- **THEN** the receipt records that its content came from an external source, and the label survives a Worker replacement

### Requirement: Make a state-changing tool call idempotent

The Worker SHALL assign an idempotency key to each call of a tool that can change external state and SHALL reconcile an unknown outcome before repeating a submission. A repeat submission with the same key SHALL NOT create a second external effect. A read-only tool SHALL NOT require a key.

#### Scenario: A write loses its response

- **WHEN** a state-changing call is submitted and its response is lost
- **THEN** the Worker reconciles the outcome before any repeat submission and exposes an unresolved status when the outcome cannot be established

#### Scenario: A retried write does not duplicate

- **WHEN** the Worker submits a state-changing call again with the same idempotency key
- **THEN** the external system records one effect and the receipt identifies the key

### Requirement: Generate the idempotency key in the Worker

The Worker SHALL derive the idempotency key from the run, the step and the tool identity that the Worker itself controls. The model SHALL NOT supply or override the key. The key SHALL remain the same across every retry of the same step, including across a Worker replacement.

#### Scenario: The key survives a retry and a replacement Worker

- **WHEN** a state-changing step is retried after a lost response and again after a Worker replacement
- **THEN** every submission carries the same key and the external system records one effect

#### Scenario: The model cannot choose the key

- **WHEN** a model proposes a state-changing call whose arguments carry a key
- **THEN** the Worker ignores the proposed value and uses its own key

#### Scenario: In-process subagent calls receive distinct step keys

- **WHEN** a model invokes multiple calls in the same batch (including inside the framework `task` subagent) or runs against an MCP server whose catalog predates stored read-only annotations
- **THEN** the Worker preserves and backfills the server's declared `readOnlyHint` annotations so read-only tools bypass write fencing and run concurrently, and assigns each independent non-read-only call its own deterministic step key that is reused only when retrying that exact step

### Requirement: Isolate a wide search in a child context

The Worker SHALL allow a run to delegate a bounded sub-task to a child context that returns only its conclusion and its evidence references. The child's intermediate messages SHALL NOT be replayed into the parent. The child's model calls, reported usage and tool receipts SHALL remain attributable and retrievable, and a failed child SHALL NOT end the parent run.

#### Scenario: A wide search runs in a child context

- **WHEN** a run delegates a wide search to a child context
- **THEN** the parent receives the conclusion and its evidence references, and the parent's history does not contain the child's intermediate messages

#### Scenario: The child's receipts stay attributable

- **WHEN** a child context makes model calls and tool calls
- **THEN** each is attributed to the child, counted once in the workspace total, and retrievable from the thread

#### Scenario: A failed child does not end the parent

- **WHEN** a child context fails
- **THEN** the parent continues with the evidence it has, reports the unavailable part with a safe reason, and does not end the run

#### Scenario: Declined child-context delegation falls back to the parent

- **WHEN** an Agent without configured workspace specialists proposes `delegate_contexts` referencing a parent-local `/large_tool_results/` file
- **THEN** the Worker declines the delegation, hides `delegate_contexts` for subsequent direct work in that dispatch run, and lets the parent continue directly rather than failing the run

### Requirement: Bound and resume child contexts

The Worker SHALL bound the number of child contexts running concurrently for one run. Each child context SHALL carry a resumable session identity, so a parent can retrieve the child's detail later without replaying its intermediate messages into the parent's own history.

#### Scenario: Concurrent children are bounded

- **WHEN** a new isolated-context batch has no Agent-specific ceiling
- **THEN** at most four of its children run concurrently, even if more Workers are available
- **WHEN** a run proposes more child contexts than the configured ceiling
- **THEN** the additional children wait, the parent is told which are pending, and no context is silently dropped

#### Scenario: A child's detail stays retrievable

- **WHEN** a parent needs a detail the child's summary omitted
- **THEN** the parent resumes the child's session and reads that detail without replaying the child's messages into the parent's history

### Requirement: Preserve capability-owned guidance

The Worker SHALL preserve the selected tools' schemas, descriptions and server-scoped discovery guidance. The shared platform SHALL avoid adding provider-specific review instructions or parameters.

#### Scenario: A provider publishes professional guidance

- **WHEN** a selected server describes its own review tool and a second, unselected server also publishes guidance
- **THEN** the model receives the selected tool's declaration and scoped guidance, while the platform prompt stays provider-neutral and the unselected guidance stays absent

### Requirement: Contain ambiguous external writes

The Worker SHALL distinguish a failure before dispatch from a lost response after dispatch. An MCP operation that may write SHALL retain a durable pending identity before submission. In the same task an equivalent unresolved operation SHALL be reconciled through its adapter or reported as unknown before another submission. Only explicitly read-only operations may use ordinary read recovery after an ambiguous transport failure.

#### Scenario: A non-GitHub action loses its acknowledgement

- **WHEN** a ticket tool records a new ticket and its connection closes before returning a result
- **THEN** the run records an unknown outcome and the same task cannot create a duplicate, including after Worker replacement or argument key reordering
- **AND** a confirmed denial retains its authorization result and an unavailable read can still be tried again

#### Scenario: Reconciliation cannot advance

- **WHEN** a comment lookup returns the same full page twice or reaches its finite page limit without confirming the marker
- **THEN** the adapter stops, reports publication unconfirmed and retains the original pending write
- **AND** a marker found within the limit confirms the original submission without another post

#### Scenario: A rejected publication releases its reservation while gateway timeouts stay fenced

- **WHEN** a GitHub comment MCP tool returns an application error (`isError`) for a non-permission reason
- **THEN** the Worker releases the unconfirmed publication reservation so a corrected retry is not permanently blocked by an unresolved marker
- **AND** when a state-changing plugin call receives an ambiguous gateway status (HTTP 408, 502, 503 or 504), the Worker retains the pending write fence and reports `tool_outcome_unknown` rather than releasing the reservation

### Requirement: Finish in the user's requested form

The shared parent and forced-finish instructions SHALL use the original task, available results, sources and unfinished work. Task-specific formats and procedures belong to the configured capabilities. The final deliverable SHALL retain the requested format while the thread records operational limitations.

#### Scenario: Output length limits leave an incomplete answer

- **WHEN** a completion ends with the provider length limit
- **THEN** the Worker does not publish it as a completed answer or execute incomplete actions
- **AND** a returned text fragment and reported usage remain attributable to the failed run with a truncation reason

#### Scenario: Ordinary delegated work has evidence

- **WHEN** a parent combines inventory and shipping results for a requested sentence
- **THEN** it receives the child results and sources and can deliver the sentence without a README quotation protocol

#### Scenario: A bounded translation finishes in its requested format

- **WHEN** the run limit is reached during a translation requesting JSON
- **THEN** one tool-free response receives an explicit closing user turn stating that tool execution is closed and returns the available translation in the requested format, while the thread separately exposes the stop reason and counts only real source lines (excluding trailing newlines) when reporting unread positions
- **AND** the platform does not prescribe a review report

### Requirement: Preserve task quality while reducing replay

The harness SHALL be evaluated against a pinned baseline with the same task, source revision, model settings, permissions and Skill selection. Evaluation SHALL record model turns, repeated reads, reported input and correctly supported findings against a predeclared answer key.

#### Scenario: Measure coverage alongside token savings

- **WHEN** baseline and candidate run a matched no-Skill document task and a matched PR task with seeded findings across the input
- **THEN** the evaluation records both sides' findings, citations, false positives, gaps and resource metrics; a missed baseline finding or unsupported claim cannot be counted as an efficiency win

## MODIFIED Requirements

### Requirement: Resume incomplete file reviews

The Worker SHALL preserve delivered evidence, outstanding gaps and the reviewed revision when an individual call fails, and SHALL continue the run from the available evidence.

#### Scenario: An independent file read fails

- **WHEN** one source cannot be read and the other requested sources are reviewable
- **THEN** the assistant returns supported findings for the available sources, identifies the unavailable source and the reason for the gap, and a continuation on the same revision retries it using the saved results already delivered

#### Scenario: The revision or authorization changes

- **WHEN** a partial review resumes after the reviewed revision changes or a credential expires
- **THEN** the Worker rechecks the revision before reusing findings and pauses operations requiring the credential until the authorized member reconnects

#### Scenario: A write has an unknown outcome

- **WHEN** an external publication loses its response after submission
- **THEN** the Worker reconciles the publication outcome before any repeat submission and exposes unresolved status if the outcome cannot be established

## REMOVED Requirements

### Requirement: Directory-scoped PR evidence

**Reason** The implementation injects a provider-specific parameter into a third-party tool schema and rewrites that provider's results, which binds a general-purpose Agent to one MCP server.

**Migration** Scope a review through Agent instructions, the tool's own description or a selected Skill. The Worker no longer filters a provider's file list.

### Requirement: Pageable PR patches and bounded review context

**Reason** The requirement bounds evidence replay for one provider's patch format and selects its eviction threshold by tool name.

**Migration** "Bound evidence replay and expose saved results" applies the same bound, preview and thresholds to every saved result.
