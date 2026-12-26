# Design

## Context

See `proposal.md` for motivation. Currently in `src/agentos/evals.py`:
1. `start_eval_run` stores only `summary.case_ids`, and `execute_claimed_eval_run` re-queries `SELECT * FROM eval_cases` on every claim or preemption recovery (`EV-01`).
2. `_normalize_eval_target` and `_create_ephemeral_eval_trial_sync` resolve `model_connections.current_revision` at trial creation rather than freezing `model_revision` at run start (`EV-02`).
3. `score_eval_trial` accepts low-confidence `Gemini Decision` rubric scores without secondary verification and lets `_heuristic_rubric_fallback` mark unjudged rubric trials `passed = True` (including awarding `1.0` when rubric tokens reduce to stop words) (`EV-03`).
4. `#new` and `#edit/{id}` in `src/agentos/static/workspace.js` default `approval_policy` to `"none"` without alerting administrators when non-read-only external MCP or plugin tools are selected.

## Goals / Non-Goals

**Goals:**
- Guarantee within-run reproducibility across Worker yields, crash recovery, concurrent `eval_cases` edits/deletions, and `model_connections` updates.
- Preserve non-admin harvested thread-ACL filtering even if a harvested `eval_cases` row is deleted after an `eval_runs` row is created.
- Ensure rubric-enabled trials only count as `passed = True` when graded by an authoritative model judge (`gemini_decision` above calibrated confidence or multi-protocol `chat_fallback`), surfacing `inconclusive` clearly in API summaries and `#evals`.
- Warn administrators inline in `#new` / `#edit/{id}` when non-read-only external tools are paired with `approval_policy = "none"`, without breaking API defaults or unsaved editor drafts.

**Non-Goals:**
- Building a multi-table versioned dataset Git/branching engine or a second evaluation execution CLI/daemon outside the existing `Store` + `Worker`.
- Introducing a generic 4-stage Python callback guardrail framework or altering the default `approval_policy="none"` REST contract on `POST /api/agents`.
- Adding any third-party packages to `pyproject.toml` or `uv.lock`.

## Decisions

### 1. Store Frozen Case Snapshots in a Dedicated `eval_runs.case_snapshots` JSONB Column (`EV-01`)
- **Decision**: Add `case_snapshots JSONB NOT NULL DEFAULT '[]'::jsonb` to `eval_runs` (and `case_digest TEXT NOT NULL DEFAULT ''` to `eval_case_results`) via idempotent `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` in `src/agentos/schema.sql`. At `start_eval_run`, compute a canonical SHA-256 `case_digest` over `(title, prompt, execution_mode, rubric, assertions, seed_files, recorded_tools)` for each selected case, compute `suite_digest` over the ordered `(case_id, case_digest)` list, store full case objects (including `source_task` and `suite_source`) in `eval_runs.case_snapshots`, and store lightweight `suite_digest` + `case_digests` in `eval_runs.summary`.
- **Rationale / Alternatives Considered**: Storing full `recorded_tools` and `seed_files` inside `eval_runs.summary` was rejected because `GET /api/evals` returns `summary` for the recent-runs list—embedding multi-kilobyte tool fixtures there would bloat overview payloads and require stripping `recorded_tools` from `summary` on every overview read. A dedicated `case_snapshots` column keeps `GET /api/evals` lean, lets `execute_claimed_eval_run` read 100% from frozen snapshots (falling back to `eval_cases` only for pre-upgrade rows with empty `case_snapshots`), and lets `get_eval_run_detail` / `list_eval_runs` enforce non-admin `source_task` thread ACLs even after an `eval_cases` row is deleted.

### 2. Pin `model_revision` Across Both Explicit and Bound Evaluation Targets (`EV-02`)
- **Decision**: Extend `_normalize_eval_target` to resolve and store `model_revision` (`int | None`), `model_revision_pinned = True`, `protocol`, `context_window`, and `resolved_connection` for both explicit `model_connection` overrides and Agent-bound or workspace-default connections. In `_create_ephemeral_eval_trial_sync`, when `model_revision_pinned` is true:
  - If `model_revision is not None`, load the exact row from `model_connection_revisions v JOIN model_connections c ON c.id = v.connection WHERE c.ws = %s AND v.revision = %s` and verify `model_connections.provider(store, pinned_rev)` succeeds; if missing or undecryptable, raise `Problem(422, "pinned_model_revision_unavailable")` and fail the evaluation run explicitly.
  - If `model_revision is None`, bind the pinned plain model setting (`revision = None`) without re-querying `workspace_model_defaults`.
- **Rationale / Alternatives Considered**: `model_connection_revisions` is already append-only on `PUT /api/model-connections/{id}`, and `run_model_bindings` already binds by integer `revision`. Reusing the existing `model_connection_revisions` PK requires zero new tables and aligns evaluation trials with normal `Run` revision-binding invariants.

### 3. Calibrated Decision Confidence Escalation and `inconclusive` Rubric Verdict (`EV-03`)
- **Decision**:
  1. Gate `Gemini Decision` rubric scores on `min_judge_confidence = float(assertions.get("min_judge_confidence", 0.60))` (clamped to `[0.0, 1.0]`). When `ans.confidence < min_judge_confidence`, automatically escalate to `_chat_fallback_rubric_score` (passing the trial target's pinned `model_revision` as a fallback judge target if no workspace default chat connection is set).
  2. When a case defines a non-empty `rubric` and neither calibrated `Gemini Decision` nor `chat_fallback` produces a score, compute `_heuristic_rubric_fallback` (returning `0.0` instead of `1.0` when `not terms`) strictly as a diagnostic `rubric_score`, set `judge_source = "inconclusive"` and `passed = False`, and aggregate `trials_inconclusive` and `judge_sources` in `compute_eval_summary`.
  3. Render `judge_source === "inconclusive"` in `#evals` (`src/agentos/static/evals.js`) with an amber `Inconclusive` verdict badge (`is-inconclusive`) and localized label in English and Simplified Chinese.
- **Rationale / Alternatives Considered**: Hard-failing the entire `eval_run` with HTTP/Worker status `failed` when no LLM judge is reachable would discard deterministic `hard_passed` telemetry and reply excerpts. Recording the completed trial with `judge_source = "inconclusive"` and `passed = False` preserves diagnostic visibility while guaranteeing unjudged heuristic scores never pass a release gate.

### 4. Non-Intrusive DOM-Synced External-Write Approval Advisory in `#new` / `#edit/{id}`
- **Decision**: Determine whether any checked external tool (`input[name="tools"]:checked`) maps to a `catalog.definitions` entry with `kind !== "mcp_resource" && !Boolean(def.read_only)`. Render `<div class="approval-write-warning" data-approval-write-warning role="status">` inside `approvalPolicyControl` in `src/agentos/static/workspace.js` (with a `<button type="button" data-apply-external-writes-approval>` shortcut that sets `select[name="approval_policy"].value = "external_writes"` and re-syncs visibility), updating `hidden` directly on `change` events inside `#definition` without re-rendering the form.
- **Rationale / Alternatives Considered**: Updating the banner element in place avoids losing keyboard focus, scroll position, or unsaved text drafts in `#definition`.

## Risks / Trade-offs

- **[Risk] Rolling upgrade compatibility with existing `eval_runs` rows** → `case_snapshots` defaults to `'[]'::jsonb`, `case_digest` defaults to `''`, and `_load_cases_and_completed` / `_create_ephemeral_eval_trial_sync` fall back cleanly when `case_snapshots` is empty or `model_revision_pinned` is absent.
- **[Risk] Non-admin ACL leakage after deleting a private harvested `eval_cases` row** → `case_snapshots` retains `id`, `suite_id`, `source_task`, and `suite_source`, and `get_eval_run_detail` / `list_eval_runs` evaluate `_accessible_case_ids_for_member` across the union of live `eval_cases` and the run's `case_snapshots` while never returning raw `case_snapshots` (`recorded_tools`) to non-administrators.

## Migration Plan

1. Apply additive `ALTER TABLE` statements automatically via `Store.initialize_schema()` (`ddl_digest` change in `src/agentos/schema.sql`).
2. Back up `agentos_dev` (`pg_dump`), build and load the updated container image into `minikube`, run `helm upgrade --wait` in namespace `dev`, and verify all 4 Pods (`2/2 Running`) and `/health/ready` on both HTTPS hosts.
