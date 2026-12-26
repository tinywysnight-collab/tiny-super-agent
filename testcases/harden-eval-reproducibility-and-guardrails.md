# Manual End-to-End Acceptance Cases: Evaluation Reproducibility, Calibrated Rubric Judging, and External-Write Approval Advisory

Use these manual end-to-end cases against a running AgentOS API and independent stateless Worker sharing an isolated Generation-2 PostgreSQL schema (as documented in `README.md` and `AGENTS.md`). Keep real provider credentials on the server only and record redacted evidence.

---

## Case `EVR-01`: Frozen Case Snapshots & Post-Delete Thread-ACL Preservation Across Mid-Run Edits (`EV-01`)

- **Spec scenario**: `agent-evaluations` — *Execute hermetic multi-trial A/B evaluations on Workers* / *Preserve frozen case snapshots and pinned model revisions across mid-run edits*
- **Prerequisites and roles**: Workspace administrator `owner` and uninvited non-administrator member `alice`; one running API and one stateless Worker.
- **Concrete inputs**:
  - Private 1-on-1 thread `T-priv` owned by `owner` (`alice` not invited), harvested via `POST /api/evals/harvest` into case `C-harvest`.
  - Custom case `C-edit` in the same suite with `prompt = "Return token FROZEN-ALPHA-1"`, `assertions = {"expected_status": "completed", "must_contain": ["FROZEN-ALPHA-1"]}`.
  - Evaluation run `ER-snap` (`trials_k = 2`, `tool_mode = "recorded"`) selecting `[C-edit, C-harvest]`.
- **Actions**:
  1. Queue `ER-snap` via `POST /api/evals/runs` before the Worker claims it (or pause between trial 1 and trial 2 while a live user run preempts the Worker).
  2. Mutate `C-edit` via `PUT /api/evals/cases/{C-edit}` to `prompt = "Return token MUTATED-BETA-2"`, `assertions = {"expected_status": "completed", "must_contain": ["MUTATED-BETA-2"]}`.
  3. Delete `C-harvest` via `DELETE /api/evals/cases/{C-harvest}`.
  4. Let the Worker execute `ER-snap` to completion and inspect `GET /api/evals/runs/{ER-snap}` as `owner` and as `alice`.
- **Expected results**:
  - `ER-snap` completes all `4` trials (`2 cases * k = 2`) using the frozen `FROZEN-ALPHA-1` prompt/assertions and frozen `C-harvest` definition captured at `start_eval_run`.
  - Every `eval_case_results` row for `C-edit` carries the initial SHA-256 `case_digest`, and `ER-snap.summary.suite_digest` remains stable.
  - Even though `C-harvest` was deleted from `eval_cases`, uninvited non-admin `alice` calling `GET /api/evals` and `GET /api/evals/runs/{ER-snap}` still cannot see `C-harvest`'s private title, summary row, or `reply_excerpt`.
- **Evidence to record**: `GET /api/evals/runs/{ER-snap}` payload (`owner` vs `alice`), `summary.suite_digest`, and `results[*].case_digest`.

---

## Case `EVR-02`: Pinned Model Connection Revisions Across Explicit and Agent-Bound Targets (`EV-02`)

- **Spec scenario**: `agent-evaluations` — *Execute hermetic multi-trial A/B evaluations on Workers* / *Preserve frozen case snapshots and pinned model revisions across mid-run edits*
- **Prerequisites and roles**: Workspace administrator `owner`; chat model connections `Conn-Explicit` (`model = "pinned-explicit-v1"`) and `Conn-Bound` (`model = "pinned-bound-v1"`), with Agent `BenchAgent` v1 bound to `Conn-Bound`.
- **Concrete inputs**:
  - Evaluation run `ER-pin` (`trials_k = 2`) with `target_a = {"agent_id": BenchAgent.id, "version": 1}` (Agent-bound connection) and `target_b = {"agent_id": BenchAgent.id, "version": 1, "model_connection": Conn-Explicit.id}` (explicit connection).
  - Concurrent `PUT /api/model-connections/{Conn-Bound.id}` (`model = "drifted-bound-v2"`) and `PUT /api/model-connections/{Conn-Explicit.id}` (`model = "drifted-explicit-v2"`).
- **Actions**:
  1. Queue `ER-pin` via `POST /api/evals/runs` and verify `target_a.model_revision` and `target_b.model_revision` are recorded as integer revision IDs.
  2. Before or during Worker execution, update both `Conn-Bound` and `Conn-Explicit` to `drifted-bound-v2` and `drifted-explicit-v2`.
  3. Let the Worker execute `ER-pin` and inspect outbound model requests and `GET /api/evals/runs/{ER-pin}`.
  4. Queue a second run `ER-missing`, delete its pinned `model_connection_revisions` row in an isolated test schema, and run `Worker.once()`.
- **Expected results**:
  - All Variant A trials invoke `"pinned-bound-v1"` and all Variant B trials invoke `"pinned-explicit-v1"` (zero calls to `"drifted-*"`).
  - `#evals` displays the pinned revision badge (`rev #<n>`) on each variant card.
  - `ER-missing` fails explicitly with `status = "failed"` and `error = "pinned_model_revision_unavailable"` rather than drifting to another connection.
- **Evidence to record**: Recorded upstream request `model` names per trial, `target_a.model_revision` / `target_b.model_revision`, and `ER-missing` failure payload.

---

## Case `EVR-03`: Low-Confidence Decision Judge Escalation and Fail-Closed `inconclusive` Rubric Verdicts (`EV-03`)

- **Spec scenario**: `agent-evaluations` — *Score trials with deterministic assertions and rubric judges* / *Escalate low-confidence Decision scores and mark unjudged rubric trials inconclusive*
- **Prerequisites and roles**: Workspace administrator `owner`; suite containing rubric case `C-rubric` (`rubric = "Provide accurate report"`, `min_rubric_score = 0.7`) and stop-word-only rubric case `C-stop` (`rubric = "the and for with report verify"`).
- **Concrete inputs**:
  - Sub-run A: Workspace `Gemini Decision` connection returns `score = 0.95` with low `confidence = 0.35` (`< 0.60`), while workspace chat connection returns `{"score": 0.88, "reason": "Verified by secondary chat judge"}`.
  - Sub-run B: Both `Gemini Decision` and chat judge endpoints are unavailable (or workspace has no usable judge endpoint), executing `C-rubric` and `C-stop`.
- **Actions**:
  1. Execute Sub-run A on a Worker and inspect `GET /api/evals/runs/{id}` and `#evals` in the browser.
  2. Execute Sub-run B on a Worker without a reachable LLM judge and inspect `GET /api/evals/runs/{id}` and `#evals` in English and Simplified Chinese.
- **Expected results**:
  - In Sub-run A, low Decision confidence (`0.35 < 0.60`) automatically escalates to `_chat_fallback_rubric_score`, recording `judge_source = "chat_fallback"`, `rubric_score = 0.88`, and `passed = True`.
  - In Sub-run B, `C-stop` receives diagnostic `rubric_score = 0.0` (never `1.0`), both `C-rubric` and `C-stop` record `judge_source = "inconclusive"` and `passed = False` (`hard_passed = True`), `summary.variants.a.trials_inconclusive == 2`, and `#evals` renders an amber `Inconclusive` / `待复核` verdict badge.
- **Evidence to record**: `eval_case_results` rows for Sub-run A and Sub-run B, `summary.variants.a.trials_inconclusive`, and `#evals` UI screenshot/DOM check.

---

## Case `EVR-04`: Agent Editor External-Write Approval Advisory in English and Simplified Chinese

- **Spec scenario**: `agent-configuration` — *Configure per-version tool approval policies* / *Warn and offer external-write approval in the Agent editor*
- **Prerequisites and roles**: Workspace administrator `owner`; workspace catalog containing at least one non-read-only external MCP or plugin tool (`read_only = false`) and one read-only MCP tool (`read_only = true`).
- **Concrete inputs**:
  - `#new` (or `#edit/general`) form with unsaved `name = "Ops Ticket Helper"`, `instructions = "Triage incidents carefully"`, and `approval_policy = "none"`.
- **Actions**:
  1. Open `#new` in the browser; verify `[data-approval-write-warning]` is hidden when no non-read-only external tools are checked and stays hidden when checking only the read-only MCP tool.
  2. Check the non-read-only external tool checkbox while `approval_policy` is `"none"`.
  3. Verify `[data-approval-write-warning]` becomes visible immediately without losing typed `name` or `instructions` values, switch UI language to Simplified Chinese (`zh-CN`), and verify localized warning text.
  4. Click the inline one-click `[data-apply-external-writes-approval]` button inside the warning banner.
- **Expected results**:
  - Checking a non-read-only external tool under `approval_policy = "none"` reveals `[data-approval-write-warning]` immediately in both English and Simplified Chinese while preserving unsaved form inputs.
  - Clicking `[data-apply-external-writes-approval]` switches `select[name="approval_policy"]` to `"external_writes"` and hides `[data-approval-write-warning]`; saving the Agent persists `approval_policy = "external_writes"`.
- **Evidence to record**: Browser DOM state before/after checking the write tool and saved `GET /api/agents` `approval_policy` field.
