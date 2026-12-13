# Verification report for improve-harness-answer-verification

Verified on 2026-12-12 in disposable workspaces. The deployment default and existing workspace processes remain unchanged.

## Implementation and scenario coverage

| Cases | Evidence | Result |
| --- | --- | --- |
| AV-01, AV-02, AV-06 | `src/agentos/answer_verification.py:245-326`, `src/agentos/verification_search.py:20-106`, `tests/test_large_answer_verification.py`, `tests/test_replacement_rule.py` | Passed with controlled sources. Both passages reached the grader. Incomplete searches, oversized transcripts and clipping could not establish a pass. Multiple reports and multi-section answers retained their markers. |
| AV-03, AV-04, AV-05 | `src/agentos/answer_verification.py:82-242` and `:354-456`, `tests/test_answer_verification.py`, `tests/test_native_verifier_boundaries.py`, `tests/test_shared_evidence.py` | Passed. Missing evidence blocked a pass. Tests exercised failed reads, changed grants, unknown effects, hidden retries, restricted observation windows, original answers and lease replacement. |
| AV-07 | `src/agentos/answer_verification.py:459-674`, `src/agentos/deep_execution.py:167-176` and `:218-241`, `tests/test_native_revision.py` | Passed. The installed middleware requested a revision, supplied its feedback and retained the original criterion names for iteration 1. Only a passed correction replaced the rejected message on the next turn. |
| AV-08 | `src/agentos/evidence_harness.py:111-118`, `src/agentos/deep_execution.py:634-639`, `src/agentos/answer_verification.py:339-351`, `tests/test_native_revision.py` | Passed. Pending and in-progress items triggered a separate Plan check. A completed plan and an unrelated next turn had no extra request. An oversized plan remained unverified. |
| AV-09 | `src/agentos/answer_verification.py:367-414` and `:514-674`, `src/agentos/store.py:824-833`, `tests/test_delegation_budget.py`, `tests/test_review_workflow.py`, `tests/test_native_revision.py` | Passed. Direct workflow dispatch pins a shared budget. A reserved revision could not repeat. A committed correction survived replacement. Changed evidence, a rejected recheck, a tool attempt in the correction and exhausted limits could not publish an unchecked correction. |
| AV-10 | `src/agentos/api.py:81-101` and `:287-299`, `src/agentos/store.py:197-212` and `:619-645`, `src/agentos/review_workflow.py:96-120`, `src/agentos/static/workflows.js:1-79`, `tests/test_task_criteria.py`, `tests/acceptance_ui.py:2537` | Passed in the API, controlled Worker and browser. Criteria survived clarification, language changes and retries. A resumed verifier saw the reply, each node saw only its own instructions, and conflicting retries, oversized input and outside access were rejected. |
| AV-11 | `src/agentos/answer_verification.py:133-231` and `:416-512`, `tests/test_counterevidence_search.py`, `tests/test_review_workflow.py:191-250`, `tests/test_native_revision.py` | Passed with controlled MCP responses. Optional inline search and mandatory large-source search used only scoped receipts. A malformed search paired with a favorable verdict on either request could not pass. The verifier received public reports without private reviewer observations. |

## Checks and independent observations

- Reproduced missing checks, dropped clarifications, plan carryover, changed frozen names and malformed search acceptance before the corresponding fixes. The original replacement-rule probe also exposed an incompatible helper signature. Restored its one-pass default and reran the full suite.
- `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/` and `uv build` passed. The wheel contained the same runtime modules, schema and UI as the checkout. The README workflow request validated against the API model.
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` passed 692 tests with 92% overall coverage. The verification module reached 92% and local search reached 100%.
- `uv run pytest tests/acceptance_ui.py -q -k 'review_workflow or adjust_reviewers or static_urls or thread_verification_limits or thread_live_progress or thread_reconciles_concurrent or refined_controls_and_activity'` passed 12 browser tests. The remaining 71 cases in that file were outside this focused run.
- A separate API and Worker used the native flag, an ephemeral loopback port and a fresh database. `uv run python tests/acceptance.py` passed with a real GLM-5.4 receipt of 4,389 input and 3 output tokens. This baseline makes no business tool call.
- The first real arithmetic probe returned the correct sum but omitted the required proof. The four-label rubric accepted it. After adding an independent Task criterion the same prompt produced generation, evaluation, revision and re-evaluation, with four GLM-5.4 receipts totaling 7,970 input and 1,710 output tokens. The delivered JSON was `{"sum":10,"proof":"7+3=10"}`. A deterministic fixture separately rejects missing and renamed criteria.
- In an isolated workflow, one reviewer and one verifier used the existing version 3 review skill against a synthetic addition patch at revision `demo2`. A first probe with a 75-second client timeout produced two visible verification timeouts. The normal 150-second Worker timeout was used on the next run. The reviewer had two grading requests with one intervening revision. The verifier passed after one grading request. Both read the skill through `read_file`. The tool ledger also contained two `glob` calls and one `grep`. All five completed. Nine GLM-5.4 model receipts across both roles reported 33,833 input and 34,686 output tokens. These totals cover all agent and verification work, including the correction. Both reports identified the subtraction defect and the required assertion. The final report correctly limited the numeric issue to a nonzero second operand.
- `openspec validate improve-harness-answer-verification --strict` and `git diff --check` passed. Eleven unique manual cases cover the eleven scenarios. File references, case identifiers and the published copy were checked.

## Scope and follow-up

The deterministic tests used the installed middleware, temporary databases, controlled model responses and simulated MCP reads. The browser tests covered the form, localization, retry behavior, diagram and activity views. The source, failure, authorization and lease races in AV-01 through AV-11 were exercised through the isolated fixtures. Manual clicking through every failure permutation, production credentials, remote PR reads and real external writes were excluded. The real workflow used one reviewer. Multiple slots and recovery were checked with controlled Workers. The casebook remains available for owner testing.

The original arithmetic result demonstrates a possible false pass. The first corrected reviewer also overstated the impact as affecting every caller, despite identifying the nonzero operand condition. Verification can still miss overstatements. These probes establish the integration and recovery behavior. They do not measure PR review precision, recall or the incremental value of a hypothesis tracker.

Defer custom hypothesis storage. For a later evaluation use matched PR revisions, fixed source receipts and an independently adjudicated finding list. Compare support, missed counterexamples, open items lost across compaction, revision outcomes and token use. Reconsider structured tracking if the same unresolved claims disappear after compaction despite the native plan and feedback loop.

## Assessment

| Dimension | Status |
| --- | --- |
| Completeness | 9 of 9 tasks and 3 added requirements covered |
| Correctness | 11 of 11 scenarios covered by the mapped tests, plus the live probes above |
| Coherence | Installed middleware, constrained access, shared budget and lease-aware delivery retained |

No critical issue surfaced in the checks performed. Manual owner acceptance is pending. Keep this change active until the owner requests archive.

## Archive verification on 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | 9/9 tasks, 3 requirements and 11 scenarios reviewed. OpenSpec strict validation passed. |
| Correctness | Pass | AV-01 through AV-11 reviewed against the current code, controlled regressions and applicable prior records. |
| Coherence | Pass | The native rubric and its bounded revision remain active. File tools and the inline command supersede the original search and writable criteria interfaces. |

Implementation inspected in `src/agentos/answer_verification.py`. Regression coverage includes `tests/test_answer_verification.py`, `tests/test_native_revision.py`, `tests/test_task_criteria.py`.

At revision `153dcb3`, locked dependency sync, Ruff, strict mypy and package build passed. The complete suite passed 1,240 tests with 94% coverage. All 121 cases in `tests/acceptance_ui.py` passed. Isolated `tests/acceptance.py` ran on port 62527 with a fresh API, Worker and database. One real glm-5.4 receipt recorded 4,484 input tokens, 3 output tokens and zero tool calls.

The manual casebook was checked against the current implementation. The checks above were automated. The original manual journeys were not individually repeated during this pass. Earlier measurements remain historical. No blocking implementation findings for archive. This decision does not authorize production promotion.
