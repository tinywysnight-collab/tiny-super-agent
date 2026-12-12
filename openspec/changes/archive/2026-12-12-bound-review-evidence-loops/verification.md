# Verification of bound-review-evidence-loops

## 2026-12-12 final verification — passed

**Completeness.** All 55 tasks complete. The delta adds 30 requirements, modifies one and removes two obsolete provider-specific requirements. HAR-01 through HAR-53 retain historical evidence plus the full integrated regression suite. Rechecked HAR-26 and HAR-35 and executed the new HAR-54 through HAR-56 controls. No open critical issues or warnings against the bounded-run acceptance criteria.

**Correctness.** Before the fixes, five fresh two-source pages stopped after three turns, five missing queries all reported zero streak and both streamed and JSON partial answers appeared complete. The tests in `tests/test_harness_v2.py` now deliver all five pages, count consecutive misses to three, credit no lines for a manifest, map the second item to lines 4 and 5 once and keep a length stop incomplete with its text and usage. Partial actions are never executed. `tests/test_run_bounds.py` still stops an unchanged cycle. The default four-child case and explicit limits of three and two pass in `tests/test_harness_execution.py`.

**Coherence.** The shared run guards compare ordered result digests. Structured views carry source offsets. No provider or review vocabulary is required for these decisions. The casebook reflects the current stable synthesis fraction, 600-second finalization window, 80% late-child threshold and recovery from a failed child. The platform's optional metered semantic request is separate from deterministic clearing.

**Quality check.** Reran `tests/harness_acceptance/matched.py` with the local Qwen4-35B-A3B-oQ4e-mtp model, the pinned read-only synthetic MCP fixtures and no Skill. Checked both answers against the [HAR-26 key and earlier baseline](evidence/HAR-26.md). Both cited Cedar 16, Alder 202 and Birch 389 with the expected values. No additional discrepancies were claimed. The handbook coverage events added 8, 377 and 15 lines. An overlapping read remained. The numbers do not demonstrate a cost saving.

| Fixture | Supported | Missed | False positives | Model turns | Reported input | Seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| PR hunks | 3/3 | 0 | 0 | 4 | 16,479 | 19.97 |
| Handbook | 3/3 | 0 | 0 | 5 | 43,382 | 20.91 |

The synthetic answer key tests only those seeded discrepancies. Completeness of an arbitrary live review is not established.

### Integration checks

- Locked dependency sync, Ruff, strict mypy (35 files), wheel and source build passed. The final backend run passed 433 tests with 92% overall coverage. Strict OpenSpec validation passed.
- The isolated browser suite passed 73 tests. The lost-response browser control passed. A fresh API and Worker on an ephemeral loopback port returned READY with one real GLM-5.4 receipt (3,230 input, 3 output, zero tool calls). The daily workspace remained offline.
- The automated and live checks listed above were executed. Manual browser walkthroughs and legacy provider matrices were not repeated in full. Earlier assessments below describe their original snapshots and are superseded by this recheck.

## 2026-12-12 integrated recheck — blocked

Integrated checks passed on 2026-12-12 with 419 backend tests, 91% coverage, 73 browser tests, Ruff, strict mypy, locked build and strict OpenSpec validation. The additional probes below exposed behavior outside the passing controls.

- Completeness. The tracker lists 53/53 tasks. The delta has 30 additions, one modification, 83 scenarios and two removals. The prior provider-specific parameters and patch paging remain absent. The HAR-01 through HAR-53 casebook and earlier live results are historical. Automated regressions were rerun, without replaying the live multi-provider comparisons or all manual steps.
- Correctness. Critical failure in “A productive pattern is not a cycle”. A real Worker with two controlled read tools returning distinct inline data for pages 1, 2 and 3 stopped with tool_cycle on the fourth request. In src/agentos/evidence_harness.py:352–401 these responses have no delivered ranges. At src/agentos/run_guards.py:107–121 names alone then trigger a cycle. Test for new results before declaring a cycle.
- Correctness. Critical failure in “Remember delivered tool evidence”. The compact manifest preview at src/agentos/deep_graph.py:262 is counted as original source lines by evidence_harness.py:338–341. In the stored single-run transcript, 15 summary lines were credited to a 4,987-line source. Map view coordinates explicitly. Five failed key lookups with distinct keys also left the no-progress streak at zero. Track empty outcomes separately from positive matches.
- Coherence. The default in src/agentos/delegation.py:88 is now four. HAR-35 and the bounded concurrency scenario prescribe three. Resolve the overlap with HV2-04 before merging both deltas. A length stop can also publish partial text as completed (src/agentos/deep_model.py:336–341 and :456). Preserve truncation evidence when assessing final answers.
- Do not archive or republish the manual until the integrated behavior matches the agreed scenarios.

## Historical verification before the integrated recheck

The following assessment is superseded.

**Passed.** All 53 tracked tasks, 30 added requirements, 1 modified requirement, 2 confirmed removals, and HAR-01 through HAR-53 are verified. The change is ready for archive.

| Dimension | Result |
| --- | --- |
| Completeness | 53/53 tracked tasks complete (`remaining: 0`). Strict OpenSpec validation passed (10/10). Delta contains 30 ADDED requirements, 1 MODIFIED requirement, 83 scenarios, and 2 REMOVED requirements (both removals confirmed absent in `src/agentos/`). Casebook covers HAR-01 through HAR-53. |
| Correctness | 400/400 backend tests passed with 92% total coverage (`evidence_harness.py` 95%, `deep_graph.py` 93%, `deep_model.py` 96%, `model_history.py` 98%, `tool_batch.py` 100%, `run_guards.py` 97%). Live 101-file PR #2 reviews passed on GLM-5.4, MiniMax-M4, and local Qwen4-35B. |
| Coherence | General-purpose harness modules (`evidence_harness.py`, `model_history.py`, `run_guards.py`, `tool_batch.py`) contain zero provider/GitHub hardcoding. Deterministic compaction replaces Deep Agents' LLM summarization middleware; forced summaries preserve requested formats; removed directory-scoped and provider-specific paging behaviors are absent. |

## Verification Highlights (HAR-40 through HAR-51)

- **Retry & SSE resilience (HAR-40)**: `RETRY_SECONDS` bounds retry wait/initiation without truncating already-started retried or non-streaming compatibility responses; SSE flushes trailing EOF frames and tolerates omitted tool-call delta `index`.
- **Concurrent MCP sessions & batch safety (HAR-41)**: `RunSessions` defers closing retired sessions until in-flight sibling reads finish and isolates teardown exceptions; `ToolBatch.slot` releases later slots even on cancellation.
- **Write fencing & publication release (HAR-42, HAR-48)**: Non-permission MCP `reply.isError` releases `pr_publication_attempts` markers; plugin HTTP `408`/`502`/`503`/`504` retain `tool_outcome_unknown` fences; `mcp_connections.backfill_readonly_catalog` preserves and backfills server-declared `readOnlyHint` annotations; `tool_batch.substep` assigns distinct deterministic step keys to every independent call in a batch (main graph and `task` subagent).
- **Large-scale multi-record indexing, local readers & compaction (HAR-43 through HAR-47, HAR-50)**: Large structured JSON collections (8+ records) unpack multi-line string fields onto physical lines and generate a provider-neutral `/large_tool_results/index/<id>` line-offset directory; local evidence readers (`read_file`, `grep`, `ls`, `glob`, `read_child_evidence`) are exempt from default external `TOOL_LIMIT`; two-tier compaction preserves assistant findings and `Unverified`/`Error` notices; `/run_history/` tracks actual delivered line intervals (`0 -> 1 -> 2 -> 3` in both mixed-first and history-first order); `delegate_contexts` decline recovers cleanly on standalone Agents.
- **Forced synthesis & subagent harness guards (HAR-49, HAR-51)**: Forced tool-free synthesis appends a closing `HumanMessage`, expands history budget to `>= 0.8`, rejects whitespace-only summaries as `empty_summary`, and avoids trailing-newline phantom unread offsets. Framework `task` (`general-purpose`) subagents run under `EvidenceHarness.for_subagent()` with isolated `acting_scope` (`["subagent", step]`) so replacement parent Workers never inherit a subagent's `streak=3`, and `deep_model.reserved_summary()` enforces single-attempt (`no retry/fallback`) + `>= 0.8` budget on subagent summaries without consuming the parent's `review_synthesis`.

## Automated & Live Evidence

- `uv sync --locked`: passed
- `uv run ruff check src/ tests/`: passed
- `uv run mypy --strict src/`: passed (35 source files)
- `openspec validate --all --strict`: passed (10/10)
- `uv build`: passed (`agentos_workspace-0.1.0` sdist + wheel)
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing`: **397 passed, 92% coverage**
- Previously recorded live 101-file PR #2 validation (`banking-code-review` skill, 128k context):
  - **GLM-5.4**: `completed` in 4m55s (15 turns, 57 tool calls, 0 failures/429s, 718,548 input tokens, 5,429-char structured review).
  - **MiniMax-M4**: `completed` in 7m30s (25 turns, 74 tool calls, 0 failures/429s, 1,240,863 input tokens, 8,526-char structured review — 8.7x fewer input tokens than pre-harness).
  - **Kimi-3.1**: Earlier run hit provider quota (`model_quota_usage`) and surfaced the `task` subagent guard gap fixed in R16/HAR-51. The three-model comparison remains paused.
- Previously recorded matched fixture benchmark remains in [HAR-26](evidence/HAR-26.md).

The verified English casebook is published at `testcases/bound-review-evidence-loops.md` and confirmed identical to `openspec/changes/bound-review-evidence-loops/testcases.md`.

## Independent HAR-51 re-verification

A temporary SQLite workspace and controlled model responses exercised both earlier findings through the Worker. After the child exhausted three reads without new evidence, a newly restored parent had a streak of zero, no inherited evidence handles and no stop signal. The parent completed with zero parent synthesis reservations. In a separate run the provider returned HTTP 429 on the child's reserved final call. Exactly one final request used a history fraction of 0.8. The run recorded the failure and produced no final report.

The full backend suite passed (397 tests, 92% coverage). Both targeted browser tests passed (budget and synthesis-failure visibility, model settings round-trip). Ruff, strict mypy, package build and strict OpenSpec validation passed. This verification did not restart the private PR comparison.

## R17 / HAR-52 follow-up verification (2026-12-11)

Verified tighter default run budgets (`INPUT_LIMIT = 1_500_000`, `TURN_LIMIT = 36`, `sub_turn_limit <= 12`), extended finalization window (`FINALIZATION_SECONDS = 300.0`), soft wrap-up guidance in `budget_warning`, nested `task` blocking inside subagents (`subagent_blocked` / `nested_subagent`), late parent `task` blocking at >= 60% input/turn/time budget (`subagent_blocked` / `late_budget`), and bilingual UI labels (`subagent_blocked` in `src/agentos/static/strings.js`).

- `uv run ruff check src/ tests/`: passed
- `uv run mypy --strict src/`: passed (35 source files)
- `openspec validate --all --strict`: passed (10/10)
- `uv build`: passed
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing`: **399 passed, 92% coverage** (`evidence_harness.py` 94%)
- Published `testcases/bound-review-evidence-loops.md` confirmed byte-identical to `openspec/changes/bound-review-evidence-loops/testcases.md`.

## R18 / HAR-53 follow-up verification (2026-12-11)

Verified max-reasoning synthesis stability and subagent isolation: consistent history budget fraction across collection and reserved synthesis (preserving KV-cache prefix reuse instead of expanding to `0.8`), extended `FINALIZATION_SECONDS = 600.0` (paired with the 150s stream idle timeout), recoverable subagent synthesis failure isolation (no longer aborting the parent run), `SUBAGENT_BUDGET_FRACTION = 0.8` aligned with the 20%-remaining budget warning, optional `/working_notes.md` guidance with direct injection into synthesis and subagent handoffs, and concise delegation/synthesis instructions.

- `uv run ruff check src/ tests/`: passed
- `uv run mypy --strict src/`: passed (35 source files)
- `openspec validate --all --strict`: passed (10/10)
- `uv build`: passed
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing`: **400 passed, 92% coverage** (`evidence_harness.py` 95%, `deep_model.py` 96%)
- Published `testcases/bound-review-evidence-loops.md` confirmed byte-identical to `openspec/changes/bound-review-evidence-loops/testcases.md`.

## HAR-35 default concurrency update

With five real Worker processes and a controlled local model in an isolated workspace, four briefs produced three running children and one queued. Releasing one child started the fourth. All four completed and the parent synthesized its result. The explicit limit of two still passed. The full backend suite passed (407 tests, 92% coverage), along with strict mypy, Ruff, build and a separate browser acceptance with a real local model receipt.
