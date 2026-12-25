# Proposal

## Why

A line-by-line post-deployment audit of `44d36d7..cd6955d` surfaced eleven concrete runtime, state-machine, redaction, and UI bugs across tool approval pauses, read-only Plan mode continuations, two-stage context compaction, Turn-0 `DM-8` bound skill hints, live trace authorization caching, and trace diagnostic scrubbing/rendering. Closing these defects now prevents corrupted checkpoint resumptions, unintended Plan-to-Act escalations, dropped post-compaction messages, dead Turn-0 skill hints, and edge-case query/prompt leaks in trace payloads.

## What Changes

- Reject plain `POST /api/threads/{thread}/messages` answers targeting `kind="tool_approval"` questions with HTTP 409 (`tool_approval_required`) so plain text cannot resume `HumanInTheLoopMiddleware` with a non-decision string and permanently strand the checkpoint.
- Preserve `execution_mode` (`plan` vs `act`) across `ask_user`, Watchdog, MCP, `confirm_rename_thread`, `peer_waits`, and waited-batch `rerun` continuations when not explicitly overridden; filter mutating deferred MCP tools out of `OperationDiscovery` and `/mcp-tools/` during `execution_mode="plan"`; suppress `delegated_to_lead` peer cancellation in `stage_plan` when `execution_mode="plan"` disables `mention_agent`; and clear transient `#router` / `#agents/<id>` composer `executionModes` entries after task creation.
- Fix `_AgentOSSummarizationMiddleware` so aged large `ToolMessage` offloading skips turns where `cutoff >= len(messages)` (preserving current-turn tool outputs), applies offloaded message replacements by ID onto raw `request.messages` so `_summarization_event` is never applied twice, and restricts `[Preserved Working State]` `"Completed mutating operations"` strictly to mutating business receipts from the active Run lineage.
- Insert `MediaHydrationMiddleware` `extra_user_blocks` ahead of trailing `SystemMessage`s on Anthropic so inline `tool_addition` disclosures and `inline-tools-2026-09-15` headers are never hoisted and dropped, and apply `DM-8` `pre_selected_skills` tail hints on initial Turn-0 invocations (`checkpoint_ref is None`) as well as checkpoint continuations.
- Harden `WorkspaceEvents` live-frame authorization caching by tracking the default `channel-map.yaml` path when `AGENTOS_CHANNEL_MAP` is unset, fencing `run_end` and `attempt_reset` against stale attempt numbers, and capping cached authorization TTL by remaining `session.expires` and `run.lease_until`.
- Scrub URL query strings after scheme-less `[endpoint]` replacements (`(?<!\w)\[endpoint\]`) and string-valued echoed request payload fields in `trace_payloads.error_detail`, avoid duplicate `HTTP <code>` prefixes in `observability.js` error badges, and prioritize non-`invoke_agent` diagnostic spans in `[data-open-failed-trace]`.

## Capabilities

### New Capabilities
<!-- None -->

### Modified Capabilities
- `task-conversations`: Enforce `tool_approval_required` on plain message replies, preserve `execution_mode="plan"` across checkpoint pauses, `stage_plan`, and continuations, and deliver `DM-8` Turn-0 bound skill tail hints on brand-new threads.
- `agent-context`: Preserve Anthropic inline `tool_addition` disclosures alongside hydrated media blocks, exclude mutating deferred MCP tools from Plan-mode discovery, guard Stage-1 tool offloading and post-compaction coordinate spaces, and scope `[Preserved Working State]` mutating receipts to mutating lineage calls.
- `observability`: Fence live-frame attempt state and cache TTL/channel-map invalidation, scrub scheme-less `[endpoint]?query` strings and string-valued echoed request fields in trace error details, and clean up duplicate HTTP badges and failed-span jump targeting.

## Impact

- Backend runtime & persistence: `src/agentos/api.py`, `src/agentos/store_submission.py`, `src/agentos/store_threads.py`, `src/agentos/store_execution.py`, `src/agentos/peer_waits.py`, `src/agentos/deep_execution.py`, `src/agentos/deep_graph.py`, `src/agentos/deep_model.py`, `src/agentos/workspace_events.py`, `src/agentos/redaction.py`.
- Frontend SPA: `src/agentos/static/workspace.js`, `src/agentos/static/observability.js`, `src/agentos/static/strings.js`, `src/agentos/static/index.html` (asset cache-busting hashes).
- Tests & casebooks: `tests/test_post_rev21_bugfixes.py`, `tests/qa_catalog.py`, `testcases/fix-post-rev21-runtime-and-trace-bugs.md`, `testcases/README.md`.
