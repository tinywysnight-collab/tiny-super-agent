# Design

## Context

The installed Deep Agents rubric clips transcript messages above 4,000 characters and keeps a bounded message tail. The existing verifier protects short answers from this behavior by splitting complete sources. It currently stops before grading large receipts. See [proposal](proposal.md) and [contract](specs/task-conversations/spec.md).

## Goals / Non-Goals

Use the same native rubric, trusted risk triggers, exact answer, receipt scope, deadline and two physical attempts. Keep the task separate from its evaluator. High-risk checks never rewrite an answer. Read-only feedback uses separate scope and the same admission controls.

## Decisions

1. Keep the existing inline path when the transcript and estimated model window fit. For larger evidence, retain a bounded snapshot of complete original receipts in the Worker. The judge receives the request, numbered answer sections and any accepted child reports. A child report is context and cannot substitute for the underlying source. Pack adjacent report fragments and numbered sections within the native limits of 30 messages and 4,000 characters per message. Preserve the complete text and all section identifiers. Fail closed if even this view cannot fit.
2. Expose one local search tool through the native rubric. The first request asks for one batch of literal topic searches keyed to answer sections. Search every accepted source for each term to surface later corrections alongside supporting observations. Return bounded excerpts with receipt IDs and offsets. No arbitrary file paths, regular expressions, credentials, tool calls to the outside world or searches across unrelated conversations.
3. Require coverage of all answer sections and a complete set of matches for every submitted term. The grader judges material support and contradictions. On oversized sources a direct pass without retrieval, a malformed batch, incomplete matches or an unconfirmed action cannot produce a pass. A failed known read can coexist with a contradiction check. Even favorable grading leaves that gap visible.
4. Recheck authorization, snapshot identity, lease, deadline and remaining budget at the existing physical transport boundary. A second request delivers the evidence to the same grader. Count internal retries toward the same cap. Record numeric receipt references for delivered matches without excerpts or query text. Change the policy revision to invalidate stale verdicts.

5. For isolated sibling references from `improve-harness-context-efficiency`, reuse only accepted windows after the normal replay grant checks. Keep the original receipt ID and collapse overlapping windows. A listing contributes no source. A partial view can reveal a contradiction but cannot establish an overall pass.

## Offline sizing check on 2026-12-12

The original sizing exercise retained the existing risk policy. A read-only replay of the two nine-run benchmark sets used the original request, completed business receipts, child reports and final answer in memory. Five runs had no completed answer. The other thirteen had no historical high-risk trigger. Forcing only the input preparation function at a 128,000-token profile gave these results.

| Preparation method | Fitting inputs out of 13 |
| --- | --- |
| Original inline transcript | 0 |
| Local source search with independent report fragments | 11 |
| Local source search with packed report fragments | 13 |

The two additional inputs contained five and six child reports. They now use 24 and 25 transcript messages. AV-06 retains synthetic versions of these shapes in `tests/test_large_answer_verification.py`. The check bypassed live grants, budget admission, tool execution and model scoring. It establishes transcript fit only. Correctness and actual provider cost still require a separate evaluation.

## Risks / Trade-offs

- A literal query can miss a differently worded contradiction. Ask for shared topic terms, require a native evidence and contradiction assessment and retain independent test keys. Passing means the grader found support in the checked passages. It cannot establish universal correctness.
- More than one search round, a very large answer, excessive hits or an oversized snapshot can exceed the budget. Preserve an unverified result. Bulk forwarding, unbounded local scanning and new external reads all exceed the intended scope.

## Migration Plan

Use the existing experimental harness flag in isolated workspaces. Initialize the additive task criteria table with the normal store initializer. Drain experimental work and revert the verifier code to roll back. Keep the native harness release decision separate.

## Native feedback and revision

- Keep Deep Agents as an installed dependency. Read the final TodoListMiddleware state only for a plan actually written on this task chain. Bound the plan text sent to the rubric. Open work requires an explicit accounting of any outstanding items. A check cannot complete a todo or claim the missing work occurred.
- Store normalized additional criteria with the task. Reuse them during recovery and clarification. Both workflow roles receive the same criteria in addition to their own checks. Give the verifier only accepted reports and its own receipts. Treat criteria, plans, reports, grader feedback and all source text as untrusted data. Preserve the four required labels. Append Task for extra criteria and Plan for unfinished work. Require a separate result for each and the same criterion names on the second pass. An oversized open plan stays unverified. Native todos are omitted from graph inputs, so reset them in the existing middleware at the start of a new root turn.
- Use RubricMiddleware with at most two evaluations on read-only review, criteria or unfinished-plan runs. Follow its native revision jump and feedback with a single metered tool-free model call. Reuse the returned iteration state for a fresh evaluation of the correction. For inline receipts allow an optional search. Keep AV-01 coverage mandatory on large inputs. Reuse authorized observations only.
- Use the existing frozen candidate and run events. Pin the workflow dispatch so the existing shared budget also covers parallel reviewers and the verifier. Record a request before each send, scope grading reservations by round and allow only one correction reservation across leases. A correction replaces the candidate only with a passing verdict under the same authorization. Repair message identity on checkpoint continuation. An interrupted or failed correction leaves the original answer and a warning. Trusted risk, incomplete inputs and forced finalization cannot trigger revision.
- Evaluate contradictory evidence, unaccounted plans and recovery in controlled fixtures. Revisit structured hypothesis tracking only if real review comparisons show repeated loss of unresolved claims after compaction.
