# Tasks

Use the [manual casebook](testcases.md) for acceptance. The 2026-12-10 revision renumbered this list, reopened the tasks whose delivered behavior is provider-bound, and added the seven harness controls in [design.md](design.md) under `## Priorities`.

Each task carries a priority tag. Tasks without a tag belong to the change's original evidence scope and are listed first because the tagged tasks depend on them.

- **P0** — stop a run that cannot finish. Implement and measure before anything tagged lower.
- **P1** — stop the cost from compounding.
- **P2** — make the boundaries auditable and bounded.

## 1. Track evidence

- [x] 1.1 Write failing overlap, alias and search regressions. Implement interval accounting for actual results and expose compact coverage to the model. Exercise HAR-01 and HAR-02.
- [x] 1.2 Restore coverage and streaks on Worker replacement. Test revision and authorization isolation with HAR-03.
- [x] 1.3 **P0** Separate call signatures from immutable snapshot identity and source coordinates. Keep opaque receipts and authorization scopes isolated. Delete the pull request URL binding, the provider head lookup and the provider tool-name checks. Exercise HAR-11.

## 2. Finish stalled evidence collection

- [x] 2.1 Add a scripted model and MCP fixture for deterministic evidence batches. Reproduce a stalled loop, enforce the three-turn transition and exercise natural and forced completion in HAR-02 and HAR-04.
- [x] 2.2 Record the trigger, receipt counts and outcome in the localized execution log. Exercise partial findings and a provider 429 during synthesis in HAR-02 and HAR-04.
- [x] 2.3 **P0** Define an evidence turn by saved evidence instead of tool identity, so a turn that neither returns nor reads back saved evidence records no progress decision. Exercise HAR-12.
- [x] 2.4 **P0** Return an ordinary tool failure to the model as that call's result and continue the run. Keep authentication, authorization, approval and lease supersession terminal. Exercise HAR-13.
- [x] 2.5 **P0** At the second stale evidence turn include duplicate references and known gaps in the next ordinary request. Verify both recovery and one forced summary on the third stale turn. Exercise HAR-02.

## 3. Reduce evidence turns and bound replay

- [x] 3.1 Deliver a bounded initial window and outstanding positions for batched reads. Exercise HAR-07.
- [x] 3.2 **P0** Enforce the cumulative per-run input limit before tool dispatch, share one durable synthesis reservation, disclose gaps and record the actual failure. Exercise HAR-08 and HAR-09, including a final answer exactly at the limit, missing usage and Worker recovery.
- [x] 3.3 **P1** Separate the eviction threshold from the read-back window, evict by result size and state each saved result's length and outstanding positions in its preview. Remove the per-tool eviction threshold. Exercise HAR-14.

## 4. Remove the provider-specific review path

- [x] 4.1 Delete the scoped changed-file page, the injected `review_directories` parameter, platform-injected provider guidance in the tool catalog and the provider-owned gap labels. Exercise HAR-06 and HAR-15.
- [x] 4.2 Delete the evidence-reader selection by provider and the review progress module. Confirm the platform prompt stays neutral and model-facing definitions preserve the selected provider's own schema and instructions. Exercise HAR-09 and HAR-15.
- [x] 4.3 Confirm an Agent completes a review with no Skill selected, with a non-GitHub MCP server and with no MCP server. Exercise HAR-10 and HAR-16.

## 5. Execute tool batches concurrently

- [x] 5.1 Execute one turn's tool calls concurrently, commit receipts in model-declared order and record one coverage decision per turn. Exercise HAR-17.

## 6. Survive model call failures

- [x] 6.1 **P0** Classify a model call failure as a timeout, a rate limit, an authentication failure, a content rejection or a transport error, and record the class and attempt count. Exercise HAR-18.
- [x] 6.2 **P0** For eligible collection turns retry a timeout that produced no output, a rate limit and a transport error with exponential backoff. Separate the per-call timeout from the run deadline and count reported usage once per completed call. Exercise HAR-18.
- [x] 6.3 **P0** Add random jitter to every retry wait, honor a provider's `Retry-After` indication, bound the attempt count and the total elapsed retry time, and do not layer Worker retries on a client library that already retries. Exercise HAR-33.
- [x] 6.4 **P0** Separate a rate limit that clears with time from one that reports an exhausted credit balance, a spend limit or a usage limit. Do not retry the exhausted case and end the run with a reason that names the quota. Exercise HAR-34.
- [x] 6.5 **P0** Use a fallback model connection only when the Agent version names one and the primary connection has exhausted its retries, and record the switch. Exclude reserved summaries from retry and fallback. Exercise HAR-04 and HAR-19.

## 7. Bound what the model replays

- [x] 7.1 **P1** Compact the conversation history when it exceeds its budget, retaining findings, evidence references, delivered coverage, outstanding gaps and unresolved questions. Keep tool-call pairing valid and leave every receipt retrievable. Exercise HAR-20.
- [x] 7.2 **P1** Express the history budget as a fraction of the effective model context window, compress the oldest tool-call records first, keep the most recent turns complete and carry a retrievable reference to the compacted transcript. Exercise HAR-27.
- [x] 7.3 **P0** Exercise live polling, immutable rereads, permission changes and the default finite turn ceiling with missing usage. Exercise HAR-09, HAR-11 and HAR-21.
- [x] 7.4 **P0** Count a repeated call signature once per completed model turn, only after the model has seen the earlier result, and only when the normalized arguments and the result both match. Escalate through observe at two repetitions, block at three and stop at six. At the block tier return a tool result stating that repetition will not change the outcome, and never block a mutable source, a live status operation or an operation of unknown freshness. Exercise HAR-28.
- [x] 7.5 **P0** Detect an ordered sequence of tool names that repeats across consecutive turns while delivered coverage does not grow, record the cycle and end collection with at most one tool-free summary. Leave a pattern that repeats while coverage grows alone. Exercise HAR-29.
- [x] 7.6 **P2** Apply run-wide time and input limits plus per-tool dispatch counts. Verify one summary across simultaneous run limits, independent tools after a tool ceiling and no double charging of a batched request. Exercise HAR-22.
- [x] 7.7 **P2** Before a run-wide limit ends collection, attach a compact warning naming the remaining budget to the next ordinary model request, without adding a model request of its own. Exercise HAR-30.

## 8. Keep external content and side effects safe

- [x] 8.1 **P2** Present every tool result as delimited external data that identifies its originating tool, and prevent its text from changing the system prompt, the tool list, the approval scope, a run budget or a Worker decision. Exercise HAR-23.
- [x] 8.2 **P1** Give every state-changing tool call an idempotency key and reconcile an unknown outcome before repeating a submission. Generalize the existing publication reconciliation instead of adding a second path. Exercise HAR-24.
- [x] 8.3 **P1** Derive the idempotency key from the run, the step and the tool identity that the Worker controls, reject a key proposed by the model, and keep the key stable across retries and Worker replacement. Exercise HAR-31.
- [x] 8.4 **P2** Record a trust label with every tool receipt and retain the chain from the user request through the retrieved content, the tool result, its trust label, the model version, the proposed call and the policy decision. Exercise HAR-32.

## 9. Isolate wide work in a child context

- [x] 9.1 **P2** Delegate a bounded sub-task to a child context that returns only its conclusion and evidence references, without replaying its intermediate messages into the parent. Keep its usage and receipts attributable and let the parent continue when the child fails. Exercise HAR-25.
- [x] 9.2 **P2** Bound concurrent child contexts to four by default or the Agent's explicit ceiling, report pending children, and give each child a resumable session identity so the parent can read its detail later. Exercise HAR-35.

## Review follow-up

- [x] R1 **P1** Fence ambiguous MCP writes across attempts and Worker replacement. Preserve explicit read and authorization behavior (HAR-36).
- [x] R2 **P1** Detect repeated reconciliation pages and enforce a fixed lookup bound. Retain pending state on exhaustion (HAR-37).
- [x] R3 **P2** Remove document-specific instructions from shared parent synthesis and preserve ordinary deliverable formats (HAR-38).
- [x] R4 **P2** Close a bounded task in its requested format and report the operational stop separately (HAR-39).
- [x] R5 **P0** Keep `RETRY_SECONDS` scoped to retry wait/initiation so retried and non-streaming compatibility responses keep their full per-call generation timeout; flush trailing SSE events at EOF and tolerate omitted tool-call delta `index` (HAR-40).
- [x] R6 **P0** Make `RunSessions` concurrency-safe (defer closing retired sessions until in-flight sibling reads finish, protect `close_server` with the pool lock, and isolate teardown errors) and make `ToolBatch.slot` release later slots even on cancellation (HAR-41).
- [x] R7 **P0** Release `pr_publication_attempts` reservations on any MCP `reply.isError` response, and retain `pending_tool_writes` fences as `tool_outcome_unknown` on ambiguous plugin HTTP statuses (`408`/`502`/`503`/`504`) (HAR-42).
- [x] R8 **P1** Guide saved-evidence previews toward large-window or batched reads with secondary raw-JSON references, include built-in read-only tools in the harness read-only set, and ignore `code-success-flag/` in `.gitignore` (HAR-43).
- [x] R9 **P0** Remove vendor tool-name literals from `evidence_harness.py` and replace `deepagents`' built-in LLM `SummarizationMiddleware` slot with deterministic `model_history` compaction so large runs never trigger extra uncompacted `tools=[]` summarization requests (HAR-44).
- [x] R10 **P0** Unpack multi-line string fields in large structured JSON objects/collections onto physical lines and generate a provider-neutral `/large_tool_results/index/<id>` line-offset directory for collections of 8+ records while preserving `/large_tool_results/raw/<id>` (HAR-45).
- [x] R11 **P1** Exempt local in-memory evidence/transcript readers (`read_file`, `grep`, `ls`, `glob`, `read_child_evidence`) from the default external `TOOL_LIMIT` (unless explicitly configured in `tool_call_limits`), enable concurrent `read_child_evidence` / `read_skill` batches, add second-tier compaction for high-turn parallel histories, and bound unread-gap disclosures (HAR-46).
- [x] R12 **P1** Recover cleanly in the parent when `delegate_contexts` raises `AssignmentUnavailable` on an Agent without workspace specialist candidates, and guide `delegate_contexts` toward self-contained partitions without parent `/large_tool_results/` paths (HAR-47).
- [x] R13 **P0** Preserve MCP `readOnlyHint` annotations (including automatic one-time backfill for pre-existing server catalogs on first run session) and assign distinct deterministic step keys to every independent call in a batch (main graph and `task` subagent), reusing a key only when retrying that same call (HAR-48).
- [x] R14 **P0** Append an explicit closing `HumanMessage` to the tool-free forced synthesis request so reasoning models deliver a complete final conclusion instead of a mid-investigation note, and use `len(content.splitlines())` so trailing newlines do not create phantom unread offsets (HAR-49).
- [x] R15 **P1** Preserve unverified/error metadata and assistant-authored findings through second-tier compaction, retain the configured history budget fraction during the tool-free reserved synthesis turn, and treat valid `/run_history/` transcript recovery as productive rather than stale (HAR-50).
- [x] R16 **P0** Attach a subagent-scoped `EvidenceHarness` (`for_subagent()`) to the framework `task` (`general-purpose`) subagent so in-process subagents enforce coverage, no-progress, repetition, per-subagent turn ceiling, and run-wide budget guards without consuming the parent's `review_synthesis` reservation (HAR-51).
- [x] R17 **P0** Tighten default run budgets (`INPUT_LIMIT=1,500,000`, `TURN_LIMIT=36`, `sub_turn_limit<=12`), extend `FINALIZATION_SECONDS` to `600.0` for slow-reasoning synthesis, block nested `task` calls inside subagents, and block late parent `task` spawns once 80% of the run's input/turn/time budget is spent with soft wrap-up guidance (HAR-52).
- [x] R18 **P0** Stabilize max-reasoning synthesis and subagent isolation: keep history budget fraction consistent on reserved synthesis (preserving KV-cache prefix reuse instead of expanding to `0.8`), raise `FINALIZATION_SECONDS` to `600.0` (with 150s stream idle timeout still catching stalls), isolate subagent synthesis timeouts/failures as recoverable messages back to the parent, align late-budget `task` blocking with the 80% warning threshold, add optional `/working_notes.md` incremental note-taking guidance + direct injection on synthesis/subagent start, and add concise delegation/synthesis instructions (HAR-53).

## 10. Verify

- [x] 10.1 Compare the pinned baseline and candidate on the same seeded PR and a no-Skill document. Score evidence-backed findings, false positives and omissions alongside turns, repeated reads and reported input. Exercise HAR-05, HAR-07, HAR-20 and HAR-26.
- [x] 10.2 Run the project checks, replay HAR-01 through HAR-39 and record the observed results and any external blockers before publishing the casebook.

Acceptance observations are in the [Apply evidence](apply-evidence.md) and the [matched benchmark](evidence/HAR-26.md). The controlled checks passed; the matched sample used more input and included a redundant inspection.

## 11. Integrated collection and completion

- [x] 11.1 Distinguish changing inline pages from identical cycles. Map item coordinates and count query misses correctly (HAR-54, HAR-55).
- [x] 11.2 Preserve incomplete model output and usage on a length stop. Verify the four-child default and explicit smaller ceilings (HAR-56, HAR-35).
