# Proposal

## Why

Super Agent currently relies either on multi-second generative LLM round-trips (unmentioned task routing, multi-Agent stage planning, rubric grading) or rigid syntactic counters (Watchdog `no_progress` windows, deferred MCP `/mcp-tools/.../SKILL.md` file-read discovery that forces an extra turn, and inbound GitHub `@mention` polite-acknowledgement noise). Google's Gemini Decisions API (`gemini-decision-2`, natively available in our locked `google-genai` SDK via `client.aio.decisions.create`) evaluates batches of structured binary (`noul`), categorical (`choice`), and rubric (`score`) questions in a single prefill pass (~120–170 ms, zero output tokens) with calibrated probabilities.

## What Changes

- Extend model connections (`model_connection_revisions.kind`) with `kind="decision"` (`protocol="gemini"`, default model hint `gemini-decision-2`, `input_media=[]`), stored with an optional workspace-default decision binding (`workspace_decision_defaults`) completely separate from the conversational `workspace_model_defaults` chat default, plus localized English and Simplified Chinese UI controls in `#models`.
- Add a native `src/agentos/decision_model.py` adapter wrapping `google.genai.Client.aio.decisions.create` over our SSRF-pinned `wrap_model_transport`, recording `stage="decision"` `model_calls` (`output=0`), `run_events`, and `trace_spans` while degrading gracefully to existing paths whenever unconfigured, cooled down, or unreachable.
- Wire Turn-0 pre-flight decisioning: `DM-1a` unmentioned Agent `choice` routing, `DM-1b` parallel `noul` Top-K (`K <= 5`) deferred MCP tool pre-promotion into Turn-0 `allowed_eager_wires` (persisted stickily across checkpoint reruns so `tools[]` never mutates mid-run), and `DM-3` dynamic initial `reasoning_effort` `choice` selection when `reasoning_enabled` is active and the caller did not pin an explicit effort.
- Wire `DM-2a` fast multi-Agent stage-topology `choice` pre-classification in `ChatModel.plan_stages`, `DM-5` semantic `no_progress` Watchdog `choice` adjudication in `WatchdogMiddleware`, `DM-6` pre-finish side-effect claim-vs-receipt `noul` + `score` verification, and `DM-7` GitHub Channel `@mention` polite-acknowledgement noise triage in `ChannelPoller`.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `model-connections`: Support `kind="decision"` (`protocol="gemini"`, zero output tokens, independent `workspace_decision_defaults` workspace default, and strict role separation from `chat` and `image` bindings).
- `interface-localization`: Localize `kind="decision"` model connection badges, protocol hints, and workspace decision-default labels in English and Simplified Chinese.
- `task-conversations`: Support Turn-0 `decisions.create` Agent routing (`DM-1a`), sticky Top-K deferred MCP tool pre-promotion (`DM-1b`), dynamic initial `reasoning_effort` selection (`DM-3`), and pre-finish side-effect claim-vs-receipt verification (`DM-6`) with zero-disruption fallback.
- `multi-agent-threads`: Support fast `choice` stage-topology pre-classification (`DM-2a`) ahead of generative stage planning when a workspace decision model is configured.
- `watchdog`: Support semantic `choice` adjudication (`DM-5`) on `no_progress` intervention windows to suppress false-positive nudges on genuinely progressing investigations.
- `event-channels`: Support calibrated `choice` noise triage (`DM-7`) on inbound GitHub `@mention` comments so high-confidence non-actionable acknowledgements do not spawn billable Agent runs.

## Impact

- Database & API: `src/agentos/schema.sql` (`model_connection_revisions_kind_check` + `workspace_decision_defaults`), `src/agentos/model_connections.py`, `src/agentos/decision_model.py` (new).
- Runtime & Workers: `src/agentos/runtime.py`, `src/agentos/deep_execution.py`, `src/agentos/deep_graph.py`, `src/agentos/channels.py`.
- Frontend UI: `src/agentos/static/models.js`, `src/agentos/static/strings.js`, `src/agentos/static/workspace.js`, `src/agentos/static/index.html`.
- Dependencies: None added (uses locked `google-genai==3.8.0`).
