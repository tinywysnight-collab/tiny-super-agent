# Verification report for separate-native-stage-budgets

Verified on 2026-12-13. Archive remains on hold for owner testing.

| Dimension | Result |
| --- | --- |
| Completeness | All six tasks, three requirements and seven scenarios covered. |
| Correctness | The original long-run denial is reproducible before the fix. Both the historical configuration and the exact collection boundary now admit eligible correction with sufficient resources. Resource exhaustion still prevents a send. |
| Coherence | The installed Deep Agents rubric, native search, LangChain retry wrapper and existing request ledger continue to control evaluation and recovery. The change adds no new graph, provider, schema, task-specific branch or independent token pool. |

## Separate native stage allowances while sharing task resources

### SB-01 Respect the default and configured collection ceiling

Controlled Worker requests in `tests/test_main_context_guidance.py`, `tests/test_harness_v2.py` and `tests/test_stage_limit_delivery.py` showed 64 and 63 available turns by default. A separate temporary SQLite check fed 64 model receipts through the actual policy, checked the remaining count before every turn and compared the two endings. A normal answer on turn 64 had no forced-summary blocker. A further tool request at turn 64 reserved the protected summary. Both drafts froze the grading ceiling at 13. A two-turn override stopped extra collection and kept the reserved summary tool-free. `tests/test_native_revision.py` distinguishes an ordinary answer at the cap from a protected summary. A response without reported input retained the full estimate in both the reminder and the stop decision. The default is in `src/agentos/batch_budget.py`. Both decisions use `EvidenceHarness.collection_usage` in `src/agentos/evidence_harness.py`.

### SB-02 Revise a completed answer after a long initial grade

The regression in `tests/test_grader_budget.py` recorded 32 main turns, ten native inspections and a negative verdict. Before the fix, both the 36-turn and 32-turn variants stopped after 11 grading requests. After the fix both sent one tool-free correction and two recheck requests. The recheck began with the original ceiling of 13. `JudgeTransport.reserve` in `src/agentos/answer_verification.py` checks the correction reservations separately under the write lock.

### SB-03 Charge every authorized send without reopening completed work

`tests/test_revision_admission.py`, `tests/test_streaming_revision.py`, `tests/test_native_revision.py` and `tests/test_verification_retry.py` covered first-output and unfinished-stream timeouts, a second failed attempt, missing usage, linked budgets, time, cooldown, binding, lost lease and authority changes. The live Worker can replace one qualifying timed-out request. Recovery cannot silently reopen a spent revision. Other members cannot gain a retry or read the task through this path.

## Describe the usable stage allowance at the request tail

### SB-04 Update remaining steps as the phase changes

The controlled provider captured labeled collection, final summary, initial grading, revision and recheck decisions. The last user message changed while system messages and tool history remained stable. The retry had one logical step with a refreshed balance. The resumed grade started with a fresh step allowance and existing charges. See `src/agentos/context_budget.py`, `src/agentos/grading_context.py` and `tests/test_main_context_guidance.py`.

### SB-05 Communicate a verdict-only decision

`tests/test_context_guidance.py` applied context and shared input pressure. The previous notice still advertised three steps despite closing inspection. The corrected notice shows one. Only GraderResponse was offered. A further file call did not execute. The ninth-request refusal in `tests/test_grader_budget.py` reported nine of nine spent requests.

## Deliver available work and report the cause of a limit

### SB-06 Keep an existing draft when a later stage cannot finish

`tests/test_native_revision.py` exhausted input before each automatic verification phase separately. All three delivered the original eight with an unverified status and the relevant phase. The private correction stayed out of the thread. `tests/test_context_guidance.py` and `tests/test_evidence_overflow.py` checked context, protected input and file capacity. The 32,000-token window and 2,048-token output reservation are shown separately.

### SB-07 Deliver safe partial work or a complete failure explanation

`tests/test_stage_limit_delivery.py` covered HTTP failure after a collection ceiling, an interrupted summary, output truncation, completed child results, receipt references, an empty result, membership and access loss, and checkpoint safety. The publication lock in `src/agentos/store.py` protects the decision. Public text, bounded summaries and receipt references precede the terminal code in authorized cases. Raw tool bodies, internal JSON, child planning and private reasoning were excluded. The UI cases in `tests/acceptance_ui.py` verified bilingual thread and execution log rendering, zero values, historical entries, narrow layout and retry compatibility in an isolated browser.

## Repository checks

- `openspec validate separate-native-stage-budgets --strict`, `git diff --check`, `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/` and `uv build` passed. The type check covered 51 files. The package built as a wheel and a source distribution.
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` reported 1,175 passed in 169.24 seconds with 94% total coverage. The shell wrapper tried to assign the reserved zsh variable `status` after pytest exited. The pytest summary and coverage were checked directly in the completed log.
- The casebook's separate Chromium selection passed all 14 cases. JavaScript syntax and the asset query hashes matched. The running API returned the updated page and both matching scripts.
- The isolated API and Worker on a fresh SQLite database used loopback port 62397. `uv run python tests/acceptance.py http://127.0.0.1:62397` completed one READY answer with a real glm-5.4 receipt for 4,484 input and 16 output tokens. This smoke task required zero tools. Real MCP reads were checked separately in the benchmark below.

## Live comparison

Five idle native Workers restarted in sequence. Each produced a fresh heartbeat. The API stayed online. The ongoing Code Assistant configuration was unchanged. Only the fresh benchmark task was pinned to the workspace DeepSeek Flash connection at revision 11 with Max effort, a 128,000-token context and a 5,000,000-input-token allowance. Code Assistant version 31 and banking-code-review version 3 matched the prior task. The input, verification criteria, base and head matched. No PR comments were posted.

| Stage | Requests | Seconds | Input tokens | Output tokens |
| --- | ---: | ---: | ---: | ---: |
| Main task | 27 of 64 | 213.67 | 1,171,769 | 43,859 |
| Initial grade | 10 of 13 | 60.03 | 178,734 | 14,219 |
| Revision | 1 | 54.85 | 16,530 | 13,961 |
| Recheck | 13 of 13 | 188.20 | 372,015 | 45,278 |
| Total including queue | 51 | 517.1 | 1,739,048 | 117,317 |

The fresh run `4bf37789c2fb43098d6562a52cdd78d4` in thread `d610fe84cb9d41f1b3123e316ba5c421` started at 16:43:47 and ended at 16:52:24 in Asia/Shanghai. All 51 receipts identified deepseek-flash. The 27 main requests recorded Max effort. Grading and revision receipts have no explicit effort field. Reported cached input was 1,372,416. The cumulative charge was 34.78% of the run allowance. All eleven remote calls were read-only and successful, with three PR reads and eight file reads. One internal saved-result query failed and the next succeeded. The recheck corrected one invalid tool request within its own allowance. The final request was verdict-only and took 129.55 seconds.

The previous run `af3168ae69114d289b05d5d661542dcc` stopped after 32 main requests and 11 grading requests at 288.4 seconds. The previous revision check applied a 36-request ceiling and returned `verification_budget` despite 3,283,209 input tokens remaining. The new run admitted revision after 37 combined requests. The controlled case retained the old 36-turn configuration to distinguish the admission fix from the new default. The new run completed both additional stages, so total duration is not a like-for-like speed comparison.

**Delivery outcome** The initial assessment flagged a missing task requirement and incomplete plan. The second assessment passed the plan and failed Evidence as unsupported and Task as unconfirmed. All eleven receipts were checked. Receipt delivery alone cannot establish support for every claim. The rubric exhausted its single correction and returned `max_iterations_reached` with an actual negative verdict. The task completed with `unverified` and `incomplete_evidence`. The thread API showed the 4,565-character original report with seven findings and no retry action. The correction remained private.

## Assessment

**Verification passed for this implementation.** No critical, warning or suggestion items remain against the scoped requirements. The negative benchmark verdict is an observed model outcome. It is not an independent evaluation of the accuracy of the PR findings.

The controlled Worker and browser fixtures exercised the specified limit, recovery, translation and revocation scenarios. These conditions were not induced in the live workspace. The manual paths were covered by their automated counterparts without repeating every UI click against the live workspace. The fresh benchmark verified the approved runtime and real MCP receipts. The change remains active pending owner testing.

## Archive verification on 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | 6/6 tasks, 3 requirements and 7 scenarios reviewed. OpenSpec strict validation passed. |
| Correctness | Pass | SB-01 through SB-07 reviewed against the current code, controlled regressions and applicable prior records. |
| Coherence | Pass | Separate request counters preserve cumulative input accounting and the latest authorized deliverable. |

Implementation inspected in `src/agentos/batch_budget.py`, `src/agentos/evidence_harness.py`, `src/agentos/answer_verification.py`. Regression coverage includes `tests/test_stage_limit_delivery.py`, `tests/test_grader_budget.py`, `tests/test_revision_admission.py`.

At revision `153dcb3`, locked dependency sync, Ruff, strict mypy and package build passed. The complete suite passed 1,240 tests with 94% coverage. All 121 cases in `tests/acceptance_ui.py` passed. Isolated `tests/acceptance.py` ran on port 62527 with a fresh API, Worker and database. One real glm-5.4 receipt recorded 4,484 input tokens, 3 output tokens and zero tool calls.

The manual casebook was checked against the current implementation. The checks above were automated. The original manual journeys were not individually repeated during this pass. Earlier measurements remain historical. No blocking implementation findings for archive. This decision does not authorize production promotion.
