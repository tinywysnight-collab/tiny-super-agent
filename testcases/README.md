# Manual end-to-end acceptance

Use this index to find a change's manual casebook and start an isolated workspace. The published casebook is a full copy of the `testcases.md` in its change directory. When a case cites a file such as `testcases/model_fixture.py`, resolve that path from the repository root. A casebook describes what to try. The change's `verification.md` records what actually ran.

## Active changes

No active changes.

## Archived changes

| Change | Manual casebook | What to observe |
| --- | --- | --- |
| enable-approved-sandbox-https | [Approved HTTPS, public JSON and sandbox projects](enable-approved-sandbox-https.md) | HA-01 through HA-05 cover profile availability, GitHub and package isolation and Worker DNS. JF-01 through JF-03 check safe JSON and real weather. SP-01 and SP-02 exercise the collapsible project sidebar on desktop and phones. |
| add-image-generation | [Built-in Gemini image generation and multi-turn editing acceptance](add-image-generation.md) | IG-01 through IG-07 cover Gemini `kind="image"` connection locking and idle-session `stage="image_gen"` pinning, dynamic `generate_image` exposure and reserved wire names, text-to-image and `media_rejected` vs `media_fallback_incompatible` paths, outbound `input_media` gating and multi-Agent producer isolation, `RunBudget`/token metering with `imageSize`-only retries and hook-driven failover, `15 MiB` exports and `role='export'`-only inline previews, and the standard `image-gen` Skill with bilingual preview controls. |
| simplify-sandbox-controls | [Sandbox controls and Worker web access](simplify-sandbox-controls.md) | SC-01 through SC-14 cover single-switch Agent sandbox grants, simplified new-thread defaults and explicit shared confirmation, idempotent reassignment and deterministic retained history recovery, published download attribution without waking compute, bilingual run activity and fenced `sandbox_phase` reconciliation, and opt-in Worker `google_doh` DNS with bounded failure reasons. |
| add-native-model-protocols | [Native model protocols acceptance](add-native-model-protocols.md) | MP-01 through MP-06 cover connection-scoped OpenAI/Anthropic/Gemini protocols and credential isolation, retired Agent `api_compatibility` without version drift, reasoning bounds and isolated signature/ID replay with NULL-safe usage, native multimodal delivery and fallbacks, 30s retry windows vs cross-Worker quota cooldowns, and CJK-adjacent streaming credential redaction. |
| add-sandbox-workspaces | [Sandbox workspace acceptance](add-sandbox-workspaces.md) | SW-01 through SW-14 cover execution grants, PPTX generation and validation, project files, handoff, recovery, isolation, queue compatibility and the persistent package cache. |
| consolidate-current-specs | [Consolidate current specifications and repository guides](consolidate-current-specs.md) | CS-01 through CS-03 cover main-spec alignment (`general-purpose` subagents, `mention_agent(wait=true)` `v1 -> v2` model-binding preservation, PostgreSQL contention, usage indicators, administrator-only Agent edits), clean-checkout link and `.gitignore` verification, CLI-vs-offline import admission docs, and two-phase Verify/Archive strict OpenSpec validation |
| slim-model-fenced-saver-and-store-modules | [Slim model facade, lease-fenced checkpoint saver, and modular Store](slim-model-fenced-saver-and-store-modules.md) | SL-01 through SL-05 cover direct `AgentOSChatOpenAI` + `ScopeModel` middleware execution and JSON-to-SSE gateway normalization, atomic `FencedAsyncPostgresSaver` lease fencing without `O(N)` branch cloning, `checkpoint_write_journal` rollback vs `POST /api/tasks/{task}/rerun` and legacy `branch_thread_id` resumption, `agentos import-sqlite` retirement with `origin = 'import'` compatibility, and 7-module `Store` decomposition |
| refactor-native-deepagent-runtime | [Native DeepAgents runtime, security hardening, and capability groups](refactor-native-deepagent-runtime.md) | ND-01 through ND-10 cover wheel upload limits and isolated plugin subprocesses, dial-pinned MCP/OAuth SSRF and RFC 8414 validation, login rate limiting, lease-fenced write reservations, native `ChatOpenAI` streaming and per-scope middlewares, unified tool lifecycle and MCP web search, `peer_waits`-aware `stage_plan`, five system capability groups, single-mode active Watchdog, and bilingual localization |
| enable-persistent-test-ingress | [Persistent test ingress](enable-persistent-test-ingress.md) | PI-01 through PI-03 cover slot reuse, unexpected occupants, automatic route discovery and cleanup with stable development access |
| replace-specialist-delegation-with-mention-wait | [Peer waits and specialist retirement](replace-specialist-delegation-with-mention-wait.md) | PW-01 through PW-16 cover handoffs, ordered waits, member actions, recovery, access, history and pinned specialist compatibility |
| deploy-agentos-to-kubernetes | [Kubernetes release](deploy-agentos-to-kubernetes.md) | K8-01 through K8-11 cover image import, workspace retention, ingress and access, Worker scaling, recovery, managed plugins, rollback, runtime checks and namespace isolation |
| add-multi-agent-threads | [Multi-Agent threads](add-multi-agent-threads.md) | MAT-01 through MAT-12 cover roster permissions, routing, staged work, independent waits, shared files, recovery and live traces |
| read-pdf-text-and-simplify-tool-selection | [PDF reading and tool selection](read-pdf-text-and-simplify-tool-selection.md) | Model upload permissions, routing, PDF delivery and recovery, privacy and visible system tool grants |
| improve-general-agent-tools | [General Agent tools](improve-general-agent-tools.md) | GT-01 through GT-22, 23-tool system catalog and version isolation, dial-pinned public web fetch and offline IANA time, message attachments and multimodal revision gating, atomic multi-file patches and immutable exports, scoped tool/context/history/compaction operations, interruptible waits and owner-confirmed renames, endpoint-bound MCP resources and validated image outputs, and lease-fenced crash recovery |
| add-watchdog | [Watchdog V1](add-watchdog.md) | WD-01 through WD-16, rollout modes, per-Agent ceilings, virtual scope checks, repetition and cycle rules, safe pause and localized recovery, checkpoint rerun reconciliation, Worker supervision metrics, pruning-resilient Trace Explorer filters and read-only rule replay |
| sync-github-task-status | [GitHub status and execution reports](sync-github-task-status.md) | GH-01 through GH-05, independent status, historical reconciliation, run comparison and model steps |
| add-observability | [Observability](add-observability.md) | OBS-01 through OBS-06, trace retention, live streaming, redaction, Worker health, metrics and OTLP export |
| add-trace-explorer | [Trace explorer](add-trace-explorer.md) | TE-01 through TE-04, task grouping, authorized trace links, comparison and resolved questions |
| add-web-search | [Built-in web search](add-web-search.md) | WS-01 through WS-08, version grants, source filtering, weather, local time, optional proxy routing, failure recovery, streaming responses, PostgreSQL plugin upgrades and offline time zones |
| migrate-to-postgresql | [PostgreSQL storage and SQLite migration](migrate-to-postgresql.md) | PGM-01 to PGM-05, dedicated non-`public` `agentos` schema enforcement, `test`/`dev`/`uat` isolation, `FOR UPDATE SKIP LOCKED` and post-lock lease fencing, UTC monthly `run_events` partitioning with online `DETACH CONCURRENTLY`, stateless `AsyncPostgresSaver` checkpoints, and lossless `agentos import-sqlite` cutover |
| add-github-polling-channel | [GitHub polling channels](add-github-polling-channel.md) | GPC-01 to GPC-05, read-only GitHub polling channels, YAML identity/role mapping, canonical PR/Issue threads, sequential `@mention` deferral and retired personal PR Sync |
| add-github-review-mcp | [GitHub Review MCP](add-github-review-mcp.md) | GRM-01 to GRM-10, stateless PAT passthrough, strict schema validation, serialized-budget pagination, pinned-blob cache isolation, snapshot drift detection and AgentOS integration |
| separate-admin-and-personal-settings | [Separate admin governance and Personal Settings](separate-admin-and-personal-settings.md) | `admin` vs `plugin_admin` roles, grouped navigation, read-only member views, `workspace_bearer` MCP, TOCTOU protection, receipt snapshots and `#settings` |
| slim-native-deep-agent | [Slim native Deep Agents runtime](slim-native-deep-agent.md) | Streaming reasoning, atomic budgets, isolated `/skills/` and `/mcp-tools/` mounts, in-process subagents, `/verify` rubric, 3-way write safety, Markdown and checkpoint rerun |
| configure-reasoning-and-api-compatibility | [Reasoning and API compatibility](configure-reasoning-and-api-compatibility.md) | Agent defaults, per-turn effort, provider rejection and bilingual drafts |
| refine-workspace-ui | [Workspace controls and identity](refine-workspace-ui.md) | Accessible actions, shared conversation colors, model selection and localized activity |
| redesign-mcp-connections | [Connections management](redesign-mcp-connections.md) | Bilingual server registration, in-button discovery progress, results and draft preservation |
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

1. From the repository root in terminal A, start a fresh QA workspace inside an isolated disposable schema in PostgreSQL `agentos_test` (never `public`, and leaving `agentos_dev` and `agentos_uat` untouched). The commands below use zsh and an available port, 5194. Give each account its own test password when prompted. Leave this terminal open.

   ```zsh
   uv sync --locked
   export AGENTOS_QA_SCHEMA="qa_$(date +%s)"
   export AGENTOS_DB="postgresql:///agentos_test?options=-csearch_path%3D${AGENTOS_QA_SCHEMA}"
   export AGENTOS_CREDENTIAL_KEY="$(uv run python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
   export AGENTOS_USER=owner AGENTOS_HOST=127.0.0.1 AGENTOS_HTTPS=0
   read -rs 'AGENTOS_PASSWORD?Choose a QA owner password: '
   export AGENTOS_PASSWORD
   uv run agentos init
   uv run agentos add-member teammate
   uv run agentos add-member outsider
   printf 'export AGENTOS_DB=%q AGENTOS_CREDENTIAL_KEY=%q\n' "$AGENTOS_DB" "$AGENTOS_CREDENTIAL_KEY"
   uv run agentos serve --port 5194
   ```

2. In terminal B, from the same repository, paste the `export AGENTOS_DB=...` line printed by A, then start one Worker. For wheel distribution, use the managed Worker instructions in that casebook. Use the same database DSN and settings on every restart. A Worker can normally be stopped with Ctrl+C between runs. A case that simulates a sudden disconnect has its own instructions.

   ```zsh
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
