# Spec Delta

## MODIFIED Requirements

### Requirement: Execute hermetic multi-trial A/B evaluations on Workers

Stateless Workers SHALL freeze immutable case snapshots and digests plus pinned model revisions at run start, and execute queued evaluation runs (`k` in `1..5`, `live` or `recorded` tool mode) after claimable live user runs, yielding only between trials and cancelling active trials on stop or lease loss. Trials MUST run hermetically from frozen inputs without leaking `/memory/`, personal OAuth tokens, child OTLP spans, or orphaned rows.

#### Scenario: Benchmark two Agent versions or model connections across live and recorded tool modes

- **WHEN** an administrator starts an A/B evaluation (`trials_k = 3`) across standard and `sandbox_profile`-enabled Agent versions with mutating external/MCP tools, `generate_image`, MCP resource reads, and `seed_files` in `recorded` mode while a live thread holds an unclaimable `queued` follow-up behind a `waiting` prompt (and later cancels an in-flight evaluation run or recovers after an expired trial lease)
- **THEN** Workers make forward evaluation progress without a `claim -> yield` busy-spin loop while still yielding between trials to newly claimable live user runs, sandbox-profiled Agents execute trials without `channel_access_revoked`, `recorded` mode replays argument-matched single-use mutating fixtures without `tool_outcome_unknown` and blocks unrecorded external writes, `generate_image`, MCP resource calls, and `execute` offline, cancellation aborts active trial work promptly, expired orphaned `is_eval` tasks are reaped automatically, and user `#tasks`, `search_history`, OTLP/live-trace streams, personal MCP OAuth tokens, model cooldowns, and `/memory/` remain untouched.

#### Scenario: Preserve frozen case snapshots and pinned model revisions across mid-run edits

- **WHEN** an administrator starts a multi-trial evaluation run (`trials_k = 2`) with explicit and Agent-bound model connections, and while the run is queued or yielded between trials the administrator edits one selected evaluation case, deletes another selected case, and updates both model connections to new models and endpoints (and separately starts a run whose pinned model revision is later removed)
- **THEN** every trial in the active evaluation run executes against the frozen case prompts, rubrics, assertions, `seed_files`, `recorded_tools`, and SHA-256 `case_digest` captured at run start, binds the exact `model_revision` pinned on `target_a` and `target_b` rather than drifting to `current_revision`, preserves non-admin thread-ACL filtering even after a private harvested case row is deleted, and fails explicitly with `pinned_model_revision_unavailable` if a pinned revision no longer exists.

### Requirement: Score trials with deterministic assertions and rubric judges

Each evaluation trial SHALL evaluate configured hard assertions and optional rubric criteria using calibrated workspace `kind="decision"` scoring (`output = 0`, gated on `min_judge_confidence`) or a non-closing multi-protocol (`openai`, `anthropic`, `gemini`) chat judge fallback, marking unjudged rubric trials `inconclusive` (`passed = False`) and reporting consistent suite-wide `pass@k`, `pass^k`, cache hit ratio, latency, and estimated USD.

#### Scenario: Compute pass@k, pass^k, and zero-output Decision rubric scores

- **WHEN** a `k = 3` evaluation run executes a multi-case suite where Variant A passes all 3 trials (`3/3`) and Variant B passes 2 of 3 trials (`2/3`, failing one forbidden-tool assertion in `plan` mode or under `approval_policy`), with rubric scoring evaluated first via `kind="decision"` (`output = 0`) and then via chat judge fallback across `openai`, `anthropic`, and `gemini` chat connections without closing the Worker's shared model transport
- **THEN** Variant A and Variant B report `pass_at_k` and `pass_pow_k` over the same consistent suite case denominator (including on partial or cancelled runs), Decision-backed rubric scoring records `judge_source = "gemini_decision"` (`output = 0`), chat judge fallback scores `openai`, `anthropic`, and `gemini` workspaces without tearing down pooled Worker transports, and subsequent live user runs on the same Worker continue succeeding.

#### Scenario: Escalate low-confidence Decision scores and mark unjudged rubric trials inconclusive

- **WHEN** a rubric-enabled evaluation trial receives a low-confidence `Gemini Decision` score (`confidence < 0.60`) in a workspace with a configured chat judge, and another rubric-enabled trial (including a stop-word-only rubric) runs when neither `Gemini Decision` nor any chat judge is available
- **THEN** the low-confidence Decision score escalates automatically to the chat judge fallback (`judge_source = "chat_fallback"`), while the trial with no available model judge records `judge_source = "inconclusive"`, `passed = False` (never awarding `1.0` on empty rubric terms), increments `trials_inconclusive` in the variant summary, and displays a localized `Inconclusive` verdict badge in `#evals`.
