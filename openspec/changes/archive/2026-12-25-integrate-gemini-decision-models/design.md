# Design

## Context

See [proposal.md](proposal.md) for motivation. Our locked `google-genai==3.8.0` dependency exposes `client.aio.decisions.create(model=..., input=..., questions=...)` (`POST /v1beta/decisions`) returning calibrated `ChoiceAnswer` (`choice`, `confidence`, `probabilities`), `NoulAnswer` (`noul`, `confidence`), and `ScoreAnswer` (`score`, `confidence`, `probabilities`) with `usage.total_input_tokens`, `usage.total_cached_tokens`, and zero output tokens.

## Goals / Non-Goals

**Goals:**
- Keep `kind="decision"` (`protocol="gemini"`, default model `gemini-decision-2`) strictly isolated from conversational `workspace_model_defaults` and Agent `chat`/`image` bindings via a dedicated `workspace_decision_defaults` table.
- Reuse our SSRF-pinned `wrap_model_transport`, `_ProtocolCompatTransport(protocol="gemini")`, `model_recovery` cooldowns, `model_calls` (`output=0`), and `trace_spans` (`stage="decision"`).
- Guarantee 100% zero-disruption fallback whenever a workspace has no configured `kind="decision"` default or when the decision endpoint errors, times out (`4.0 s`), or returns low confidence.
- Ensure `DM-1b` Turn-0 deferred MCP tool pre-promotion never mutates `tools[]` mid-run or across checkpoint resumptions, preserving Anthropic/OpenAI/Gemini prompt-cache prefixes.

**Non-Goals:**
- Replacing generative `RubricMiddleware` grading when a user attaches a custom natural-language task `rubric` (custom rubrics continue running `AgentOSRubricMiddleware`, while `DM-6` adds a fast pre-finish side-effect claim-vs-receipt guard even on ordinary runs without a custom rubric).
- Overriding hard Watchdog invariants (`repeat_error`, `pending_tool_writes`, lease loss, or `RunBudget` ceilings).

## Decisions

1. **Dedicated `workspace_decision_defaults` Table & Idempotent `kind` Check Constraint (`src/agentos/schema.sql`, `src/agentos/model_connections.py`)**:
   - *Decision*: Expand `model_connection_revisions_kind_check` to `CHECK (kind IN ('chat', 'image', 'decision'))` (with an idempotent `DO $$ ... $$` upgrade block for existing `generation = 2` schemas like `agentos_dev`) and store each workspace's default decision connection in `workspace_decision_defaults (ws PRIMARY KEY, connection REFERENCES model_connections(id))`. `catalog()` exposes `is_decision_default: bool`, while `save()` routes `body.default` to `workspace_decision_defaults` when `kind == "decision"` and to `workspace_model_defaults` when `kind == "chat"`.
   - *Rationale*: Lets an administrator set both a workspace default chat model (e.g. `glm-5.4` or `claude-sonnet-4-6`) and a workspace default decision model (`gemini-decision-2`) simultaneously without schema migration friction or UI ambiguity.

2. **Unified `DecisionClient` Over Pinned `google-genai` Transport (`src/agentos/decision_model.py`)**:
   - *Decision*: Build a lightweight `evaluate_decisions(...)` helper that resolves the active workspace default `kind="decision"` connection (`resolve_decision(db, ws)`), formats `model=f"models/{clean_model}"` (stripping any leading `models/` before regex validation), dispatches `sdk_client.aio.decisions.create(...)` over `_ProtocolCompatTransport(wrap_model_transport(http._transport), protocol="gemini")` with `attempts=0` and a `4.0 s` timeout, checks/opens `model_cooldowns` on `402`/`429`, and records `model_calls` (`input=total_input_tokens`, `output=0`, `cached_input=total_cached_tokens`, `price_revision=revision`), `run_events` (`model_request` / `model_response` with `stage="decision"`), and a `trace_spans` entry (`operation="decision"`, `stage="decision"`).
   - *Rationale*: Zero reinvented HTTP client code; uses the exact Speakeasy-typed `google.genai` `AsyncDecisions.create` method already installed in `.venv` while inheriting all AgentOS SSRF, redaction, metering, and cooldown guarantees.

3. **Batching Turn-0 Pre-Flight & Sticky Checkpoint Tool Promotion (`src/agentos/runtime.py`, `src/agentos/deep_execution.py`, `src/agentos/deep_graph.py`)**:
   - *Decision*:
     - `DM-1a` (`ChatModel.route`): When `len(agents) >= 2` and a workspace decision default is active, evaluate a `choice` question mapping each eligible `agent_id` to its name, enabled tools, and bounded instruction summary. Accept the winning `choice` when `confidence >= 0.55` and `choice` is in `agents`; otherwise fall back to `router_llm.invoke_router_structured(...)`.
     - `DM-2a` (`ChatModel.plan_stages`): When `2 <= len(targets) <= 4` and a workspace decision default is active, evaluate a `choice` question over concrete valid topologies (`parallel_all`, `sequential_forward`, `lead_only` when `targets[0]` has `can_mention_peers=True`, and `complex_llm_plan`). Accept deterministic valid topologies when `confidence >= 0.65`; otherwise fall back to `router_llm.invoke_router_structured(...)`.
     - `DM-1b` + `DM-3` (`execute_deep_run`): Before building the Turn-0 graph on a fresh run (or reading the persisted `decision_turn0_preflight` `run_events` record on checkpoint resume/takeover!), evaluate one combined `decisions.create` call containing:
       1. One `noul` question per deferred MCP tool (up to 32 candidates), promoting the top `K <= 5` tools with `noul >= 0.55` (sorted lexicographically by wire name) into `pre_unlocked_mcp_wires` passed to `build_graph` -> `ScopeConfig` -> `allowed_eager_wires`.
       2. When `run.get("reasoning_enabled")` is `True` and `not run.get("explicit_reasoning_effort")` (i.e. `runs.reasoning_effort IS NULL`), one `choice` question over `{"low": ..., "medium": ..., "high": ...}` setting initial `run["reasoning_effort"]`.
   - *Rationale*: Batches `DM-1b` and `DM-3` into a *single* ~150 ms prefill call; sorting and persisting `pre_unlocked_mcp_wires` guarantees the offered `tools[]` array is identical across every turn and across crash takeovers.

4. **Conservative Semantic Guards for `DM-5`, `DM-6`, and `DM-7`**:
   - *`DM-5` (`WatchdogMiddleware`)*: Only consulted when `dec.disposition == "pending_action"`, `dec.primary_reason == "no_progress"`, and `dec.proposed_action in ("nudge", "wrap_up")` (at most twice per invocation to prevent unbounded suppressions). Passes only redacted operation names/statuses (`truncate_redacted_text`), suppressing the nudge only on `choice == "making_progress"` with `confidence >= 0.70`.
   - *`DM-6` (`AgentOSRubricMiddleware` / `PreFinishReceiptGuardMiddleware`)*: Runs once (`max_checks=1`) in `aafter_agent` when the Agent has mutating tools enabled (`any(not ro for ro in read_only_wires.values())`), produced a non-empty final answer, and recorded zero successful mutating tool receipts in the current Run. Evaluates `claims_completed_mutation` (`noul`) + `receipt_alignment` (`score` `0..2`); only injects a single self-check HumanMessage (`jump_to="model"`) when `noul >= 0.75` and `score < 1.0`.
   - *`DM-7` (`ChannelPoller`)*: Only consulted on PR/Issue *comments* (`issue_comment` / `pull_comment`, never initial PR/Issue bodies) that match `@trigger_handle` and are short (`<= 280` chars after stripping `@trigger_handle`). Skips Run creation (`decision = "ignored_non_actionable"`) only when `choice == "non_actionable_ack"` with `confidence >= 0.85`.

## Risks / Trade-offs

- **[Risk] Decision endpoint latency or outage delaying normal chat runs** → *Mitigation*: Enforce a strict `4.0 s` HTTP timeout (`attempts=0`), respect `model_cooldowns`, and wrap every decision call in a non-fatal fallback to existing behavior.
- **[Risk] Over-eager `DM-7` dropping a terse but real GitHub command (e.g. `@agent fix lint`)** → *Mitigation*: Restrict `DM-7` to comments `<= 280` chars, explicitly define imperative commands (`fix`, `review`, `check`, `merge`, `explain`, `?`) as `actionable_request` in `ChoiceQuestion.criteria`, and require `confidence >= 0.85` to ignore.
