# Manual end-to-end acceptance

Use this index to find a change's manual casebook and start an isolated workspace. The published casebook is a full copy of the `testcases.md` in its change directory. When a case cites a file such as `testcases/model_fixture.py`, resolve that path from the repository root. A casebook describes what to try. The change's `verification.md` records what actually ran.

## Active changes

| Change | Manual casebook | What to observe |
| --- | --- | --- |
| add-github-review-mcp | [GitHub Review MCP](add-github-review-mcp.md) | GRM-01 to GRM-10, stateless PAT passthrough, strict schema validation, serialized-budget pagination, pinned-blob cache isolation, snapshot drift detection and AgentOS integration |

## Archived changes

| Change | Manual casebook | What to observe |
| --- | --- | --- |
| enable-conductor-workflow-routing | [Conductor workflow routing](enable-conductor-workflow-routing.md) | CWR-01 to CWR-13, authorized selection, revision binding, interrupted launches and Worker recovery |
| renew-evidence-and-replan-rejected-tools | [Evidence renewal and rejected tool proposals](renew-evidence-and-replan-rejected-tools.md) | CT-01 to CT-05, OAuth continuity, bounded correction, hard stops and exact initial assessment recovery |
| preserve-mcp-disclosure-after-compaction | [MCP availability across history reduction](preserve-mcp-disclosure-after-compaction.md) | MC-01 to MC-03, retained operations, recovery, isolation, authorization and tool closure |
| add-inline-verify-command | [Inline verification command](add-inline-verify-command.md) | VC-01 to VC-04, per-launch checks, command parsing, revision replacement and bilingual composers |
| match-native-grading-turns | [Grading turns and main work](match-native-grading-turns.md) | MT-01 to MT-03, four-request minimum, final verdict, frozen allowances and live comparison |
| remove-native-grading-output-cap | [Native verification output limits](remove-native-grading-output-cap.md) | OC-01 to OC-03, generation settings, request tail, context reserve and provider length stops |
| separate-native-stage-budgets | [Native stage budgets](separate-native-stage-budgets.md) | SB-01 to SB-07, independent stage limits, cumulative usage, model reminders and safe delivery on failure |
| stabilize-native-rubric-rechecks | [Native rubric rechecks](stabilize-native-rubric-rechecks.md) | RC-01 to RC-04, stable checklist references, compatible recovery, invalid lists and negative verdicts |
| retry-native-verification-stages | [Retry a verification stage](retry-native-verification-stages.md) | VR-01 to VR-06, grading, correction, recheck, authorization, retained budgets and localized recovery |
| improve-native-streaming-and-grading-diagnostics | [Native streams and grading diagnostics](improve-native-streaming-and-grading-diagnostics.md) | SG-01 to SG-06, long streams, deadlines, safe assessment history, recovery, revision budgets and channel timings |
| handoff-native-evidence-ranges | [Native evidence transfer](handoff-native-evidence-ranges.md) | EH-01 to EH-04, exact positions, bounded passages, native counterevidence, access on recovery and localized counts |
| stream-native-answer-revision | [Streaming answer revision](stream-native-answer-revision.md) | RV-01 to RV-05, a single recheck, timeout recovery, permissions, usage and Worker replacement |
| retry-stalled-model-streams | [Stalled model streams](retry-stalled-model-streams.md) | ST-01 to ST-05, buffered retries, prior tool results, fallback, terminal boundaries and usage |
| recover-native-grader-calls | [Native Grader recovery](recover-native-grader-calls.md) | GR-01 to GR-06, atomic rejection, metered correction, recovery and localized diagnostics |
| share-agent-context-guidance | [Shared context guidance](share-agent-context-guidance.md) | CG-01 to CG-06, stable prompt prefixes, current balances, fallback, protected evidence, verdict-only closure and recovery |
| scale-native-grader-budget | [Adaptive native grading](scale-native-grader-budget.md) | GB-01 to GB-05, main turns, frozen request ceilings, early verdicts, recovery and independent file batches |
| use-native-grader-filesystem | [Native grader filesystem](use-native-grader-filesystem.md) | GF-01 to GF-07, isolated read-only tools, autonomous inspection, delivery checks, the four-request limit and correction |
| enable-native-evidence-navigation | [Native evidence navigation](enable-native-evidence-navigation.md) | NV-01 to NV-06, positional evidence, partial assessment, section coverage, request limits and localized outcomes |
| recover-required-grader-tools | [Required lookup recovery](recover-required-grader-tools.md) | RC-01 to RC-05, one metered retry, evidence continuity, access checks and bilingual diagnostics |
| improve-native-evidence-verification | [Native evidence verification](improve-native-evidence-verification.md) | EV-01 to EV-10, corrected MCP calls, precise citations, merged passages, targeted repair and diagnostics |
| optimize-native-task-execution | [Native task execution](optimize-native-task-execution.md) | NT-01 to NT-06, independent reads, private notes, replayable history, streaming rubric checks and recovery |
| guide-native-review-rechecks | [Native review rechecks](guide-native-review-rechecks.md) | NR-01 to NR-04, reviewer decisions after rereads, bounded synthesis, phased evidence search and verdicts |
| streamline-native-harness-context | [Native tool discovery and context](streamline-native-harness-context.md) | NC-01 to NC-05, bounded operation descriptions, execution receipts, evidence recovery, working notes and grading diagnostics |
| improve-harness-context-efficiency | [Native context and input budget](improve-harness-context-efficiency.md) | CE-01 to CE-08, evidence access, summary streams, timeouts, shared budget admission, usage reconciliation and the matched PR review |
| improve-harness-answer-verification | [Native answer verification](improve-harness-answer-verification.md) | AV-01 to AV-11, scoped counterevidence, feedback and correction, plan checks, criteria and recovery |
| add-review-verification-workflow | [Review and verify](add-review-verification-workflow.md) | WF-01 to WF-07, adjustable reviewers, scoped instructions, recovery, the bilingual diagram and Markdown reports |
| improve-harness-execution-reliability | [Improve harness execution reliability](improve-harness-execution-reliability.md) | ER-01 through ER-04, timeouts, shared quota and synthesis recovery |
| redesign-built-in-agent-harness | [Redesign built in agent harness](redesign-built-in-agent-harness.md) | BH-01 through BH-17, native integration and deployment gates |
| remove-grader-file-batch-cap | [Native grading file batches](remove-grader-file-batch-cap.md) | FB-01 to FB-03, count-independent admission, invalid operations and saved rechecks |
| upgrade-agent-harness-v2 | [Harness v2](upgrade-agent-harness-v2.md) | HV2-01 to HV2-09, structured results, compaction and stable model history |
| bound-review-evidence-loops | [Bounded evidence collection](bound-review-evidence-loops.md) | HAR-01 to HAR-56, productive reads, coverage and incomplete outputs |
| fix-tool-receipt-ordering-deadlock | [Ordered tool receipts](fix-tool-receipt-ordering-deadlock.md) | ORD-01 to ORD-05, mixed readers and declined delegation recovery |
| configure-reasoning-and-api-compatibility | [Reasoning and API compatibility](configure-reasoning-and-api-compatibility.md) | Agent defaults, per-turn effort, provider rejection and bilingual drafts |
| refine-workspace-ui | [Workspace controls and identity](refine-workspace-ui.md) | Accessible actions, shared conversation colors, model selection and localized activity |
| redesign-mcp-connections | [Connections management](redesign-mcp-connections.md) | Bilingual server registration, in-button discovery progress, results and draft preservation |
| scope-pr-review-by-directory | [Scope PR review by directory](scope-pr-review-by-directory.md) | Scoped evidence, streamed responses, Worker continuation and distinct publication receipts |
| page-large-tool-results | [Page large tool results](page-large-tool-results.md) | Later diff hunks, source receipts and execution-log diagnostics |
| validate-delegation-inputs | [Validate delegation inputs](validate-delegation-inputs.md) | Declined assignments, parent continuation and self-contained child work |
| configure-model-pricing-and-cache-usage | [Optional model pricing and cache usage](configure-model-pricing-and-cache-usage.md) | Rate edits, historical estimates and cache reporting in both languages |
| add-http-mcp-connections | [HTTP MCP connections](add-http-mcp-connections.md) | Discovery, per-member credentials, private PR reads, polling, approvals and conversation progress |
| publish-agent-skills | [Workspace skills](publish-agent-skills.md) | ZIP preview and publication, explicit Agent upgrades and Worker reads |
| configure-model-connections-per-turn | [Per-turn model connections](configure-model-connections-per-turn.md) | Encrypted credentials, model selection, continuation and usage across providers |
| remove-agent-tool-count-limit | [Large tool selections](remove-agent-tool-count-limit.md) | Save 46 tools, edit to 17 and reopen both configurations |
| scope-github-tool-instructions | [Scoped execution instructions](scope-github-tool-instructions.md) | Tool guidance, selected skills, MCP server isolation and receipt-backed writes |
| retire-demo-tools | [Retired demo tools](retire-demo-tools.md) | Fresh workspaces, upgrades and the one-time conversation reset |
| build-agent-workspace-mvp | [Workspace MVP](build-agent-workspace-mvp.md) | Login, configuration, asynchronous weather and README tasks, usage, cost and localization |
| share-workspace-messages | [Sharing and live messages](share-workspace-messages.md) | Private work, invitations, two accounts, multiple windows and reconnect |
| close-successful-thread-invite | [Invitation feedback](close-successful-thread-invite.md) | Correct an invalid username, close the dialog on success and continue the thread |
| show-thread-members | [Thread members and panels](show-thread-members.md) | Creator, silent invitees, immediate roster updates and independent panels |
| fix-narrow-router-panels | [Narrow Router panels](fix-narrow-router-panels.md) | Both navigation paths, two mobile widths, keyboard and desktop controls |
| decouple-agent-display-names | [Agent renaming](decouple-agent-display-names.md) | Stable identity, name reuse, old versions and pending tasks |
| distribute-tool-wheels | [Wheel distribution](distribute-tool-wheels.md) | Admin upload, multi-Worker installation, publication and version grants |
| integrate-deep-agents-worker | [Deep Agents Worker](integrate-deep-agents-worker.md) | Checkpoints, files, options, custom replies and model receipts |
| delegate-to-workspace-agents | [Workspace Agent delegation](delegate-to-workspace-agents.md) | One parent thread, concurrent child assignments, clarification and synthesis |
| recover-worker-runs | [Worker recovery](recover-worker-runs.md) | Repeated lease loss, SQLite contention and continuation after a mismatched answer |
| fix-worker-and-tool-followups | [Worker and tool follow-ups](fix-worker-and-tool-followups.md) | Run isolation, saved and fresh README evidence, mixed requests and weather reuse |
| complete-readme-followups | [README follow-ups](complete-readme-followups.md) | Typed source selection, per-city weather evidence, location confirmation and partial results |
| align-ui-with-super-agent-brand | [Workspace branding and conversation timeline](align-ui-with-super-agent-brand.md) | Branding, mobile interactions, timestamps and Agent selection (BR-01 through BR-14) |

## Set up a test workspace

1. From the repository root in terminal A, start a fresh QA workspace. The commands below use zsh and an available port, 5194. Give each account its own test password when prompted. Leave this terminal open.

   ```zsh
   uv sync --locked
   export AGENTOS_QA_DIR="$(mktemp -d "${TMPDIR:-/tmp}/agentos-manual.XXXXXX")"
   export AGENTOS_DB="$AGENTOS_QA_DIR/workspace.sqlite3"
   export AGENTOS_USER=owner AGENTOS_HOST=127.0.0.1 AGENTOS_HTTPS=0
   read -rs 'AGENTOS_PASSWORD?Choose a QA owner password: '
   export AGENTOS_PASSWORD
   uv run agentos init
   uv run agentos add-member teammate
   uv run agentos add-member outsider
   printf 'export AGENTOS_QA_DIR=%q\n' "$AGENTOS_QA_DIR"
   uv run agentos serve --port 5194
   ```

2. In terminal B, from the same repository, paste the `export AGENTOS_QA_DIR=...` line printed by A. Set the database below, then start one Worker. For wheel distribution, use the managed Worker instructions in that casebook. Use the same database and settings on every restart. A Worker can normally be stopped with Ctrl+C between runs. A case that simulates a sudden disconnect has its own instructions.

   ```zsh
   export AGENTOS_DB="$AGENTOS_QA_DIR/workspace.sqlite3"
   uv run agentos worker
   ```

3. Open [the QA workspace](http://127.0.0.1:5194/) and sign in as `owner`. The first sign-in in a fresh profile starts in English. Check that Router opens and **Agents** lists **General Agent**. For a live GLM-5.4 case, use the server-side key configuration described in the repository README. The weather and GitHub cases also require network access to Open-Meteo and GitHub. If doing a smoke test, ask General Agent `Reply READY.` and take your usage baseline after it completes.
4. For same-account checks, open two tabs in one browser profile. For cross-account checks, use separate profiles or a regular window and a private window. Give `outsider` a third independent profile. Verify the username in each account menu before recording evidence.
5. Start each independent run with the data named by its case. Note the initial task count and usage in **Tasks** for each affected account. To inspect a run, open its task thread and expand **Tool calls** and **Execution log** below usage. Record the source and temperature actually returned by that weather call. Keep the original thread and label a rerun separately if a check fails.
6. Record a row per case or variation. Copy the thread URL, run or receipt IDs, Agent version, locale, actual observation, and **Pass**, **Fail** or **Not run**. For usage checks record model requests, receipts, tokens and the priced portion before and after. Redact cookies, passwords and provider keys from any screenshots or logs you share. After testing, stop only the QA processes you started. Keep its temporary directory if the results still need review.

| Case ID / variation | Date, role and locale | Thread, Agent version, run or receipt | Observed result / evidence | Outcome |
| --- | --- | --- | --- | --- |
| | | | | |

## Control the model manually

Use the local fixture when a case needs a repeatable tool batch, an invalid model response, or a specific error. The browser, API, database and Worker still exercise the normal application path. The fixture supplies synthetic model responses and token counts. Use the regular Worker for real-provider evidence.

1. Stop the QA Worker in terminal B. From the repository root in terminal C run `python3 testcases/model_fixture.py`. When it prints its local URL, run the following in B with the same `AGENTOS_DB`.

   ```zsh
   AGENTOS_MODEL_URL=http://127.0.0.1:5196/v1 AGENTOS_MODEL_KEY=manual-test uv run agentos worker
   ```

2. Start the task from the named Agent's detail page or select its `@` mention in Router. Terminal C shows the requested model, whether the request expects JSON, and the available tools. At each prompt enter **one** response line. Wait for the next request before entering another. Match the tool names and field names that the case specifies.

   | Desired reply | Enter in terminal C |
   | --- | --- |
   | Plain reply | `say The notes are ready.` |
   | README planner decision | `say {"source":"none","document_question":"","remaining_request":"","required_tools":[]}` |
   | Malformed planner output | `say this is not JSON` |
   | Ask for a city and wait | `calls [{"name":"ask_user","args":{"text":"Which city?","options":["Shanghai","Singapore"]}}]` |
   | Read the public Flask README | `calls [{"name":"github_readme","args":{"repo":"pallets/flask"}}]` |
   | Endpoint failure | `http 422` |

3. When a tool returns, check its receipt in **Tool calls**. If the Worker requests a final response, enter the `say ...` line from the case using the observed result. Keep C in the foreground so you can respond before the HTTP request expires. Stop B and C with Ctrl+C and restart the regular QA Worker in B when returning to live model cases.

The project workflow for drafting, verifying and publishing casebooks is in the [development guide](../AGENTS.md#manual-end-to-end-cases).
