# agent-evaluations Specification

## Purpose

Let workspace administrators build cold-start and trace-harvested evaluation datasets and execute hermetic multi-trial A/B benchmarks across Agent versions and model connections without polluting live workspace conversations.

## Requirements

### Requirement: Seed cold-start benchmark suites and harvest redacted trace cases

Only workspace administrators SHALL manage evaluation suites and cases, import idempotent built-in seed benchmark packs, view candidate regression threads, and harvest accessible conversation traces into evaluation cases (`POST /api/evals/harvest`). Harvesting MUST enforce thread membership access, scrub secrets from prompts and recorded tool payloads, and strip personal `/memory/user/` paths.

#### Scenario: Import built-in cold-start seed packs idempotently and block non-admin mutations

- **WHEN** a workspace administrator imports the built-in seed suites twice on a fresh workspace, while an ordinary non-administrator member inspects `GET /api/evals` or attempts `POST /api/evals/seed` or `POST /api/evals/cases`
- **THEN** the first import populates the five built-in capability suites without hand-authored files, the second import updates or preserves them idempotently without duplicating suites or cases, ordinary members can inspect summary results read-only if permitted or receive HTTP 403 (`access_denied`) on every dataset or run mutation, and `/memory/user/` paths in `seed_files` fail validation with HTTP 422.

#### Scenario: Harvest an accessible thread with secret scrubbing and block uninvited private threads

- **WHEN** administrator `owner` harvests an accessible thread containing an API bearer token in the prompt, external tool receipts, and a `/memory/user/AGENTS.md` read, attempts to harvest member `alice`'s private 1-on-1 thread that `owner` was not invited to, and inspects `GET /api/evals/candidates` after threads experience a model diagnostic error, Watchdog intervention, HITL rejection, or rerun
- **THEN** harvesting the accessible thread persists a redacted `eval_cases` record (scrubbing credentials to `[REDACTED]` and omitting `/memory/user/` tool records), attempting to harvest `alice`'s private thread fails with HTTP 404 (`not_found`) without disclosing `alice`'s prompt, and `GET /api/evals/candidates` lists only threads accessible to the acting administrator with their failure/correction signal badges.

### Requirement: Execute hermetic multi-trial A/B evaluations on Workers

Stateless Workers SHALL claim and execute queued evaluation runs (`k` in `1..5`, `live` or `recorded` tool mode) across one target or an A/B pair of Agent versions or model connections after live user runs. Every trial MUST run inside an isolated ephemeral scope without polluting user task lists, search indexes, Trace Explorer, `/memory/`, or canary failure counters.

#### Scenario: Benchmark two Agent versions or model connections across live and recorded tool modes

- **WHEN** an administrator starts an A/B evaluation (`trials_k = 3`) comparing Agent `v1` against `v2` (or Chat Connection A against Chat Connection B) across cases with `seed_files` and `recorded_tools`, and a live user conversation is queued concurrently
- **THEN** Workers prioritize the live user conversation before claiming evaluation work, replay `recorded_tools` deterministically without external write side effects in `recorded` mode, execute authentic virtual file and `Plan/Act` middlewares per trial, clean up ephemeral trial tasks on completion, and leave user `#tasks`, `search_history`, `#observability` Trace Explorer, and live `/memory/` completely untouched.

### Requirement: Score trials with deterministic assertions and rubric judges

Each evaluation trial SHALL evaluate configured hard assertions (terminal status, required or forbidden tools, substring checks, exported artifacts, and tool failure caps) and optional rubric criteria using the workspace `kind="decision"` model (`output = 0`) or a bounded read-only chat fallback, reporting `pass@k`, `pass^k`, cache hit ratio, latency, and estimated USD.

#### Scenario: Compute pass@k, pass^k, and zero-output Decision rubric scores

- **WHEN** a `k = 3` evaluation run executes one case where Variant A passes all 3 trials (`3/3`) and Variant B passes 2 of 3 trials (`2/3`, failing one forbidden-tool assertion in `plan` mode), with a rubric evaluated by the workspace `kind="decision"` connection (and a second run where the decision endpoint is absent or returns HTTP 503)
- **THEN** Variant A reports `pass_at_k = 1.0` and `pass_pow_k = 1.0` while Variant B reports `pass_at_k = 1.0` and `pass_pow_k = 0.0` with per-assertion failure evidence, Decision-backed rubric scoring records `judge_source = "gemini_decision"` (`output = 0`), and when the decision connection is absent or unavailable the scorer falls back cleanly without failing the evaluation run.
