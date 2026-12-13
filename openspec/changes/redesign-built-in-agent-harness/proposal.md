# Proposal

[Architecture](design.md#architecture) · [Run flow](design.md#run-flow) · [Parallel work](design.md#parallel-work) · [Recovery](design.md#recovery) · [Verification policy](design.md#verification-policy) · [Requirements](specs/task-conversations/spec.md) · [Manual cases](testcases.md)

**The model chooses whether and when to delegate. The platform enforces permissions and concurrency limits.** The model can answer directly, work sequentially or split independent work after reading initial results. Reasoning effort may influence the model's choice when supported. No effort level forces a plan, triggers delegation or sets the number of children. Actual parallelism depends on eligible work, configured limits and available capacity.

## Why

The built-in Agent already runs on LangChain Deep Agents, yet the Worker replaces the framework summarizer and makes overlapping context decisions in several places. A December 12 replay completed faster but missed counterevidence in a returned document. We need a native Deep Agents baseline and a quality check before treating either speed or extra custom logic as an improvement.

## What Changes

- Remove the per-Agent history fraction from both editor languages, the Agent API and SQLite. Use the active model profile and Deep Agents defaults for the candidate's automatic summarization. Retain the effective context window, fallback selection and final request safety checks. Existing custom fractions are retired on upgrade.

- Run the locked Deep Agents factory without platform middleware first. Reuse the shipped filesystem, tool-call repair, planning, selected Skills, subagent and history features in the candidate. Delete custom substitutes wherever supported settings meet the contract. A retained extension needs a failing control, a narrow responsibility and a passing regression.
- Keep BH-01 through BH-12 as the product tests. Use BH-13 through BH-16 to check the framework integration and release comparisons. BH-17 covers migration of existing Agent settings and automatic history limits. The first experimental build remains historical evidence.

- Keep LangChain's Python Deep Agents SDK and its existing model loop. Prefer the framework's virtual filesystem, context management and in-process subagents. Use supported configuration and middleware first. Require a demonstrated product gap and a regression case for each retained override.
- Leave planning and delegation optional. Recover native overlap for independent, read-only local children while preserving ordered writes and the separate platform queues for isolated contexts and configured Agents. Verify actual overlap with a controlled pair. A concurrency setting alone is insufficient.
- Use framework events for live progress and middleware hooks for call boundaries. Correlate both with durable receipts so one operation appears once and provider usage is counted once.
- Keep Super Agent responsible for Conductor routing, Worker leases, authorized model connections, uploaded Skill releases, MCP catalog and execution, permissions, metering, recovery and visibility in the existing thread.
- Replace the unconditional suppression of native history summarization with one configured context policy per execution. Honor the actual model window and retain access to original sources, recent exchanges and open questions.
- Reuse framework state, files and accepted receipts for working context. Keep the generic loop independent of repositories, domains, providers and optional Skills.
- Check each deliverable against observed outcomes. Require a bounded, read-only Deep Agents evaluation before presenting any high-risk answer as verified. Use trusted policy and actual actions to determine risk, independent of reasoning effort. Keep approval checks separate. Ordinary answers retain the fast path.
- Run verification in the background before publication. Add no composer control or routine success badge. Show only material gaps, contradictions or an incomplete required check alongside the answer. Keep detailed reasons, references and metered attempts in the existing execution log.
- Compare the frozen Worker and candidate on matched tasks. Require reproduction of past failures with known answers, including evidence outside the default grader transcript. Block promotion when a critical claim is unsupported, even if the grader passes it or the run is faster.

## Acceptance anchors

Two overlapping calls with the same tool name keep distinct results and each receipt counts once. A source passage remains retrievable after compaction. A replacement Worker resumes the same thread without duplicating a completed action. See BH-03, BH-05, BH-06 and BH-10 for the controlled checks.

BH-08 and BH-09 test correctness independently of automated grading. BH-11 covers mandatory evaluation and its failure modes. BH-12 replays past failures before any change to operational defaults. A passing test suite alone does not establish production readiness.

## Capabilities

### New Capabilities

None. The work changes execution inside existing conversations.

### Modified Capabilities

- `task-conversations` — allow native context management, preserve evidence across compaction, verify high-risk deliverables, report material exceptions and require matched release evidence.
- `agent-configuration` — define how effective child capabilities determine parallel eligibility without broadening existing grants or adding an editor switch.

## Impact

The work affects built-in graph assembly, history and model adapters, tool receipts, execution logs, the Agent editor and the version policy table. Existing Agent versions, model selections and fallback connections survive the upgrade. Clients still sending `history_budget_fraction` receive HTTP 422 and must reload the editor or omit the field. Keep a private pre-upgrade database snapshot for rollback. No separate Agent loop, custom memory service, third-party harness SDK, plugin registration or new settings page is included. External harnesses are deferred.
