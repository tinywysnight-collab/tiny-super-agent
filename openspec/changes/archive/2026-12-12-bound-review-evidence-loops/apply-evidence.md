# Apply evidence

## Earlier provider-specific prototype (historical)

The scripted Worker cases in `tests/test_review_harness.py` exercise overlapping aliases, clipped and out-of-range reads, a mixed batch with repeated and new lines, a stalled search, one tool-free summary, natural completion and a rate-limited summary. The recovery tests interrupt a live Worker at a request boundary, expire its lease and run a replacement. The replacement restores the streak on the same head and grant. A different head or credential revision starts fresh. English and Simplified Chinese cases retain the failed CI receipt and publish a code finding with the gap. A denied publication remains failed.

## Matched local review

On 2026-12-10 an isolated API and Worker used local Qwen, a synthetic GitHub MCP endpoint and the same PR head and prompt. The first task had no selected Skill. The second used a test review Skill.

| Skill | Model responses | Input tokens | Output tokens | Seconds | Remote PR calls | File reads | Skill reads | Forced summaries |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Off | 4 | 15365 | 1213 | 16.88 | 2 | 2 | 0 | 0 |
| On | 3 | 11454 | 803 | 11.83 | 2 | 0 | 1 | 0 |

Both tasks completed and cited the changed file. The clean workspace acceptance also produced a real model receipt. These runs establish end-to-end compatibility. The deterministic regression exercises the forced-summary threshold. Neither measurement predicts production MiniMax or GLM token usage.

The full backend run passed 313 cases at 90% coverage, and the expanded harness file passed all nine focused cases including credential revision isolation. The full browser suite passed 61 cases. Dependency sync, Ruff, strict mypy, package build and strict spec validation passed.

## Experimental run budget and patch windows

The scripted Worker initially executed the crossing tool proposal, and a metadata-only lookup triggered an early prototype of the budget. The final regressions cover both cases. A changed-file receipt exposes an initial patch window and offsets for two distinct files; one model response requests both windows. Ordinary chat, a PR metadata lookup and a non-GitHub tool with the same name do not activate the adapter policy. Expanded patch text is confined to the current result, and checkpoint replay retains its compact handle.

The budget fixture adds reported inputs of 2,999,999 and 1. The first call executes, the second proposal is suppressed, and one tool-free summary is allowed. A fresh run in the same thread can collect evidence. A rate-limited summary preserves the actual HTTP 429; an interrupted summary cannot be claimed a second time. A bilingual browser regression verifies the visible stop reason, count, threshold and failure.

The backend suite passed 321 cases (89% coverage), alongside the targeted Chrome case, strict mypy, Ruff, package build and strict change validation. User acceptance on the original private PR remains pending. Use the same head, model, Skill and prompt for that comparison; synthetic receipts exercise the limit without spending the real token budget.

In the final isolated Qwen smoke test, both synthetic PR reviews completed in four model responses. With the fixture Skill off: 15,458 input tokens, 1,039 output tokens, 12.67 s. With it on: 15,917 input tokens, 1,376 output tokens, 16.20 s; the Worker recorded one Skill read. Neither small run reached the budget.

## Portable Worker slice for review

The Worker now installs the evidence harness for every Agent version. The red regression for an ordinary document tool with no Skill reached the input boundary and dispatched another tool. After the change, the crossing proposal is suppressed and the Worker reserves one tool-free summary. The controlled Worker regressions also cover a final answer at the boundary, recovery after summary reservation, summary failure, a two-turn correction, overlap within one snapshot, a fresh run opening older evidence, and a missing-usage run that reaches its finite turn limit. The initial experimental turn ceiling is 64 collection responses. A test lowers it to three to make the boundary observable without a long run.

The catalog exposes the provider's own input schema and instructions. The execution path passes through provider arguments and results. Directory injection, the mandatory PR head lookup, source-file memoization keyed to GitHub and the special CI label are removed. The existing GitHub tracking, authorization, publication and reconciliation paths remain separate product capabilities. An ordinary authorized tool failure is persisted and delivered to the model; the thread references unresolved calls by tool and receipt. A provider-declared read-only operation can report an unavailable source while retaining the denial. A denied write keeps its failure.

Large tool results are saved independently of the tool name. Model-visible saved files are read-only. A provider result is kept in the tool receipt; presentation can expose a line-oriented document or JSON view. Inline results have no saved handle. The preview gives the total line count and next offset. A read-back regression retrieves 180 lines in one call, exceeding the inline eviction threshold.

### Isolated live acceptance

A fresh API and Worker used local Qwen4-35B-A3B-oQ4e-mtp, an empty SQLite workspace and a synthetic handbook. The expected opening time was 09:25. Neither Agent selected a Skill. The real model receipts and terminal reply were inspected for both tasks.

| Agent inputs | Outcome | Model responses | Reported input | Reported output | Elapsed |
| --- | --- | ---: | ---: | ---: | ---: |
| User-provided passage, zero MCP tools | Correct answer, zero tool calls | 1 | 3,118 | 62 | 1.01 s |
| Document MCP, answer at line 330 of a 400-line document | Correct answer, one remote read and one local search | 3 | 10,239 | 165 | 3.14 s |

The final backend suite passed 333 tests at 91% coverage. Locked dependency sync, Ruff, strict mypy, package build and strict change validation passed. The clean-workspace acceptance and the bilingual execution-log browser regression passed. These small live tasks establish that the harness runs without a review Skill or GitHub. Measuring review quality and token savings requires the pinned baseline and candidate in task 10.1.

### Remaining scope at the earlier Apply checkpoint

- Opaque receipts keep distinct snapshot handles, even when text and request arguments match. Overlaps within a handle are measured. Tasks 1.1 and 1.3 remain open for verified shared coordinates across independently returned handles; historical prototype alias results above do not qualify.
- The turn ceiling is active without usage receipts. Live freshness, signature repetition tiers, cycle detection, history compaction, model retries and fallback, concurrency and the other unchecked tasks remain open. This is an Apply checkpoint for code review.

### Review follow-up, HAR-36 through HAR-39

Before the fixes, the five scripted regression variants failed. The ticket receipt lost its unknown outcome, the two comment page sequences exceeded the expected bounds, ordinary delegation received document-specific instructions and forced translation received review-specific instructions.

| Case | Reproduction and observed result |
| --- | --- |
| HAR-36 | A synthetic ticket service accepted one write and dropped the response. The failed receipt recorded `tool_outcome_unknown`. A replacement Worker processing the same fields in a different order sent no second ticket. An explicitly read-only failure and a rejected write each allowed another call. |
| HAR-37 | A repeated full page stopped after two reads. Distinct full pages stopped after ten. A later pass found the original marker on an authorized page and confirmed the comment. Both ledgers counted one post. |
| HAR-38 | A no-Skill parent received two delegated results from synthetic inventory and shipping tools. Its recorded final answer was the requested single sentence, with both facts. |
| HAR-39 | A translation reached the input budget while proposing a tool. One tool-free request returned JSON, the final message parsed unchanged, and the preceding message recorded the stop reason. |

A separate isolated API and Worker ran Qwen4-35B-A3B-oQ4e-mtp with no Skill. The handbook question completed from supplied text in one response (3,118 reported input tokens). The same question against a non-GitHub document MCP completed in four responses (14,234 reported input tokens) with one remote read, one search and one local read. The lost acknowledgement and repeated pages above use controlled providers. These checks cover this follow-up and do not measure cost on the user's PR.

Final checks passed: 339 backend tests, 91% coverage, the bilingual execution-log browser regression, locked dependency sync, Ruff, strict mypy, the package build and strict OpenSpec change validation.

## General Worker acceptance on 2026-12-10

This run used the shared Python Worker. The coverage ledger, retry classifier, transcript compactor, dispatch-key generator and child scheduler are independent of the Agent name, enabled Skill and MCP vendor. The optional PR tracking and approved publication adapters retain their product-specific responsibilities.

| Cases | Evidence exercised in this checkout |
| --- | --- |
| HAR-01–04, 07–09, 11–12, 14–15 | Scripted Worker and snapshot tests cover overlap, recovery, immutable aliases, unknown source isolation, budget crossing, the single reserved synthesis, summary failures, the delivered window and repeated searches. |
| HAR-06, 10, 13, 16 | Portable reader and no-MCP tests retain available evidence, record unavailable reads and continue to the requested answer. The baseline General Agent also completed the clean-workspace browser acceptance on the local Qwen service. |
| HAR-17, 23, 32 | Four independent reads overlap under one model turn. Receipts stay in declaration order even with a failing second read. A stored external document followed by a proposed ungranted publication shows the original receipt, trust label, calling model, Agent version and rejection after reopening the store. |
| HAR-18–20, 27, 33–34 | Scripted providers exercise transport faults, timeouts, quota exhaustion, retry jitter, Retry-After, bounded attempts and configured fallback. Compacted history is accessible through a transcript reference after Worker replacement. The budget uses a byte-based token estimate and preserves the latest complete interaction. |
| HAR-21–22, 28–30 | Generic snapshot and run-bound cases exercise mutable polling, repeated immutable calls, nonproductive multi-tool cycles, independent tool ceilings, a warning on an ordinary request and one summary under competing limits. |
| HAR-24, 31, 36–37 | MCP and wheel dispatch tests recover a confirmed effect and fence an ambiguous one. Replaced Workers do not resubmit. The publication adapter matches its durable marker, bounded by repeated-page and total-page checks. |
| HAR-25, 35 | A parent schedules four briefs with a two-child concurrency limit. The replacement path loads accepted summaries and receipt references. The parent can fetch a specific bounded excerpt and still complete when another child fails. |
| HAR-38–39 | A general parent returns the requested inventory sentence. A bounded translation remains parseable JSON; the operational stop is a separate message. |

### HAR-05 live Skill comparison

A fresh API and Worker used Qwen4-35B-A3B-oQ4e-mtp, an independent SQLite database and a loopback MCP source that explicitly declares its inspection tool read-only. Both terminals identified the addition-for-multiplication change in the same file. The measurements are individual observations on the synthetic fixture.

| Skill | Status | Model responses | Input tokens | Output tokens | Elapsed | Skill reads |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Off | Completed | 4 | 15,806 | 1,664 | 20.48 s | 0 |
| On | Completed | 2 | 7,627 | 1,028 | 12.52 s | 1 |

An initial smoke with an older fixture lacking the read-only annotation ended unsuccessfully after four model responses; that script did not retain the exception detail. Only the declared read-only fixture above establishes this acceptance result.

### Final comparison and checks

The [matched evaluation](evidence/HAR-26.md) links baseline and candidate replies, per-call receipts and the earlier failed samples. On the final local Qwen comparison the PR used 16,110 input tokens (baseline 14,491); the 400-line document used 56,562 (baseline 13,936). The candidate reached the end of both tasks. Its final document ledger covers all 400 lines. This pair does not demonstrate a reduction in input tokens. The original production PR was not replayed.

The integrated backend suite passed 381 tests with 91% coverage. The post-adjustment run covering the actual read headers, document wrapper, child evidence and model configurations passed 33 tests. Locked dependency sync, Ruff, strict mypy, source and wheel builds, and strict OpenSpec validation passed. The browser suite passed 72 tests; UI-specific evidence is recorded separately in the UI change.
