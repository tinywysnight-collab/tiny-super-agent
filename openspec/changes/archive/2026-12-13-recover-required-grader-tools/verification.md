# Verification Report for recover-required-grader-tools

Verified 2026-12-13 against the spec-driven change in the active workspace.

## Summary

| Dimension | Result |
| --- | --- |
| Completeness | 4 of 4 tasks complete. Both added requirements and all five scenarios map to the casebook. No removals or renames. |
| Correctness | 2 of 2 requirements covered. All five scenarios exercised using controlled providers, the installed grader, API, Worker or browser. |
| Coherence | The existing grader and metering boundary own the loop and the physical request count. Request admission, evidence rules and isolated correction remain intact. |

## Mapping and observed behavior

The casebook at `openspec/changes/archive/2026-12-13-recover-required-grader-tools/testcases.md` covers the following scenarios. The controlled HTTP run on port 59978 used a fresh workspace with a real API, Worker, browser and loopback MCP server. Its model responses and regional totals were synthetic. All 14 ordinary tasks completed with one external read each. Every simulated grading response reported 20 input and 5 output tokens. The log and receipt totals matched the provider counters.

### Recover a missing mandatory evidence call

- **RC-01 Recover a missing initial lookup** passed. The original search, retry and verdict used three requests and 75 grading tokens. A complete first attempt used two requests and 50 tokens. JSON and streamed omissions were tested. See `src/agentos/answer_verification.py:530-557,600-617`, `src/agentos/verification_search.py:122-188` and `tests/test_lookup_retry.py:25-56`.
- **RC-02 Recover a missing follow-up lookup** passed. Both omission positions with a complete partial repair used four requests and 100 grading tokens. The follow-up retry reused the first call and its exact result. A replacement term with no match ended after request three with no verdict. See `src/agentos/answer_verification.py:430-455,464-483` and `tests/test_lookup_retry.py:25-56,102-111`.
- **RC-03 Restrict recovery to an omitted call** passed. Mixed, malformed, refused, truncated, premature and all-missing cases each stopped after one grading request. Direct inline grading remained available. Invalid empty tool objects in JSON and streams could not trigger another request. The interrupted stream case ran in the deterministic suite. See `src/agentos/model_stream.py:113-171`, `src/agentos/answer_verification.py:496-581`, `tests/test_lookup_retry.py:70-100` and `tests/test_streaming_verification.py`.
- **RC-04 Guard the round limit across steps and replacement** passed. Consecutive omissions stopped after two attempts. Omissions in different steps of one round stopped after three. Deterministic tests covered revocation, deadline, cooldown, individual and shared input budgets, lost reservations, replacement and the separate recheck after one correction. A fresh round could retry once with no inherited evidence history. See `src/agentos/answer_verification.py:405-472,786-824` and `tests/test_lookup_retry_limits.py:30-122`.

### Explain mandatory evidence call outcomes

- **RC-05 Inspect the omission and the next attempt** passed. Chrome showed the missed follow-up and retry in English and Simplified Chinese after reload. Browser regression covered historical records and each response category. Assertions checked that discarded output, private markers, unknown tool names and arguments do not enter the new diagnostics. See `src/agentos/answer_verification.py:430-455,495-530`, `src/agentos/static/workspace.js:1152-1155`, `src/agentos/static/strings.js:137-145,553-561` and `tests/acceptance_ui.py:569-612`.

## Real provider observations

- The standard `uv run python tests/acceptance.py http://127.0.0.1:55779` passed with a fresh database on a free port. The real GLM-5.4 receipt recorded 4,441 input and 3 output tokens. This general conversation used zero tools.
- Separate disposable runs injected a normal stop without a tool call and used GLM-5.4 for subsequent model requests on synthetic daily-check evidence. A reminder in the system instruction alone and a separate named-tool experiment each ended with another omission. An exploratory reminder after the prior result produced a lookup, full matches and a verdict of conflicting evidence.
- With the final retry reminder scoped to the last message, the initial omission case returned a search call in 4.01 seconds. Both checks matched. The following live verdict took 11.21 seconds and reported conflicting evidence. In the follow-up case GLM returned the expected tool in 5.91 seconds, but its replacement term did not match. The run retained one of two checks and stayed unverified without sending a verdict. The new diagnostics distinguished both outcomes. Recovery restores a chance to search, with no guarantee of a match or a passing grade.
- The controlled HTTP cases and native tests establish the recovery contract. These provider probes used synthetic observations and cannot measure production success rates or validate the provider's substantive verdicts. No original task was replayed and the active API and Workers were left running unchanged.

## Quality checks

- Failing tests reproduced missing initial and follow-up calls, missing diagnostics, malformed empty payloads and incorrect placement of retry instructions before the fixes. All 26 focused tests passed.
- `uv sync --locked`, `uv run ruff check src/ tests/` and `uv run mypy --strict src/` passed. `uv build` produced both distributions. All six affected runtime files matched the built wheel byte for byte.
- `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` passed all 905 tests at 93% overall coverage. Answer verification reached 94%, evidence search 97% and model streaming 98%.
- `uv run pytest tests/acceptance_ui.py -q --tb=short` passed 96 tests after refreshing both asset hashes. Strict OpenSpec validation and scenario title checks passed.

## Assessment

All specified checks passed. No critical findings, warnings or suggestions remain. The lease and permission fault cases used deterministic tests instead of disrupting a running workspace. There was no live removal of a production credential, manual interruption of a production Worker or re-evaluation of the original pull request. Archive remains on hold for owner testing.

## Archive verification on 2026-12-13

| Dimension | Result | Evidence |
| --- | --- | --- |
| Completeness | Pass | 4/4 tasks, 2 requirements and 5 scenarios reviewed. OpenSpec strict validation passed. |
| Correctness | Pass | RC-01 through RC-05 reviewed against the current code, controlled regressions and applicable prior records. |
| Coherence | Pass | The original mandatory lookup is historical. A missing native action can now be corrected within the frozen allowance. |

Implementation inspected in `src/agentos/answer_verification.py`. Regression coverage includes `tests/test_lookup_retry.py`, `tests/test_lookup_retry_limits.py`, `tests/test_grader_call_recovery.py`.

At revision `153dcb3`, locked dependency sync, Ruff, strict mypy and package build passed. The complete suite passed 1,240 tests with 94% coverage. All 121 cases in `tests/acceptance_ui.py` passed. Isolated `tests/acceptance.py` ran on port 62527 with a fresh API, Worker and database. One real glm-5.4 receipt recorded 4,484 input tokens, 3 output tokens and zero tool calls.

The manual casebook was checked against the current implementation. The checks above were automated. The original manual journeys were not individually repeated during this pass. Earlier measurements remain historical. No blocking implementation findings for archive. This decision does not authorize production promotion.
