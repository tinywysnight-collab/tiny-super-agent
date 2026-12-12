# Design: Upgrade Agent Harness v2

## 1. Virtual Evidence Files, Manifest, and `query_saved_result`

1. In `src/agentos/deep_graph.py`, extend `evidence_files(path, content)` so that when `content` parses as a JSON list of 2+ structured dicts (or a dict with 2+ keys):
   - Keep existing `<path>`, `<dir>/raw/<name>`, and `<dir>/index/<name>` files intact for full backwards compatibility.
   - Additionally write `<dir>/manifest/<name>.json` (listing item count, per-item key, virtual path, char/line size, and short scalar summary attributes) and per-item files `<dir>/items/<name>/<safe_key>.txt` (capped at 200 items to bound memory).
   - Keep `evidence_preview` concise: lead with the manifest summary (item count, first entries with sizes and virtual paths) and instruct the model to use `query_saved_result` or `read_file` on individual item paths instead of paging the monolithic file.
2. Add a built-in read-only framework tool `query_saved_result(path, key="", filter_expr="", limit=20)` in `deep_graph.py`:
   - Reads from the current run's virtual `StateBackend` `state["files"]` (preferring `<dir>/raw/<name>` when querying JSON on a saved handle).
   - Supports dot/index key traversal (`key="0.patch"` or `"meta.head.sha"`), simple collection filtering (`filter_expr="status=modified"` or `"filename~store.py"`), or manifest listing when both `key` and `filter_expr` are empty.
   - Registered in `_LOCAL_READERS` (`evidence_harness.py`) and `OrderedTools` parallel read set (`deep_graph.py`), and counted as productive evidence progress in `EvidenceHarness.batch()` when returning non-empty new query results.

## 2. Per-Turn Visible Budget, Gentle Wrap-up, and Explicit Unverified Clause

1. In `EvidenceHarness.awrap_model_call`:
   - Query `(used, turns)` once per collection turn and send a concise one-line status line in the trailing platform status message (see section 5): `[Budget: turn {turns}/{turn_limit} ({rem_turns} left) | input {used:,}/{input_limit:,} ({pct}%)]`.
   - When `streak == 2` or remaining turns/input are within 20%, include a gentle wrap-up nudge while tools remain enabled.
   - In forced synthesis (`closing` and `prompt`), explicitly forbid presenting unverified or inferred claims as confirmed facts and require an explicit "Unverified / Low Confidence" section for anything not directly verified.

## 3. Structured Working Notes and Early Two-Tier Compaction with Observable Degradation

1. In `src/agentos/model_history.py`:
   - Expose `clear_old_tool_outputs(messages, window, early_fraction=0.55)` (Tier 1): clears verbose payloads from the oldest `ToolMessage`s earlier (~55% of context window) while keeping recent turns, assistant findings, and `/working_notes.md` references intact.
   - Keep `compact_history` deterministic and fast, and add a helper `needs_semantic_compaction(messages, window, fraction)` returning `(needed, old_slice, recent_slice)` when Tier-1-cleared history still exceeds `min(fraction, 0.72)` of the context window.
2. In `src/agentos/deep_model.py`:
   - When `not reserved` and `needs_semantic_compaction(...)` triggers during collection, attempt a single bounded, tool-free semantic summary call (`max_tokens=1536`, short timeout) to condense evicted turns into `Checked / Confirmed Findings / Pending & Unverified` (passing any `/working_notes.md` pointer).
   - If the summary call fails for any reason, explicitly record `compaction_degraded` (`{"error": code, "evicted_turns": n, "fallback": "tier1_deterministic"}`) in `run_events` (localized in `strings.js`) and fall back to Tier 1 deterministic compaction without failing the run.

## 4. Subagent Structured Findings Isolation and Parallel `child_limit=4`

1. In `src/agentos/delegation.py`: raise default `child_limit` for isolated `delegate_contexts` batches to `4` (still overridable via `harness_limits.child_limit`).
2. In `src/agentos/delegation_graph.py`: guide `delegate_contexts` callers to partition from the manifest into non-overlapping slices and instruct child contexts to return concise structured findings (`Confirmed Findings`, `Verified Clean`, `Unverified / Gaps`) rather than raw tool dumps.

## 5. Prompt-Cache Stability and Single-Pass Delegated Synthesis

1. **Trailing platform status.** Providers reuse a cached prefix only up to the first changed token, so a changing line in the system prompt invalidates the whole history.
   - `EvidenceHarness.awrap_model_call` keeps the system prompt identical on every collection turn. The budget line, notes guidance, wrap-up nudge, budget warning and subagent handoff travel in one trailing message marked as platform status.
   - `MeteredChatModel` detaches that message before compaction and reattaches it last on the wire. It joins the final user message when one is last, and follows tool results as a separate message. It stays outside the `external_data` envelope that marks tool output as untrusted, and it is never checkpointed.
   - Code that looks up the member's latest message ignores platform status.
2. **Batched Tier 1 clearing.** Clearing starts above 55% of the window and continues down to 40%. The projection is recomputed from the full transcript on every request, so a lower target alone would still move the boundary each turn. `clear_old_tool_outputs` therefore replays the request boundaries in order and clears only where a past request crossed the trigger. The result depends only on the transcript and window, and survives a Worker restart. The two latest tool rounds at each boundary stay intact.
3. **Single-pass synthesis.** `IsolatedContexts` withholds `task` when delegated reports are present. The parent merges completed slices, checks the most consequential findings through `read_child_evidence`, and uses its other authorized tools only for a failed slice or a reported gap.

A shared budget across a delegated task tree and the Skill's split threshold remain outside this stage.

## Integrated compaction and storage

The manifest maps each item to its zero-based source offset. Above 200 entries use the root path and its offset directly. Coverage guidance travels with trailing platform status, never in a saved result. Summarize a contiguous group of complete older exchanges within the bounded sample. Retain the user request and at least two recent batches. Fingerprint the full selected exchanges and model revision for reuse. Meter a fresh summary independently of the next Agent request.

## Resuming the original delegation

A checkpoint and a model request have different needs. Keep the handler for the original delegation registered when building the resumed graph. Filter both delegation actions at model binding time. The returned tool result contains the accepted child answers and receipt references. For an oversized collection, direct the parent to read the indexed answers before resolving gaps. Assert receipt delivery independently of the final model text and the exposed tool list.
