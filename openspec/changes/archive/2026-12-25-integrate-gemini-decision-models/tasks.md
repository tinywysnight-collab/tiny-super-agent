# Tasks

Manual end-to-end acceptance cases are maintained in [testcases.md](testcases.md) (`DM-01` through `DM-07`).

## 1. Schema, Model Connections API & Localized UI (`kind="decision"`)

- [x] 1.1 Extend `src/agentos/schema.sql` (`model_connection_revisions_kind_check` + idempotent `DO $$` constraint upgrade + `workspace_decision_defaults`) and `src/agentos/model_connections.py` (`kind="decision"`, `protocol="gemini"`, `input_media=[]`, `is_decision_default`, `resolve_decision`, and strict `chat`/`image`/`decision` role guards), verifying connection CRUD and role-separation unit/integration tests pass (`DM-01`).
- [x] 1.2 Localize `kind="decision"` controls, Gemini protocol lock guidance, and workspace decision-default badges in English and Simplified Chinese across `src/agentos/static/models.js`, `src/agentos/static/strings.js`, and `src/agentos/static/workspace.js` (updating `?v=` asset hashes in `src/agentos/static/index.html`), verifying `#models` UI and language-switch tests pass (`DM-01`).

## 2. Native Gemini Decisions SDK Adapter & Metering (`src/agentos/decision_model.py`)

- [x] 2.1 Implement `src/agentos/decision_model.py` wrapping `google.genai.Client.aio.decisions.create` (`noul`, `choice`, `score`) over `wrap_model_transport`, with `4.0 s` bounded timeout, `model_cooldowns` handling, `stage="decision"` `model_calls` (`output = 0`), `run_events`, and `trace_spans`, plus non-fatal `None` fallback when unconfigured or unreachable, verifying metering and outage-fallback tests pass (`DM-02`).

## 3. Turn-0 Pre-Flight Routing, Stage Planning & Sticky Tool Promotion (`DM-1a`, `DM-1b`, `DM-2a`, `DM-3`)

- [x] 3.1 Wire `DM-1a` unmentioned Agent `choice` routing and `DM-2a` multi-Agent stage-topology `choice` pre-classification into `ChatModel.route` and `ChatModel.plan_stages` in `src/agentos/runtime.py` with confidence-gated fallback to `invoke_router_structured`, verifying routing and 2-peer parallel/sequential planning tests pass (`DM-03`, `DM-04`).
- [x] 3.2 Wire batched Turn-0 pre-flight `DM-1b` Top-K (`K <= 5`, `noul >= 0.55`, sorted deterministically) deferred MCP tool pre-promotion and `DM-3` dynamic initial `reasoning_effort` `choice` selection into `src/agentos/deep_execution.py` and `src/agentos/deep_graph.py`, persisting `pre_unlocked_mcp_wires` across checkpoint resumptions so `tools[]` never mutates mid-run, verifying Turn-0 tool unlock and checkpoint-sticky tests pass (`DM-03`).

## 4. Watchdog Adjudication, Pre-Finish Receipt Guard & Channel Noise Triage (`DM-5`, `DM-6`, `DM-7`)

- [x] 4.1 Wire `DM-5` semantic `choice` adjudication (`making_progress` | `semantic_loop` | `blocked`) into `WatchdogMiddleware` for `no_progress` `nudge`/`wrap_up` candidates and `DM-6` pre-finish side-effect claim-vs-receipt `noul` + `score` verification into `src/agentos/deep_graph.py`, verifying false-positive nudge suppression and unbacked mutation claim detection tests pass (`DM-05`, `DM-06`).
- [x] 4.2 Wire `DM-7` calibrated `choice` noise triage (`actionable_request` | `non_actionable_ack`) for short `@trigger` PR/Issue comments into `ChannelPoller` in `src/agentos/channels.py`, recording `ignored_non_actionable` when `confidence >= 0.85` without spawning a Run, verifying Channel triage tests pass (`DM-07`).

## 5. End-to-End Integration Verification

- [x] 5.1 Register `tests/test_decision_models.py` in `tests/qa_catalog.py` and verify `uv run ruff check src/ tests/ scripts/`, `uv run mypy --strict src/`, `openspec validate --strict`, and `uv run python scripts/qa.py affected` pass with zero regressions (`DM-01`–`DM-07`).

## Workflow follow-up

- Verify implementation completeness against all delta specs and publish `testcases.md` to `testcases/integrate-gemini-decision-models.md` linked in `testcases/README.md`.
- Sync delta specs to `openspec/specs/`, validate `--specs --strict`, and archive the change before running full QA and deploying to `minikube` `dev`.
