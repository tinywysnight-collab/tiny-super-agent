# agent-evaluations Specification

## Purpose

Let workspace administrators build cold-start and trace-harvested evaluation datasets and execute hermetic multi-trial A/B benchmarks across Agent versions and model connections without polluting live workspace conversations.

## Requirements

### Requirement: Seed cold-start benchmark suites and harvest redacted trace cases

Only workspace administrators SHALL manage evaluation suites and cases, import idempotent built-in seed benchmark packs, view candidate regression threads, and harvest accessible traces (`POST /api/evals/harvest`). Harvesting MUST enforce thread membership, scrub secrets (including URL query credentials and composite Bearer tokens), strip personal `/memory/user/` paths and personal-OAuth MCP calls, and hide uninvited harvested cases and trial outputs from non-admin readers.

#### Scenario: Import built-in cold-start seed packs idempotently and block non-admin mutations

- **WHEN** a workspace administrator imports the built-in seed suites twice on a fresh workspace, edits a seeded case title or rubric via `PUT /api/evals/cases/{id}`, while an ordinary non-administrator member inspects `GET /api/evals` or attempts `POST /api/evals/seed` or `POST /api/evals/cases`
- **THEN** the first import populates the five built-in capability suites without hand-authored files, the second import updates or preserves them idempotently without duplicating suites or cases, editing a case preserves untouched `seed_files`, `recorded_tools`, and advanced assertion fields, ordinary members receive HTTP 403 (`access_denied`) on every dataset or run mutation, and `/memory/user/` or reserved mount paths (`/mcp-tools`, `/shared`, `/workspace`, `/baseline`) in `seed_files` fail validation with HTTP 422 while `/memory/` seeds apply Markdown boundary sanitization.

#### Scenario: Harvest an accessible thread with secret scrubbing and block uninvited private threads

- **WHEN** administrator `owner` harvests an accessible private thread containing an API bearer token, composite token, and URL query key (`?api_key=...`) in the prompt, external tool receipts, personal-OAuth MCP receipts, and `/memory/user/AGENTS.md` references, attempts to harvest member `alice`'s private 1-on-1 thread that `owner` was not invited to, inspects `GET /api/evals/candidates`, and uninvited non-admin member `alice` reads `GET /api/evals`, `GET /api/evals/suites/{id}`, and `GET /api/evals/runs/{id}`
- **THEN** harvesting the accessible thread persists a redacted `eval_cases` record (scrubbing credentials and URL query secrets to `[REDACTED]`, stripping `/memory/user/` paths, and excluding personal-OAuth MCP tool records), attempting to harvest `alice`'s private thread fails with HTTP 404 (`not_found`), `GET /api/evals/candidates` lists only accessible threads with redacted titles, and uninvited non-admin member `alice` cannot read private harvested case prompts, raw `recorded_tools`, or private-case trial excerpts.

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
