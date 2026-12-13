# Design

## Context

Run b0dfc782018d43b09f090d51defeb168 repeated already delivered windows in three batches, then reserved synthesis at 19 of 36 turns. The evaluator reported invalid_search. Its two physical requests had the same tool choices. A verified earlier change documented the former behavior. This delta supersedes that behavior for native runs.

## Goals / Non-Goals

Keep the current reviewer in control of interpretation. Use the installed Deep Agents graph, TodoListMiddleware, existing files, RubricMiddleware and scoped receipt search. Keep the current caps and the legacy path. No new evaluator, search index, decision service, provider retry, or request for private reasoning.

## Decisions

- Use the existing persisted coverage streak. Remind at two. At three, invite the reviewer to finish, change approach or identify a specific claim and contrary check in its current plan or notes and use one further evidence batch. A model may finish normally even after that check. If it asks for still more tools without progress, suppress dispatch and use the existing one-shot reservation. New evidence resets the streak. Non-evidence turns cannot buy renewed coverage. Independent hard guards remain in force.
- Use the public grader_middleware hook. Narrow the nested model request to the existing local search for mandatory retrieval. Allow optional search or direct grading on inline evidence. After search expose only the original structured verdict. Request one tool call at a time. Each correction recheck uses fresh search state. Keep raw response checks for providers ignoring tool constraints, exact delivery checks, validation, authorizations, snapshots and two metered requests per evaluation.
- Give the model exact answer section IDs and require neutral literal terms. Every requested term must match. Skip a futile verdict request after incomplete retrieval. Record delivery only on a successful provider exchange. Preserve numeric diagnostics and classify rejected calls without recording payloads. Never count an incomplete search as support.

## Risks / Trade-offs

A deliberate recheck may cost a model turn. Restrict the extra evidence work and rely on the existing lease, deadline, cycle and budget controls. A nonconforming provider may still yield an unverified answer. Verify tool choices on the wire and test failures with deterministic providers.
