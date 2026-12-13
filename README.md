# Super Agent workspace

A Python workspace for configuring agents, dispatching asynchronous tasks, and collaborating in invitation-only threads. The interface starts in English and supports 简体中文.

## Model connections

The workspace administrator can open **Model connections**, add an OpenAI-compatible API base URL and model ID, and optionally enter a provider API key. Select **Workspace default** to use the connection for automatic routing and Agents that inherit the default. In **Agents**, create or edit an Agent and choose its connection in the model selector. Changes apply without restarting the API or Workers.

Workspace administrators can edit three optional USD rates per million tokens under Model connections. New turns use the saved rates for their cost estimates. Blank rates are unknown, and zero represents a free token category. Usage shows reported cache-hit and cache-miss input tokens. Separate cache-write charges are outside the estimate.

Provide the same stable `AGENTOS_CREDENTIAL_KEY` to the API and Workers outside the database. The API encrypts web-entered keys with Fernet before writing to SQLite. An empty replacement field preserves the configured key when editing the same endpoint. Enter the provider key again when changing the URL. Deployment-managed credentials continue to serve legacy model names and the initial workspace default.

Each accepted message binds the current Agent model for that turn. A later reply in the same thread can use another provider and receives the thread context. The thread keeps its bound instructions, skills, tool permissions and approval identity. The execution log displays the connection and the model for each request and receipt.

## Run locally

Install Python 3.12+ and uv. From the project root:

```sh
uv sync --locked
export AGENTOS_USER=owner
read -rs 'AGENTOS_PASSWORD?Choose the initial workspace password: '  # zsh
export AGENTOS_PASSWORD
uv run agentos init
uv run agentos serve --port 5184
```

Open [the workspace](http://127.0.0.1:5184/). Initializing again preserves the account, agent versions, and history. The initial password is only used when the database is empty. The database defaults to `.agentos/workspace.sqlite3`. Set `AGENTOS_DB` in both processes for a different database. On a reverse proxy, use HTTPS with `AGENTOS_HTTPS=1` and preserve the request host and scheme.

In a second terminal from the same directory, start the single-slot Worker:

```sh
uv run agentos worker
```

The Worker uses the OpenAI-compatible Z.AI Coding endpoint `https://api.z.ai/api/coding/paas/v4` and model `glm-5.4`. Store the API key as a single line in `.secrets/zai-key` or set `AGENTOS_MODEL_KEY_FILE` to a private file. `AGENTOS_MODEL_KEY` or `ZAI_API_KEY` can also supply the key. Set `AGENTOS_MODEL_URL` and `AGENTOS_MODEL` to override the endpoint and workspace default. Keep the same default model in the API and Worker environments. New workspaces start with General Agent and an empty business-tool selection. Agent versions only grant the tools selected in their definition.

Use the Agent editor to change a display name. A name-only save sends `PATCH /api/agents/{id}` with `{"name": "..."}` and keeps the current execution version. Clients can also send a full definition with `PUT /api/agents/{id}`. Changing instructions, model, enabled tools or selected workspace subagents publishes a new execution version. Existing tasks keep their bound ID and version and show the current name. Published messages and routing events keep their original text.

### HTTP MCP and PR tracking

In **Connections**, the plugin administrator registers a Streamable HTTP endpoint and discovers its tools. An author can then select individual tools in the Agent editor. Use HTTPS for remote services. HTTP on loopback is supported for local testing. Published tools use the initiating member's Execution credential; a thread invitation also shares previously published results.

Generate a Fernet key once with `uv run python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'` in a private terminal. Supply that value through `AGENTOS_CREDENTIAL_KEY` to the API and all Workers and retain it across restarts. Persisted provider tokens and OAuth client secrets are encrypted with this key. For OAuth, register the API's public origin plus `/api/mcp/callback` as the callback URL and enter the client ID and secret in the registration form. For a separate authorization service enter the registered issuer. Provide the scopes configured for this client and repository in the scopes field. For the hosted GitHub service use `https://api.githubcopilot.com/mcp/`. Store bearer tokens through the personal connection form.

Use **GitHub Sync connection** for a separate fine-grained PAT with read access to the tracked repository's contents, issues and pull requests. In Router ask an Agent to track a full GitHub PR URL. The first sync is due immediately and the default interval is one minute. In the thread, ask to change the interval or keep tracking. A paused tracking card lets a member claim just that task after connecting their own Sync account. Pending reviews identify the PR and offer explicit destinations for a reply. A write requires an authorized publishing tool and the approver's Execution grant.

For an isolated local test, run `uv run python tests/mcp_fixture.py --port 5190` and open `http://127.0.0.1:5190/` for the fixture identities and addresses. Choose a fixture endpoint ending in `/anonymous`, `/bearer` or `/oauth`. Enable the GitHub checkbox to exercise its thread entry experience. This provider sends no traffic to GitHub. `tests/test_mcp_connections.py` exercises discovery, protected calls, OAuth and Worker handoff against the fixture.

For deterministic PR tracking acceptance, set `AGENTOS_GITHUB_TEST_API=http://127.0.0.1:5190` and `AGENTOS_GITHUB_TEST_CLOCK=/tmp/super-agent-pr-clock` on the disposable API and Workers. Start the fixture with `uv run python tests/mcp_fixture.py --port 5190 --clock-file /tmp/super-agent-pr-clock` before starting Workers. The control page changes repository access, commits, comments, write access, catalog contents and the poll clock. Select the operation and PR, then **Apply**. Its ledger identifies actors and operations. For a renewable Sync connection use a GitHub App user token and its optional refresh token, with the app's `AGENTOS_GITHUB_SYNC_CLIENT_ID` and `AGENTOS_GITHUB_SYNC_CLIENT_SECRET` in Worker and API environments. For the local fixture use dummy app values, `alice-sync` and `alice-sync-refresh`. Select **expire** for Alice to expire only the fixture's Sync access token. For OAuth Execution, a fixture access token lasts 120 seconds. A valid refresh grant renews on demand.

Run `uv run python tests/acceptance_mcp_skills.py` for a self-contained browser acceptance with a local provider, fixture model, fresh API and two successive Worker processes. It checks the selected skill and reference, browser consent, the original thread and the single authenticated MCP read.

### Saved workflows

In **Conductor** or **New task**, type `/` or `/workflow` at the start of a message. A space after the slash also works. Filter by name and click an entry, or use the arrow keys and Enter. Enter your task and send it. Remove the selection with × to keep writing an ordinary task.

You can also type or paste the command and task together. For a saved workflow named `Release Check`, try `/workflow "Release Check" Check the supplied patch` or `Use the Release Check workflow to check the supplied patch`. Quotes disambiguate overlapping names. A missing or stale target leaves the draft available for correction. After an interrupted response, retry the same draft in the same tab to recover the original task.

Administrators can open **Workflows → Saved workflows → View and edit**, change the reviewers, verifier or instructions, and select **Save changes**. Each save creates a new revision for future launches. **Save as new** copies the settings into a draft. Give the copy a different name and select **Save workflow**. **New workflow** starts an empty configuration. **Disable** removes the entry from future choices and reserves the name. Existing tasks keep their accepted revision. Members see summaries and can select a workflow in Conductor.

Open the task card to see the accepted workflow, revision, selection method, stage progress and results. When a stage needs input, open its thread to reply. Existing launches keep their plan after a definition edit. To add a verification standard, include a separate line such as `/verify Cite the failing input` in the same request.

The **Review request** field belongs to the current run. You can save without filling it. **Run workflow** starts the current plan without publishing edits.

Developers register trusted handlers through `create_app(store, workflow_handlers=...)`. The mapping replaces the default registry. Each `Handler` validates saved configuration and Agent references, optionally checks member eligibility against the local database, and prepares an assignment with an optional transactional start callback. Keep network calls outside these checks. The default registry contains only `review`. Run `uv run python tests/conductor_workflow_fixture.py --profile standard` for a disposable workspace with a second handler, local controls and a redacted ledger. Use `--help` for the other profiles and fault controls.

To provision a definition, send an authenticated administrator `POST /api/workflows/definitions` with the `X-Workspace-Request` header and the fields `name`, `description`, `type` and `configuration`. For type `review`, use the manual request below with only `parallel`, `join` and `verify` in `configuration`. An identical retry returns the saved revision. A different definition with the same normalized name returns 409. `GET /api/workflows/definitions` lists eligible workspace summaries. An administrator can retrieve the full configuration with `GET /api/workflows/definitions/{id}`.

Use `PUT /api/workflows/definitions/{id}` with the same fields plus the last loaded `revision` to update the configuration. To disable it, send the revision to `POST /api/workflows/definitions/{id}/disable`. A stale revision returns 409. For a named launch, send `text` and a fresh `request_id` to `POST /api/tasks`. Supply the entire command as text or send just the task text with a `workflow` object containing the selected `id` and `revision`.

### Review and verify

Open **Workflows**, paste a patch or a PR link and select a reviewer and a verifier. Use the minus and plus buttons to change the reviewer count. The form starts with three slots and requires at least one. Additional slots reuse the first reviewer unless you select other Agents. Each gets a separate thread with the original request. Available Workers process the reviews concurrently. A single Worker processes them in turn.

For a remote PR, enable the necessary read-only MCP tools on each Agent and supply the commit to check. The workflow filters external tools to active MCP tools marked read-only. It does not pin the PR revision automatically. The verifier receives all final reports in slot order and is instructed to check the source independently, merge duplicate claims and identify uncertainty. Open the individual threads and execution log to inspect the actual reads. A failed or empty review skips verification. The report stays in the workspace.

Each reviewer and the verifier can have **Additional instructions**. Leave the field empty to use the usual role instructions. Reusing a reviewer selects the same Agent while keeping each slot's instructions independent. The running diagram records the submitted instructions. Resuming a question keeps them. Other conversations, Agent versions and tool permissions stay unchanged.

With `AGENTOS_NATIVE_HARNESS=1` on the API and Workers, each review and the final report receive a separate Deep Agents rubric check. Add a separate `/verify` line to the request to apply an extra condition to all slots for that run. Keep role-specific directions in the individual nodes. The verifier receives the final reports and uses its own observations for source checks.

For native tasks with eight or more active MCP operations selected, the Agent initially sees a directory with server names, operation names, short purpose descriptions and read/write hints. It reads an entry under `/mcp-tools/` to load its full parameters. This can add a model turn. After history reduction, the same graph can keep using operations it loaded successfully, including after checkpoint recovery. Other tasks and subagents load their own operations. Current permissions still apply to every call. Smaller selections and restricted delegation joins use direct binding. In the execution log, **Tools available this turn** lists business tools offered to the model. Check **MCP call result**, its status and receipt to see what ran. Estimated input components are separate from provider usage.

The native workflow shares a default allowance of 1,500,000 input tokens. Before a summary, the Worker checks whether both the summary request and the next collection turn are likely to fit. It reserves only the request it sends. A clear HTTP 429 rejection before generation releases that estimate. Timeouts and uncertain outcomes retain it until a usage receipt arrives. Estimates inform admission and guidance. Usage reports use provider receipts.

**Collection defaults to 64 model turns.** An explicit `harness_limits.turn_limit` overrides this default. Collection, initial grading, revision and recheck have separate step allowances. All automatic stages share the input ledger and enclosing deadline. The Worker appends the active stage, usable steps including the current decision, balances, time and estimated context space to each outgoing decision. A verdict-only request shows one step even when pressure forces an early decision.

When a limit interrupts verification, the original authorized draft stays visible with an **Unverified** warning. If collection and finalization cannot produce a complete answer, the thread shows any safe partial work before the error. Check the thread or **Execution log** for the affected stage, triggering limit, available quantities and final error. A context denial shows estimated input and the reserved output space separately. Private reasoning and unapproved revisions stay private.

With the native harness, the primary Agent and general-purpose delegates are prompted to group independent authorized reads in one turn. Each operation keeps its own permission checks and receipt. Long tasks can use private `/working_notes.md` and native todos to resume from earlier work. Notes do not count as evidence.

The Worker checks for missing top-level required MCP inputs before dispatch. It returns safe field names to the model when possible and records a count in the execution log. A corrected call must pass the normal checks. The invalid call creates no remote receipt or pending write. Independent valid calls can proceed. The server still validates types and other schema constraints.

When an Agent rereads an identical immutable saved-result window over 600 characters long after at least two intervening tool batches, the Worker can replace the older copy in model input with a reference. The original transcript, provider reasoning and recent batches remain available. This does not skip a requested read.

**Native Agent, grader and revision streams** have 60 seconds to produce their first meaningful output and 120 seconds between increments. Nonblank text, reasoning, function names and arguments count. Heartbeats, usage and role labels do not reset the clock. A progressing stream can continue past five minutes within its task or stage deadline.

In **Execution log**, each streamed attempt can show separate first and last offsets for reasoning and answer text, in milliseconds from request start. These windows can overlap. A function call can advance overall progress without producing text. Missing channels and buffered JSON have no channel timings. Interrupted requests retain available timing and reported usage without exposing partial answers or private reasoning.

During collection, a read timeout can interrupt a model response after text, reasoning or a tool proposal has arrived. If the event stream is still open and the Worker has kept the fragments private, it discards them and requests a fresh decision from the same accepted history. Completed tools stay in the history. Only a complete new decision can request another action. A refusal, finish signal, malformed call, partial nonstreaming body or ordinary disconnect gets no extra recovery under this rule.

During native collection, an unavailable tool or malformed JSON arguments can reject an entire proposal before execution. The Agent gets one opportunity to change its plan. The execution log links that decision to the rejected request with `tool_retry_for`. It spends the same time, turn and input allowances. Duplicate or missing call IDs, repeated invalid proposals, access denials and uncertain actions remain hard stops.

The existing retry policy allows up to three attempts per connection, including the original, with backoff and a 30-second retry window. A started attempt keeps its own read timeout. A configured fallback can take over after exhaustion. Each replacement must still fit the task and shared limits. In **Execution log**, match the failed request ID to the replacement's `retry_for`. Any reported usage counts once. Missing input usage retains that attempt's estimate. The reserved final summary, structured requests, semantic summaries and grading keep their own policies.

Semantic summaries use the active model. A stream has 30 seconds for its first content or reasoning, then 30 seconds between meaningful increments. The whole request has at most 120 seconds and cannot extend collection. If a summary fails or would leave too little budget, the Worker keeps evidence references. Inspect the execution log to distinguish a budget skip from an attempted summary that timed out.

### Request verification with a task

Select **/verify** in **New task**, **Conductor** or the workflow request, or type the command on its own line in the same message.

```text
Summarize the supplied report.
/verify Cite a source for each conclusion.
```

With the native harness enabled, this requests a rubric check for an ordinary task. Other triggers, including automatic workflow checks, still apply when you omit the command. The service removes the command before routing and passes the standard to the Grader. It stays visible in the thread and applies to clarifications and later turns on an ordinary task. For a workflow the standard ends with the verifier's report. Replies cannot change it.

Send both lines in `text` on `POST /api/tasks` or `POST /api/workflows/review`. Use one command with a nonempty standard of up to 1,000 characters and a task of up to 10,000 characters. Inline mentions, quoted lines, paths and fenced examples remain literal. Repeat the original message and request ID after a lost response. Changed criteria using that ID or new criteria for a tracked PR thread return 409.

The separate `verification_criteria` property is no longer accepted on submissions or in saved configurations. Before upgrading, retain the original definition details. Publish a new revision using the same nodes and instructions without that property. Supply the standard at launch.

After three evidence batches with no new material, the native reviewer can answer normally or make one focused recheck. A fresh passage resets the count. If the recheck adds nothing, the reviewer can still answer normally. Asking for more tools at that point triggers a forced summary. Independent time, budget and loop limits still apply.

The native grader accepts streamed tool calls and complete JSON. Incomplete output cannot pass verification. The grader returns a provider's lookup reasoning only to the matching step of the same evaluation. A recovered frozen answer keeps a previously negotiated JSON-only connection mode. In that mode each grading or revision request retains a 300-second upper bound within the remaining task time.

Native inspections, grading, revision and rechecking leave the maximum generation length to the provider. The Worker still checks for at least 2,048 tokens of free context after the estimated input. This is a minimum reservation for generation. The transient request tail shows the active timers, usable steps, remaining input, time and context. A provider length stop keeps the authorized original answer unverified. The execution log shows the affected stage and reported output usage when available. Longer generations can cost more even within the same input budget.

The native Agent can cite authorized receipt text when the answer format permits it. For example, `[R37:L2-L4]` refers to lines 2 through 4 in receipt 37's original text view. Each range must fit in one complete source segment, at most 40 lines and 2,200 characters. Up to 16 exact citations travel with the initial grading input. Invalid citations block grading. Private notes, generated labels and undisclosed windows cannot supply evidence.

When the full evidence is too large and the answer has no receipt citations, the Worker can supply passages the main Agent already read. It freezes up to eight distinct recent positions with the draft. Each grading round resolves them against authorized sources, skips invalid or overlapping ranges and adds only whole passages within the remaining space, up to an estimated 4,096 input tokens. The original request, answer, explicit citations and required output format take priority. The grader can grade immediately or check gaps and counterevidence with the same read-only tools. In **Execution log**, **Automatically supplied ranges** counts these passages separately from **Cited ranges** and file calls. A range count records delivery, not a judgment that a claim is true.

When inspection is available the grader can use Deep Agents' native `ls`, `glob`, `grep` and `read_file` over frozen observations. Each evaluation gets its own in-memory files, separate from the Worker filesystem and business tools. The compact directory lists up to 64 entries in 1,024 characters. An entry such as `/evidence/R37/2.txt@L4-L80` identifies the file `/evidence/R37/2.txt` and its original receipt range. Read offsets start at zero within each virtual file. Long source lines wrap at 1,800 characters in this view only. A snapshot exceeding 4,096 nonempty segments stays unverified.

The grader may batch independent reads, inspect further after a hit or a miss, or grade early. **Each grading round allows as many model requests as the main Agent completed effective turns, with a minimum of four requests.** The total includes the verdict. A single tool decision, a parallel batch or the final answer each count as one turn. Local child work, failed attempts, compaction, grading and revision do not add turns. For example, 27 main turns allow up to 26 inspections and a verdict-only request. A two-turn task allows up to three inspections and a verdict.

The Worker freezes this limit with the answer. A replacement Worker counts prior reservations and retries against the same limit. Older frozen answers without a recorded limit keep four requests. A recheck of a revised draft gets a fresh round with the same ceiling. Correcting a tool call uses the current round. The execution log records `request_limit` on each grading request. A batch of native file calls counts as one model decision regardless of the number of operations. The Worker validates the whole batch before dispatch. Only delivered evidence can support a verdict. Each literal grep can return up to 48 matches. Use `output_mode="content"` to request matching lines. All sends remain subject to authorization, token budgets and the deadline.

The rubric judges support for every answer section. For a task with source receipts, a positive verdict requires actual source text delivered inline, by exact citation, by automatic passage transfer or through file tools. Listings, filenames, counts, empty results and errors cannot satisfy this check. The execution log shows grader requests, tool counts and checked receipts. Counts of file tools, automatically supplied ranges and checked receipts describe the final evaluation round. Historical lookup and repair records retain their original labels.

An unfinished native plan also triggers a check. The grader can search only authorized receipts already collected. High-risk answers, approvals, writes and forced summaries keep the original output. A passed rubric is a model judgment. Check the cited source before acting on consequential findings.

**A read-only draft can receive one revision and one recheck.** When the native rubric requests changes, the Worker gives the active model the request, draft, checks, feedback and authorized observations. For large inputs it uses citations and excerpts delivered to the grader. The model has no tools during revision. The Worker buffers the stream privately and sends only a complete answer to a fresh check with the original criteria. Only a passing recheck replaces the draft. The second verdict ends the process.

Open **Execution log → Grader assessment** to see each validated round, the grading request ID and the outcome of each check. A failed check can include a reason, a suggested action and a numbered answer section or delivered receipt. The Worker checks that referenced locations exist. Assess relevance separately. The UI uses predefined descriptions and suggestions. Unrecognized reasons appear as unspecified. Raw feedback stays private. A plain text reply to a grading request without the required tool call shows **No action returned** and supplies no assessment. The initial assessment remains visible if revision fails or a later assessment passes. The final verification status determines delivery.

If the first revision attempt times out before output or stalls during unfinished streamed text or reasoning, the same Worker may discard the fragments and resend the original inputs once. A transient notice at the end of each request shows the remaining task time, input and shared balances, estimated context headroom and a reminder to return the complete answer. The Worker refreshes this notice on retry and includes it in the input estimate. Both attempts count against the original limits. The execution log links the second request to the first with `revision_retry_for`. A task deadline, cancellation, partial JSON body, refusal, tool attempt, finish signal or Worker replacement closes this retry opportunity. If verification cannot finish, inspect the warning and execution log for the affected stage, open items and usage.

Assistant replies and child results support Markdown headings, lists, tables, code and HTTP links. The browser keeps raw HTML inert and does not download embedded images.

Submit the same plan to `POST /api/workflows/review` from an authenticated workspace session with the usual `X-Workspace-Request` header. Each position accepts an Agent ID or an object with `agent_id` and optional `instructions` of up to 10,000 characters. Replace the example IDs with workspace Agent IDs. Reuse the request ID only for a retry of the same submission.

```json
{
  "request_id": "review-17-at-86d13bc",
  "text": "Review the patch at revision 86d13bc of PR 17 in demo/billing.\n/verify For each finding cite the file, line and triggering input. Identify any path that could not be checked.",
  "parallel": [
    {"agent_id": "reviewer-id", "instructions": "Check retries and recovery."},
    {"agent_id": "reviewer-id", "instructions": "Trace rounding and totals."},
    "reviewer-id"
  ],
  "join": "all",
  "verify": {"agent_id": "verifier-id", "instructions": "Look for missing cases."}
}
```

### Retry an interrupted verification stage

If the latest answer is **Unverified** after a technical failure, the member who initiated that run may see a retry button beside the warning. Check the stage and cost notice before continuing.

| Action | Work that runs again |
| --- | --- |
| **Retry initial grading** | Grade the original answer. The native rubric can request one permitted correction and a recheck. |
| **Retry revision** | Use the prior feedback and authorized evidence to produce a complete correction without tools, then recheck it. |
| **Retry recheck** | Evaluate the saved correction against the original criteria as the second iteration. No further revision is available. |

The Worker skips the main Agent and completed business operations. The grader may inspect retained evidence through its read-only file tools. The original reply and its warning remain in the conversation. Each retry appends a result, and **Execution log → Source run** returns to the prior attempt. Only a passing recheck releases a correction to the thread and later model turns.

Each click requests a separate, potentially billable run with its own bounded execution time and the same stage limits. The original run and all manual attempts share the original input ceiling and any shared budget. Prior usage and outstanding estimates still count. A repeated technical failure can offer another retry from the latest recoverable stage. Model cooldowns, evidence permissions and pending-action checks still apply.

The Worker renews expiring personal OAuth credentials before using retained MCP evidence and rechecks access after evaluation. A renewal of the same grant preserves receipt identity. Disconnecting or changing the grant invalidates prior evidence.

For a standalone initial assessment that failed with `source_unavailable` during expiry and lost its private retry record, an operator can use `agentos.verification_retry.recover_initial(store, user, task, failed)` with the authenticated initiating member and the original IDs. Await this function only on explicit request. It loads the original LangGraph state, verifies the final model receipt and compares the full draft, evidence, authority and criteria digest with the initial checking event. A mismatch stops recovery. A match queues a metered initial assessment in the same thread with the remaining budget. No collection runs again.

No action appears for a completed negative assessment, an older reply, a closed child assignment, or an answer without private recovery state. The Worker retains the frozen draft and only the data needed for the failed stage, including private feedback or a pending correction when needed. A retry transfers that state to the new run. A later ordinary turn or successful completion clears it. Deploy the matching API and Worker versions together. Answers completed before recovery support cannot be reconstructed from their public logs.

For API clients, read the optional `verification_retry` object from `GET /api/threads/{thread}`. It contains `run_id` and a stage of `grader`, `revision` or `recheck`. Send only `{"run_id":"<source run ID>"}` to `POST /api/tasks/{task}/retry-verification` with the authenticated session and `X-Workspace-Request: 1`. The server selects the stage. After a stale submission, HTTP 409 or a lost response, refresh the same thread before taking further action.

### Grader call recovery

Open **Execution log** to inspect a rejected grading action. It shows the grading round, failure category, proposed call count and the position of a bad call when known. The Worker rejects the whole batch before running any of it. The log links a corrective request to the rejected attempt. Rejected text, tool arguments and private reasoning stay out of these diagnostics.

While inspection is available, the model can correct a missing action or invalid file tool arguments once per grading round. This requires a completed response with an explicit finish reason. The next request carries a short hint at the end, keeps the trusted history and uses an existing slot. Both attempts consume input and time. If only a verdict remains affordable, the model can only grade. Only actual observations can support a pass.

Malformed messages, duplicate IDs, unavailable tools, mixed grading and file actions and forbidden inspections at closure get no special retry. An ordinary lookup miss still leaves the next step to the model. A replacement Worker inherits spent attempts. A separate check of a revised draft starts a new grading round.

### Context and input budgets

The main Agent, summaries, native grading, correction and rechecks draw from the same run allowance. With a 5,000,000 input limit the main Agent gets a closing reminder at 4,000,000 spent. The remaining 1,000,000 is a planning target. If the draft costs only 1,000,000, grading can use up to the remaining 4,000,000 subject to the time, steps and any narrower delegation allowance. The model context window limits one request at a time. Compaction frees space in that window without refunding previous input.

Each native decision includes a temporary notice at the end of the request with the current step included, remaining input and time, and estimated free space in the selected model's window. At 60%, 75%, 85% and 90% occupancy the cues discourage repetition, narrow the search, prioritize gaps and request a conclusion. Execution retains native compaction and existing tool limits. Notices stay out of the saved conversation and stable system prefix. Provider changes, compaction and tool changes can still affect prompt caching.

The Grader validates the full tool history before projecting its next request. At 85% pressure it can remove older complete inspection batches toward 75% occupancy, protecting the original task and latest batch. At 90%, on the final slot or when input cannot cover another similar request, it asks only for the verdict. It checks for at least 2,048 tokens of free context for the response. Missing evidence cannot support a pass. The execution log shows the projected input before reduction, estimated input sent, removed batch count and verdict-only mode. A protected request that cannot fit stays unverified with a distinct context, run input or shared input reason.

### Workspace skills

In **Skills**, the plugin administrator can drop a ZIP, choose **Preview skill**, inspect the instructions and references, then select **Publish skill**. A ZIP supports one SKILL.md with YAML name and description fields, plus UTF-8 Markdown or plain-text references. Package the files at the root or in a single enclosing folder. Select the desired skill and release on the Agent creation or editing form. Publishing a new release leaves existing selections intact. The Worker reads relevant files on demand using read_skill. Procedures share the Agent's existing tool permissions.

### Worker checkpoints and upgrades

The Worker runs configured Agents with Deep Agents. The pilot uses Deep Agents 0.7.46, LangGraph 1.2.25 and the SQLite checkpoint package 3.1.3. Install the tested dependency set with `uv sync --locked`. Each thread has a virtual filesystem. An engine-provided helper uses the calling Agent’s business tool permissions. Workspace Agents selected under **Subagents** receive independent assignments and run with their own version, model and tools. The editor also configures weather, GitHub README and published wheel tools.

Set the same `AGENTOS_DB` for the API and every Worker. Workers also need read/write access to the sibling directory `<database filename>.checkpoints/`. With the default database, each execution attempt writes `.agentos/workspace.sqlite3.checkpoints/<thread_id>/<lease>.sqlite3`. The workspace database records the accepted checkpoint and pending interrupt when a run finishes or asks a question. A replacement Worker can therefore resume a waiting thread using the answer and the original Agent version.

For an upgrade pilot, stop the old processes and retain the original release, workspace database, sibling checkpoint directory if present, and Worker plugin environments. Start the new API and Workers against a separate copy of the workspace or a newly initialized database. An existing thread without a checkpoint starts from its stored messages and valid tool receipts. To roll back, stop the pilot and restart the retained release against its original database and plugin directories. Keep the pilot data separately if you need its conversations.

## Distribute a Python tool to Workers

The first release supports Workers running as ordinary service accounts on a VM or local machine. Set up a managed Worker pool before the first upload. All processes still use the same SQLite workspace database. Wheel delivery uses the API over HTTP and each Worker needs its own writable plugin directory. Use HTTPS when the service connection leaves the host.

1. Choose one existing workspace username as the plugin administrator. On the **API process**, set the following deployment variables and start `uv run agentos serve --port 5184`. Replace the example token placeholders with distinct secrets. Keep the token map in the API's environment. Leaving `AGENTOS_PLUGIN_ADMIN` empty disables management.

   ```sh
   export AGENTOS_PLUGIN_ADMIN=owner
   export AGENTOS_WORKER_TOKENS='{"vm-a":"<token-a>","vm-b":"<token-b>"}'
   ```

2. Run the following in the **first Worker’s terminal**. In a separate terminal, run it again with `vm-b`, its own token and its own directory. Set `AGENTOS_DB` in every process if you selected a custom database. Each managed Worker registers before claiming work. When moving an existing deployment to managed mode, replace the standalone Worker with these processes.

   ```sh
   export AGENTOS_API_URL=http://127.0.0.1:5184
   export AGENTOS_WORKER_ID=vm-a
   export AGENTOS_WORKER_TOKEN='<token-a>'
   export AGENTOS_PLUGIN_DIR=.agentos/plugins/vm-a
   uv run agentos worker
   ```

3. Build the [example timezone wheel](examples/timezone_tool/pyproject.toml) with `uv build --wheel --out-dir dist examples/timezone_tool`. Sign in as the configured administrator, open the plugin management page, select the resulting `.whl` and upload it. The page shows each target Worker, errors and a retry button for failed installations. Upload trusted code only. Plugins and their dependencies run with the Worker service account's permissions.

4. Keep an Agent creation or edit form open in another account. Once all target Workers load the wheel, **Time zone converter** appears unchecked. Select it and save. Start a new thread and ask it to convert `2026-01-12 09:00 Asia/Shanghai` to `America/New_York`. The tool receipt should read `2026-01-11 20:00`. Earlier threads keep the tool list of their original Agent version.

Subsequent new wheels load while the API and Workers are running. Each release is identified by its SHA-256 digest. Reuploading identical bytes reuses the release. Uploading selects the Workers that can claim tasks at that moment. A selected Worker that disconnects stays in the target list until it returns or explicitly drains. A Worker already offline at upload catches up when it returns, before it can claim tasks. Each manual retry starts a new installation attempt for that Worker. The first release supports new packages. Package upgrades and Kubernetes image rollouts are deferred.

When updating an existing installation to the attempt-aware protocol, update the API first and then restart its Workers with the same stable IDs and plugin directories. The API migrates existing installation records at startup.

### Tool package contract

Publish a standard Python wheel with one or more entries in `[project.entry-points."agentos.tools"]`. Each entry name is a unique model tool ID. The entry points to a dictionary with `label`, `description`, `parameters` (an object JSON Schema), and `call` (an async function accepting one argument dictionary and returning a JSON-serializable result). The Worker verifies and loads the complete package before reporting readiness. See the [example implementation](examples/timezone_tool/src/agentos_timezone/__init__.py).

## Share a thread

1. From the same project and database, run `uv run agentos add-member teammate`. Enter a password for the new account at the prompt.
2. Sign in as the task creator and open a thread. Find its member list above **Task threads**, or at the top of the thread on a narrow screen. The list identifies the creator and includes invited members as soon as they join. Use **Invite a teammate** there and enter `teammate`. The invitation gives this member access to the full conversation and lets them reply. Other tasks stay private. Click a section heading to expand or collapse its members, tasks or conversation tree.
3. In a separate browser profile or private window, sign in as `teammate`. Open the shared task from Router and send a reply. Both accounts see the author, reply and subsequent Agent response.
4. To try two windows of the same account, open two regular windows in one browser profile. Published messages sync automatically. Unsent drafts stay in the window where they were typed.

If you deploy behind a reverse proxy, forward WebSocket upgrades on `/api/events` to the API.

## Try the General Agent

1. Sign in, open Router and send a message to General Agent. An ordinary conversation works with an empty business-tool selection.
2. To use a remote service, discover the MCP server in Connections, then select individual tools in the Agent editor. Published wheel tools and selected skill releases are also available.
3. To delegate, create a specialist, select it under the parent Agent's **Subagents**, and give the parent a task within the specialist's scope. Open **Delegated tasks** and **Usage by assignment** to inspect the result and receipts.

## Verification

Use the [manual end-to-end test cases](testcases/README.md) to exercise a change in an isolated workspace. Each guide includes setup, concrete inputs, expected results and the evidence to record.

```sh
uv run pytest tests/ --cov=src/agentos --cov-report=term-missing
uv run mypy --strict src/
uv run ruff check src/ tests/
uv build
```

With Chrome installed, run the isolated browser regressions:

```sh
uv run pytest tests/acceptance_ui.py
uv run python tests/acceptance_retry.py
```

They check partial token counts, live task cards, translated errors, failed routing, late tool receipts, and retrying a submission after its response is lost.

With the API, Worker, valid model key and Chrome available, point the browser acceptance script at a **fresh test workspace**. It creates real tasks and uses the admin password from the environment:

```sh
uv run python tests/acceptance.py http://127.0.0.1:5184
```

The browser check logs in, inspects the initial Agent and tool catalog, and checks a conversation against its model receipt. The earlier weather and public README adapters are historical test fixtures.

### Workspace branding

Login, navigation and the favicon use the original Super Agent mark from `src/agentos/static/images/super-agent.svg`. The workspace serves its own assets and uses the system sans-serif stack. The [workspace branding specification](openspec/specs/workspace-branding/spec.md) defines the colour roles, gradients and responsive type sizes implemented in `src/agentos/static/workspace.css`.
