# Verification of delegate-to-workspace-agents

## Latest OpenSpec verification, 2026-12-09

**Passed.** Both blockers and both warnings from the previous review are closed.

| Dimension | Result |
| --- | --- |
| Completeness | 18 tracked tasks, four requirements across two deltas, and 20 scenarios mapped to the implementation and acceptance cases. |
| Correctness | Configuration, policy enforcement, independent child progress, shared replies, grounded results and usage attribution have regression coverage. The single-Worker GLM-5.4 flow passed in a fresh database. |
| Coherence | The Worker uses each Agent's bound model, tool grants and receipt history. Parent clarifications travel with their batch. Synthesis reads the checked finding by receipt ID and preserves the member's choice. |

- **B1.** With a complete README, a truncated excerpt and a README with real install steps, the production-graph tests deliberately supplied an invented child command. Both the child answer and the parent summary used the checked finding and actual source. An invalid extracted quote produced an explicit verification limit. After Worker replacement there was one extraction on the Reader model and one GitHub read. [Reader and parent regressions](../../../../tests/test_workspace_delegation_graph.py)
- **B2.** A member's single `pallets/flask` answer led to one authorized read and one parent response containing the Notes draft and the sourced README result. A separate run stopped at a further repository clarification, retried the reply and replaced the Worker. The resumed batch retained the previous weather receipt and the independently queued supplement. [Continuation regressions](../../../../tests/test_delegation_continuation.py)
- **W1.** The published message used the confirmed title `DEMO BRAVO` with the observed temperature when the parent model supplied a contradictory reading. A text-only assignment also retained a member's format choice. [Mixed-turn regressions](../../../../tests/test_mixed_delegation.py)
- **W2.** In Chrome with an isolated API, Worker and scripted model, DEL-04 produced a failed Weather business receipt and retained the successful GitHub result after refresh. In DEL-05 a teammate submitted the same answer twice with the same request ID. Both requests returned 200, the thread contained one accepted reply and one resumed run, and the other child's question ID stayed available after refresh. DEL-06 and DEL-07 passed in the same browser replay. [Step-by-step casebook](../../../../testcases/delegate-to-workspace-agents.md)

**Live acceptance.** GLM-5.4 requested delegation and a question together. The single Worker completed the GitHub assignment while Weather awaited a city. After replacement and refresh, the browser answered with the Simplified Chinese spelling of Shanghai from the original thread. The Reader and final summary both reported that the Flask README lacked installation steps and cited the recorded GitHub URL. The parent reported the Open-Meteo observation of **8.4 °C** in its single final answer. Eight model receipts reconciled across the three assignments and the workspace. [Live assertions](../../../../tests/acceptance_delegation.py)

Locked sync, Ruff, strict mypy and the source and wheel builds passed. The full backend suite passed **222 tests at 92% coverage**. All **25** Chrome regressions and the separate lost-response replay passed. All ten OpenSpec items passed strict validation before archival.

## Prior verification requiring follow-up, 2026-12-09

**Return to apply before archive.** The live single-Worker demonstration passed again. Independent controlled runs of the production Worker exposed two blocking failures and one further issue in the published synthesis. The manual acceptance guide has one coverage warning.

| Dimension | Result |
| --- | --- |
| Completeness | 13/13 tasks checked. All four requirements and 19 scenarios in the two deltas have an implementation mapping. The manual steps omit two specified conditions (W2). |
| Correctness | Configured-Agent selection and usage attribution passed. Tool-result grounding and task coordination each have a reproduced failure (B1, B2). |
| Coherence | Version binding, one-level delegation, queue leases, root membership and receipt attribution follow the design. Continuing a synthesis after another question and including the parent’s own contribution have gaps (B2, W1). |

### Blockers

1. **B1. A fabricated child installation command is published with a real README citation.** In a fresh SQLite workspace, the controlled GitHub tool returned a complete README describing Flask with no installation instructions. The child supplied an invented `pip install` command. The parent marked the task completed and published that command with the receipt’s canonical README URL. The renderer copies the child’s full answer when a GitHub receipt exists. Verify the claimed installation steps against the recorded text and preserve its read scope. Regress both a fabricated child command and a genuinely documented command, checking the final message. [Grounded summary](../../../../src/agentos/delegation_graph.py#L78) · [Tool evidence requirement](specs/agent-configuration/spec.md#L31)
2. **B2. A repository named in a parent clarification is requested twice, and the resumed answer can lose the child result.** A parent with GitHub access delegated the introduction to a Notes child and asked which repository to read. After the child completed, the user answered `pallets/flask`. The parent model received the answer and requested the correct repository. The authorization check still saw only the earlier history and asked for the repository again. Answering a second time led to a read, then a final “Done.” that omitted both the Notes introduction and the README finding. Include answers to this batch’s parent questions in its trusted repository context and retain the batch across a further synthesis interruption. Regress one question, one authorized read and one final answer with both results. [Synthesis lookup and history](../../../../src/agentos/store.py#L679) · [Repository check](../../../../src/agentos/readme.py#L301) · [Mixed-turn scenario](specs/task-conversations/spec.md#L12)

### Warnings

1. **W1. The parent can discard an explicitly requested part of its own answer.** While Weather handled its assignment the parent asked for the exact demo title. The user supplied `DEMO BRAVO` and the parent model included it with the correct 19 °C reading. The published message contained only the Weather section. Preserve parent-owned content in the final answer alongside grounded tool facts, and assert the chosen title and observed temperature in the mixed-question regression. [Synthesis instructions](../../../../src/agentos/deep_execution.py#L223) · [Summary assembly](../../../../src/agentos/delegation_graph.py#L75)
2. **W2. The manual cases miss two reproducible conditions.** DEL-04 returns a model HTTP 503 before the Weather tool executes. Add a case that produces a failed business-tool receipt and checks the successful sibling’s result. Add steps to leave two child questions pending and replay an answer to one, checking that it is recorded once and the other remains actionable. Both behaviors have automated coverage. [Manual cases](../../../../testcases/delegate-to-workspace-agents.md) · [Failed-tool regression](../../../../tests/test_workspace_delegation_graph.py#L119) · [Targeted replay](../../../../tests/test_delegation_views.py)

### Checks run

- **Real GLM-5.4 in Chrome.** The parent dispatched both configured Agents with one model tool call. Weather waited while GitHub finished the Flask README. After Worker replacement and a browser refresh, answering with the Simplified Chinese spelling of Shanghai from the parent produced one final reply reporting the absence of installation steps with the correct README source and the observed **8.7 °C**. Seven model receipts reconciled across assignments, parent and workspace. [Acceptance assertions](../../../../tests/acceptance_delegation.py)
- **Controlled Worker probes.** The three product findings above used temporary SQLite workspaces with scripted model responses and controlled tool results. They reproduce alternative model responses and clarification paths that the live run did not take.
- **Automated gates.** 215 backend tests passed with 91% coverage, 25 Chrome regressions passed and the separate lost-response acceptance passed. Locked dependency sync, Ruff, strict mypy, and both package builds passed. Strict OpenSpec validation passed for this change and all 10 current items.

## Previous OpenSpec verification, 2026-12-09

**Ready for archive.** Both blockers and the shared-card warning from the earlier review are resolved. This review covered the four requirements and 19 scenarios in the two deltas.

| Dimension | Verified |
| --- | --- |
| Completeness | All 13 tracked tasks have implementation and acceptance evidence, including the four follow-up tasks. |
| Correctness | The live single-Worker flow passed. Controlled production-graph runs exercised mixed model turns and contradicted evidence. Browser and store tests exercised membership, two-window updates and persisted replies. The earlier requirement-by-requirement mapping below also covers the inherited tool and usage scenarios. |
| Coherence | The runtime keeps Agent version grants, SQLite leases, checkpoints and existing question/reply IDs. Evidence stays on the executing run and the parent aggregates it once. Parent-owned clarification and child completion can arrive in either order. |

1. **Mixed dispatch and clarification.** A production-graph regression supplies both tools in one response. It covers an initially omitted Weather assignment, an already selected Weather assignment, a parent-owned question, direct authorized work, restart and a duplicate reply. A question assigned to a child is presented with its original options before that child's first model call. An invalid Agent ID still fails before dispatch. [Mixed-turn tests](../../../../tests/test_mixed_delegation.py) · [Dispatch](../../../../src/agentos/delegation_graph.py#L154) · [Persisted questions](../../../../src/agentos/delegation.py#L57)
2. **Evidence in the published synthesis.** With successful child work, a controlled parent returned only “Shanghai 28°C.” The published answer retained the Flask installation finding and URL, the observed 19°C and its time. Separate checks included a sourced statement of absence, truncated README evidence, a direct parent tool result alongside a delegated result, and a free-form synthesis by a parent of two ordinary text assistants. [Grounded synthesis](../../../../src/agentos/delegation_graph.py#L66) · [Production-graph regressions](../../../../tests/test_workspace_delegation_graph.py)
3. **Accepted answer on the parent card.** An invited member submitted an answer. The other account saw the actual author and text while the child was queued, including after refresh. The next question and later result stayed attached to that child. [Store projection](../../../../src/agentos/store.py#L1108) · [Chrome regression](../../../../tests/acceptance_ui.py)

**Fresh live evidence.** In an isolated workspace with GLM-5.4, the parent selected both specialists in one delegation call. The Weather child was already waiting when the GitHub child completed the Flask README. The browser refreshed the parent after replacing the Worker and submitted the Simplified Chinese spelling of Shanghai from its child card. One parent answer reported that the README omitted installation steps, cited its actual URL and reported Shanghai at 8.8 °C. The README finding and temperature were checked against the two business receipts. Seven GLM-5.4 model receipts reconciled with the thread and workspace totals. The separate mixed-call regression supplied the precise response shape that failed in the previous live review. [Live acceptance](../../../../tests/acceptance_delegation.py) · [Manual reproduction](../../../../testcases/delegate-to-workspace-agents.md)

The documented DEL-03 inputs were also replayed through Chrome and a real Worker against live GitHub and Open-Meteo. The local model fixture returned a question and delegation together, then deliberately supplied a final 99°C. After Worker replacement the parent published the observed 8.7°C and the sourced installation finding. The model replies and token counts for this separate replay were synthetic.

Locked sync, Ruff, strict mypy and the package build passed. Strict OpenSpec validation passed for this change and all nine items present during its verification. The final backend run passed 215 tests with 91% coverage. All 25 Chrome regressions and the lost-response acceptance passed. The separate GLM-5.4 built-in acceptance also completed. The wider standalone README follow-up issues remain tracked in their own change.

A subsequent repository-wide validation during the manual-case backfill found a tenth item, the newly opened `align-ui-with-super-agent-brand` proposal, still awaiting its first delta. The other nine items and the direct strict check for `delegate-to-workspace-agents` passed.

## Earlier OpenSpec verification, 2026-12-09

**Historical outcome — returned to apply.** A fresh live run stopped at dispatch, and a controlled run separately reproduced an incorrect final answer after successful dispatch. The review above records how the two blockers and one warning were resolved.

| Dimension | Result |
| --- | --- |
| Completeness | All 9 tracked tasks are checked. All 4 requirements (3 added, 1 modified) map to implementation. |
| Correctness | Reviewed all 19 scenarios. Dispatch and sourced synthesis have reproducible failures. Cross-window display of an accepted child answer is partial. |
| Coherence | The implementation reuses version bindings, leases, checkpoints, thread membership and metering. The mixed-call handler, successful synthesis and parent card diverge from the expected conversation flow as detailed below. |

### Findings

1. **Blocker — asking a question and delegating in one model turn fails the project task.** In a fresh single-Worker Chrome run, GLM-5.4 returned `delegate_to_agents` and `ask_user` in one turn. The project failed with `invalid_delegation` and zero children, before the README read or the city reply. A controlled replay with two eligible child IDs and a valid question produced the same outcome. Preserve the independent assignments and the clarification, or let the Agent sequence them without losing the task. Keep validation of ineligible recipients. Add a regression for that exact mixed turn and rerun the one-Worker acceptance. [Tool-call handling](../../../../src/agentos/delegation_graph.py#L105) · [Live scenario](../../../../tests/acceptance_delegation.py#L45)
2. **Blocker — a successful parent can contradict both child results.** In a fresh store using the production Worker with controlled responses, the children delivered a sourced Flask README result and a Shanghai observation of 19 °C. The parent model supplied only “Shanghai 28°C.” The system published it as completed, omitting the README and its source. Preserve the verified reading and the sourced README finding or stated absence when composing the final reply. Add a regression in which the parent changes the temperature and drops the document. The live acceptance also needs to check the actual README finding alongside its URL. [Successful synthesis](../../../../src/agentos/deep_execution.py#L286) · [Partial-result handling](../../../../src/agentos/delegation_graph.py#L120) · [Live assertions](../../../../tests/acceptance_delegation.py#L105)
3. **Warning — the parent still displays the old question after another member answers.** An invited member answered with the Simplified Chinese spelling of Shanghai. The owner's refreshed parent showed the Weather child as queued, still previewing “Which city?”. The child detail correctly contained the accepted reply. Surface the accepted answer on the parent card and assert its text in the second window and after refresh, before the Worker completes. [Child preview](../../../../src/agentos/store.py#L1069) · [Card rendering](../../../../src/agentos/static/workspace.js#L719) · [Browser coverage](../../../../tests/acceptance_ui.py#L895)

### Evidence by requirement

| Requirement | Evidence |
| --- | --- |
| Tool authorization and real results | The inherited weather, README, repository-scope and wheel scenarios have regression evidence. A configured child kept its version and grants after publication of a new version. A model-generated brief could not authorize another repository. The successful parent synthesis still has finding 2. [Worker graph tests](../../../../tests/test_workspace_delegation_graph.py) · [Repository scope](../../../../tests/test_repository_scope.py) · [README grounding](../../../../tests/test_readme_grounding.py) |
| Select configured workspace Agents | Tests cover empty, shared and versioned selections, filtering, invalid recipients, one mention dispatching two specialists, and answering directly. Finding 1 affects the live compound request. [Configuration tests](../../../../tests/test_delegate_configuration.py) · [Configured delegations](../../../../tests/test_workspace_delegation_graph.py#L42) |
| Coordinate asynchronous child tasks in one conversation | Queue and graph tests cover suspension, independent progress, replacement Workers, idempotent synthesis, supplements and partial failures. Sharing tests cover root membership and targeted, retried replies. Findings 1–3 affect the corresponding user journeys. [Queue](../../../../tests/test_delegation_queue.py) · [Shared threads](../../../../tests/test_delegation_views.py) |
| Attribute evidence and usage | Child, parent and workspace counts reconciled. A controlled check with four model receipts, including one with missing input usage and no price, preserved the 63 reported tokens, three priced calls and shared total. [Metering](../../../../src/agentos/metering.py) · [Thread totals](../../../../src/agentos/store.py#L1082) |

Rechecked at verify time: 208 pytest tests passed with 92% coverage, 25 Chrome regressions passed, Ruff and strict mypy passed, and strict OpenSpec validation passed for all nine items. The earlier successful GLM run below remains evidence for Worker replacement. This verify's GLM run ended before that step. The two previously recorded standalone README follow-up findings remain tracked in [their own change](../2026-12-09-complete-readme-followups/verification.md).

## Earlier apply acceptance, 2026-12-09

### Single-Worker live acceptance

`uv run python tests/acceptance_tool_wheels.py --workspace-delegation` passed in Chrome against a fresh SQLite workspace using GLM-5.4. The browser created a Project Assistant with no business tools and selected the two specialists in its editor. The user addressed only the Project Assistant.

- The Weather child asked for the venue city. The GitHub child then finished its README read on the same Worker. The persisted events confirm this order. Router showed one top-level task.
- After the first Worker stopped, its replacement loaded the saved state. The browser refreshed the parent thread and submitted the Simplified Chinese spelling of Shanghai in the Weather question. Both children completed.
- The parent posted one final answer in the original thread. It included the [Flask README source](https://github.com/pallets/flask/blob/main/README.md) and the recorded Shanghai observation of 9.0 °C. The original GitHub and Open-Meteo receipts were on their respective children.
- The three Agents produced seven GLM-5.4 model receipts altogether. The parent’s group total matched the workspace usage object. Summing each assignment’s own model calls, requests, business and framework tool calls, and tokens also reproduced the group counts. Estimated charges follow the workspace’s available model pricing.

Earlier runs identified two cases now covered by regressions. The model can emit separate delegation tool calls in one turn. A supplied GitHub URL can also be followed by an English possessive, as in `https://github.com/pallets/flask's README`.

### Automated and compatibility checks

| Check | Result |
| --- | --- |
| Locked dependency sync, Ruff, strict mypy, wheel and source build | Passed |
| Full pytest suite | 208 passed, 92% coverage |
| Chrome browser regressions | 25 passed, including bilingual configuration and two-window child replies |
| Lost-response browser acceptance | Passed for original and retried submissions |
| Built-in live acceptance on a separate fresh workspace | Passed with GLM-5.4, including Worker replacement, README reads and Shanghai weather |
| All active OpenSpec changes and main specs under strict validation | 9 passed |

The configuration, queue, graph and thread-view tests cover historical versions, shared child definitions, access checks, Worker lease recovery, partial failure, and usage attribution. [Test commands and manual walkthrough](../../../../README.md#delegate-a-request-to-workspace-agents)

## English manual casebook review (2026-12-09)

The [manual casebook](testcases.md) maps 20 archived scenarios to 8 manual cases. The task IDs and scenario titles were checked and the [published copy](../../../../testcases/delegate-to-workspace-agents.md) was verified byte for byte. The browser walkthroughs and live model steps in this edition were not rerun during the documentation review.
