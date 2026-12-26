# Proposal

## Why

AgentOS currently switches 100% of new conversations and Channel runs immediately to `MAX(version)` whenever an administrator edits an Agent definition, and lacks an integrated evaluation dataset flywheel or A/B benchmark runner to validate prompt, tool, or model changes before full-traffic promotion. Adding a cold-start seed benchmark + redacted trace-harvesting evaluation suite (`#evals`) paired with sticky per-thread canary rollouts (`agent_rollouts`) lets administrators measure `pass^k`, cache efficiency, latency, and cost across Agent versions or model connections and gradually promote or roll back versions without disrupting live conversations.

## What Changes

- **Cold-Start Seed Packs, Redacted Trace Harvesting, & Failure-Candidate Inbox (`src/agentos/evals.py`)**:
  - Ship 5 idempotent built-in seed benchmark suites (`routing-discovery`, `safety-receipts`, `memory-rag`, `artifact-delivery`, `multi-agent-handoff`) so fresh workspaces can benchmark models and Agent versions on Day 1 without hand-authored datasets.
  - Expose one-click redacted trace harvesting (`POST /api/evals/harvest`) from accessible threads / Trace Explorer and an automatic candidate inbox (`GET /api/evals/candidates`) surfacing threads that experienced model error diagnostics, Watchdog interventions, `DM-6` receipt blocks, HITL `reject`/`edit` reviews, or reruns—scrubbing all credentials via `redaction` and stripping personal `/memory/user/` data.
- **Worker-Executed Hermetic `pass^k` A/B Evaluation Runner & 3-Layer Graders**:
  - Persist `eval_suites`, `eval_cases`, `eval_runs`, and `eval_case_results` in PostgreSQL (`src/agentos/schema.sql`) and execute queued `eval_runs` asynchronously on stateless Workers (`Worker.once`, prioritizing live user runs first) inside ephemeral `is_eval = TRUE` trial tasks that run the authentic `execute_graph` stack (`live` virtual tools or deterministic `recorded` external tool replay) without polluting user task lists, `message_search_index`, Trace Explorer, `/memory/`, or canary health counters.
  - Score trials via deterministic hard assertions (`expected_status`, `must_call_tools`, `forbid_tools`, `must_contain`, `must_not_contain`, `require_export`, `max_tool_failures`), zero-output Gemini Decision `score` judging (`decision_model.py`), and read-only chat rubric fallback, reporting `pass@k`, `pass^k` (`k=1..5`), cache hit ratio, latency, and estimated USD across single targets or side-by-side A/B comparisons (Agent `vA` vs `vB` or Model Connection `A` vs `B`).
- **Sticky Per-Thread Agent Canary Rollouts & Auto-Rollback (`agent_rollouts`)**:
  - Add `agent_rollouts` (`stable_version`, `candidate_version`, `canary_bps`, `auto_rollback`, rollback metadata) while keeping `100%` instant promotion as the default `save_agent` behavior so normal edits require zero extra clicks.
  - Support saving an edited Agent version as a `0%` candidate draft or `1..99%` canary, deterministically bucketing new threads and Channel tasks sticky per `(ws, agent_id, user_id, bucket_key)` into `tasks.version` / `task_agents.version`, switching `stable_version` back to any historical version in one click without creating a new version, and automatically pausing `canary_bps` to `0` on candidate error spikes.
- **Bilingual `#evals` Dashboard, Trace Harvest Shortcut, & `#agent/<id>` Rollout Console**:
  - Add localized English and Simplified Chinese `#evals` management/comparison views, Trace Explorer / thread "Save as Eval Case" actions, `#edit/<id>` release-mode selector (`100%`, `0%` draft, `10% / 25% / 50%` canary), `#agent/<id>` Version & Rollout traffic controls (`0% / 10% / 25% / 50% / 100%` + historical rollback + auto-rollback toggle), and one-click candidate rollout/promotion directly from `#evals` reports.

## Capabilities

### New Capabilities
- `agent-evaluations`: Built-in cold-start benchmark suites, thread-ACL-enforced redacted trace harvesting and failure-candidate inbox, Worker-executed hermetic `pass@k` / `pass^k` A/B evaluations across Agent versions and model connections (`live` and `recorded` tool modes), and multi-layer assertion/Decision/rubric grading.

### Modified Capabilities
- `agent-configuration`: Add sticky per-thread Agent version canary rollouts (`0%` draft, `1..99%` canary, `100%` instant promote default), one-click historical version rollback, and automatic error-spike canary pause.
- `interface-localization`: Localize the `#evals` benchmark workspace, trace-harvest dialogs, and `#agent/<id>` / `#edit/<id>` rollout and version-history controls in English and Simplified Chinese while preserving unsaved inputs and drafts across language switches.

## Impact

- **Database & Docs (`src/agentos/schema.sql`, `docs/DATABASE.md`)**: Additive idempotent `eval_suites`, `eval_cases`, `eval_runs`, `eval_case_results`, `agent_rollouts`, and `tasks.is_eval` DDL + `pg_notify` triggers.
- **Backend (`src/agentos/evals.py`, `src/agentos/eval_api.py`, `src/agentos/store_types.py`, `src/agentos/store_auth_agents.py`, `src/agentos/store_submission.py`, `src/agentos/store_threads.py`, `src/agentos/store_execution.py`, `src/agentos/channels.py`, `src/agentos/media_policy.py`, `src/agentos/model_connections.py`, `src/agentos/memory.py`, `src/agentos/trace_explorer.py`, `src/agentos/observability_api.py`, `src/agentos/runtime.py`, `src/agentos/api.py`)**: Zero new third-party dependencies (`pyproject.toml` and `uv.lock` unchanged); `SYSTEM_TOOL_NAMES` unchanged (22 tools).
- **Frontend (`src/agentos/static/evals.js`, `src/agentos/static/workspace.js`, `src/agentos/static/trace_explorer.js`, `src/agentos/static/strings.js`, `src/agentos/static/workspace.css`, `src/agentos/static/index.html`)**: Localized EN/`zh-CN` `#evals` dashboard, trace harvesting, and `#agent/<id>` / `#edit/<id>` rollout controls.
