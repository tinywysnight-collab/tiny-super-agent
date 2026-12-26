# Manual end-to-end acceptance

Use this domain-organized catalog to find active manual casebooks for the current product baseline and start an isolated workspace. Top-level `testcases/` is the **living** manual QA directory: superseded duplicate guides are retired from `testcases/` and remaining guides are refreshed when product capabilities evolve, while every archived change retains its unmodified point-in-time snapshot at `openspec/changes/archive/YYYY-MM-DD-<change>/testcases.md` alongside its `verification.md` record. When a case cites a repository path such as `testcases/model_fixture.py` or `tests/mcp_fixture.py`, resolve that path from the repository root.

## Active changes

No active changes published yet.

## Living manual casebooks by product domain

Each domain matches the automated test classification (`workspace`, `models`, `tools`, `multi_agent`, `mcp_channels`, `sandbox`, `observability`, `k8s`). Run `uv run python scripts/qa.py affected` after code edits or `uv run python scripts/qa.py smoke --trace` for all eight deterministic full-stack Chrome E2E smoke journeys (inspecting the visual HTML report and Playwright traces at `dist/test-reports/latest/index.html`) so human QA focuses on real external providers, browser visual ergonomics, and cluster/container faults.

### 1. Workspace, Auth, Branding & Thread Sharing (`workspace`)

| Guide | Case IDs | Automated coverage | Manual / live focus |
| --- | --- | --- | --- |
| [Separate admin governance and Personal Settings](separate-admin-and-personal-settings.md) | Admin vs member | `tests/test_workspace.py`, `tests/test_plugin_api.py`, `tests/acceptance_ui.py` | Multi-profile browser checks across `owner` (`admin` / `plugin_admin`) and ordinary members on `#connections` vs `#settings` |
| [Sharing and live messages](share-workspace-messages.md) | `SHARE-01`..`SHARE-04` | `tests/test_shared_store.py`, `tests/test_shared_socket.py`, `tests/test_invite_api.py`, `tests/acceptance_ui.py` | Real multi-window WebSocket disconnect/reconnect (`Network -> Offline`) and live GLM-5.4 shared conversation flow |
| [Agent renaming](decouple-agent-display-names.md) | `NAME-01`..`NAME-05` | `tests/test_workspace.py`, `tests/test_route_recovery.py`, `tests/acceptance_ui.py` | Concurrent two-window rename + live `@mention` caret behavior and IME input preservation |
| [Workspace branding and conversation timeline](align-ui-with-super-agent-brand.md) | `BR-01`..`BR-14` | `tests/acceptance_ui.py` (`brand_views`, `brand_contrast_and_keyboard`) | Visual typography, palette, contrast ratios, and mobile (`375x667` / `390x844`) scroll ergonomics |
| [Workspace controls and identity](refine-workspace-ui.md) | UI controls | `tests/acceptance_ui.py` | Screen-reader / keyboard focus rings, shared avatar colors, and live elapsed-time activity indicators |

### 2. Model Protocols, Pricing, Reasoning & Image Generation (`models`)

| Guide | Case IDs | Automated coverage | Manual / live focus |
| --- | --- | --- | --- |
| [Native model protocols acceptance](add-native-model-protocols.md) | `MP-01`..`MP-06` | `tests/test_model_connections.py`, `tests/test_multi_protocol_runtime.py`, `tests/test_protocol_units.py`, `tests/test_reasoning_policy.py` | Real external OpenAI, Anthropic Messages, and Gemini Developer API endpoints, live reasoning tokens, and cross-protocol quota failover |
| [Optional model pricing and cache usage](configure-model-pricing-and-cache-usage.md) | Pricing & cache | `tests/test_metering.py`, `tests/test_deep_meter.py`, `tests/acceptance_ui.py` | Real provider cache-hit vs cache-miss billing inspection across English and Simplified Chinese |
| [Built-in Gemini image generation and multi-turn editing acceptance](add-image-generation.md) | `IG-01`..`IG-07` | `tests/test_image_generation.py` (with `tests/protocol_stub.py`) | Live Gemini Nano Banana (`gemini-2.5-flash-image` / `gemini-3-pro-image-preview`) visual fidelity, multi-turn reference editing, and `#image-zoom-dialog` inspection |
| [Reinvented runtime wrapper consolidation and protocol fixes](replace-reinvented-runtime-wrappers.md) | `RRW-01`..`RRW-05` | `tests/test_wheel_replacements.py`, `tests/test_multi_protocol_runtime.py`, `tests/test_image_generation.py`, `tests/test_observability.py` | Live Anthropic Extended Thinking continuations, Gemini `google-genai` image SDK, `/metrics` scrapes, RFC 6570 MCP templates, and `defusedxml` PPTX exports |
| [Prompt caching, event-driven push, and live chat streaming](optimize-prompt-cache-and-live-streaming.md) | `PCS-01`..`PCS-04` | `tests/test_prompt_cache_and_streaming.py`, `tests/test_shared_socket.py`, `tests/test_observability.py`, `tests/test_e2e_browser.py` | Live Anthropic `cache_control` hit rates, cross-process PostgreSQL `NOTIFY` push latency, `#messages #live-chat-stream` streaming UX, and `32 KiB` head+tail sandbox outputs |
| [Gemini Decision routing, sticky tool pre-unlock, and noise triage](integrate-gemini-decision-models.md) | `DM-01`..`DM-07` | `tests/test_decision_models.py`, `tests/test_model_connections.py`, `tests/test_channels.py`, `tests/test_watchdog_runtime.py` | Live Google AI Studio `gemini-decision-2` prefill latency, `#models` decision default EN/ZH UX, Turn-0 MCP pre-unlock cache stability, Watchdog semantic adjudication, and GitHub `@mention` ack filtering |
| [DoH transport pinning, Decision bounds, and multi-hop continuation fixes](fix-doh-transport-and-decision-residuals.md) | `DDR-01`..`DDR-06` | `tests/test_rescan_fixes.py`, `tests/test_decision_models.py`, `tests/test_model_connections.py`, `tests/test_sandbox_https_chart.py` | Live `minikube` Fake-IP + `google_doh` model/Decision calls, non-fatal fallback UI banners, `DM-6` lineage receipts, multi-turn `Auto` effort, and two-hop barrier reruns |
| [Context engineering, inline tool disclosure, and prompt-cache routing](enhance-context-engineering-and-prompt-cache.md) | `CEC-01`..`CEC-04` | `tests/test_prompt_cache_and_streaming.py`, `tests/test_decision_models.py`, `tests/test_context_and_conversation_tools.py` | Live Anthropic inline `tool_addition` prefix stability, OpenAI `prompt_cache_key` shard routing, `DM-4` `[Preserved Working State]` summaries, and Turn-0 `DM-8` skill hints |

### 3. Capability Groups, System Tools, Thread Files, Skills & Wheels (`tools`)

| Guide | Case IDs | Automated coverage | Manual / live focus |
| --- | --- | --- | --- |
| [Native DeepAgents runtime, security hardening, and capability groups](refactor-native-deepagent-runtime.md) | `ND-01`..`ND-10` | `tests/test_general_tools_catalog.py`, `tests/test_deep_runtime.py`, `tests/test_slim_review_regressions.py` | End-to-end 5-capability-group Agent editor UX, wheel size rejection, and live Exa MCP web search |
| [General Agent tools](improve-general-agent-tools.md) | `GT-01`..`GT-22` | `tests/test_context_and_conversation_tools.py`, `tests/test_thread_files_and_patch.py`, `tests/test_web_fetch_and_evidence.py`, `tests/acceptance_general_tools.py` | Interactive `/panel/state` fault exploration and live public `web_fetch` / CSV-to-report export journeys |
| [PDF reading and tool selection](read-pdf-text-and-simplify-tool-selection.md) | `MP-01`..`MP-08` | `tests/test_media_policy.py`, `tests/test_thread_files_and_patch.py`, `tests/acceptance_ui.py` | Real scanned vs embedded-text PDF uploads against live multimodal and text-only provider endpoints |
| [Built-in web search](add-web-search.md) | `WS-01`..`WS-08` | `tests/test_web_search.py` | Live Exa MCP search citations, Open-Meteo geocoding disambiguation, and `AGENTOS_WEB_SEARCH_PROXY` egress |
| [Workspace skills](publish-agent-skills.md) | Skills ZIP | `tests/test_skills.py`, `tests/acceptance_mcp_skills.py` | macOS Finder ZIP drag-and-drop preview, release pinning across Agent versions, and live progressive `SKILL.md` reading |
| [Wheel distribution](distribute-tool-wheels.md) | `WHEEL-01`..`WHEEL-07` | `tests/test_plugin_api.py`, `tests/test_worker_plugins.py`, `tests/test_rollouts.py`, `tests/acceptance_tool_wheels.py` | Multi-terminal `SIGSTOP`/`SIGCONT` managed Worker rollout, offline catch-up, and open-editor live catalog updates |
| [Scoped execution instructions](scope-github-tool-instructions.md) | `INS-01`..`INS-05` | `tests/test_scoped_instructions.py` | Live model adherence to combined Agent instructions, bound Skill procedures, and per-server MCP guidance |
| [60ms streaming, HITL tool approval, and read-only Plan mode](add-tool-approval-plan-mode-and-fast-streaming.md) | `SHP-01`..`SHP-05` | `tests/test_hitl_and_plan_mode.py`, `tests/test_prompt_cache_and_streaming.py`, `tests/test_e2e_browser.py` | Live `60ms` tool pills & Markdown deltas, batched `Approve / Edit JSON / Reject` review cards, and `Plan` -> **Approve & Execute Plan** EN/ZH UX |
| [Long-term memory and hybrid semantic retrieval](add-long-term-memory-and-semantic-retrieval.md) | `LTM-01`..`LTM-06` | `tests/test_long_term_memory.py`, `tests/test_e2e_browser.py` | Live Google AI Studio `gemini-embedding-001` & OpenAI `text-embedding-3-small` `768d` vectors, cross-thread `/memory/` & `search_history` `RRF`, `DM-9` compaction consolidation, and bilingual `#memory` governance |

### 4. Router, Subagents, Multi-Agent Threads, Peer Waits & Checkpoints (`multi_agent`)

| Guide | Case IDs | Automated coverage | Manual / live focus |
| --- | --- | --- | --- |
| [Multi-Agent threads](add-multi-agent-threads.md) | `MAT-01`..`MAT-12` | `tests/test_multi_agent_threads.py`, `tests/acceptance_multi_agent.py` | Three-Worker live parallel reasoning streams in `#thread/<id>`, War Room roster UX, and `/shared/` collaboration |
| [Peer waits and specialist retirement](replace-specialist-delegation-with-mention-wait.md) | `PW-01`..`PW-16` | `tests/test_peer_scenarios.py`, `tests/test_delegation_runtime.py`, `tests/test_delegate_configuration.py` | Interactive `mention_agent(wait=true)` diamond/ordered barriers, human preemption, and historical specialist compatibility |
| [Slim model facade, lease-fenced checkpoint saver, and modular Store](slim-model-fenced-saver-and-store-modules.md) | `SL-01`..`SL-05` | `tests/test_checkpoint_rerun.py`, `tests/test_engine_checkpoint.py`, `tests/test_postgresql_storage.py` | Multi-Worker lease loss mid-checkpoint rollback (`checkpoint_write_journal`) and `Rerun from checkpoint` UX |
| [Runtime consistency and security hardening](harden-runtime-consistency-and-security.md) | `RCS-01`..`RCS-06` | `tests/test_runtime_security_hardening.py`, `tests/test_workspace.py`, `tests/test_observability.py` | Subagent crash-takeover deduplication, `MultiFernet` rotation, cross-replica login throttling, SSRF/OAuth guards, and CSP inspection |
| [Post-hardening defect fixes and slim wrappers](fix-rescan-defects-and-slim-wrappers.md) | `RD-01`..`RD-08` | `tests/test_rescan_fixes.py`, `tests/test_e2e_browser.py`, `tests/test_kubernetes.py` | Intra-turn read-write barriers, continuation reruns, UTC wall-clock login throttles, pinned-issuer OAuth SSRF, boundary redaction, and `NetworkPolicy` isolation |
| [Post-Rev21 runtime, Plan-mode, compaction, and trace bug fixes](fix-post-rev21-runtime-and-trace-bugs.md) | `P21-01`..`P21-04` | `tests/test_post_rev21_bugfixes.py`, `tests/test_hitl_and_plan_mode.py`, `tests/test_e2e_browser.py` | Tool approval guard on plain messages, Plan-mode pause/MCP/`stage_plan` barriers, two-cycle compaction & Turn-0 `DM-8` hints, live-auth fencing, and `[endpoint]?query` redaction |
| [Post-Rev23 memory privacy, security, and runtime bug fixes](fix-post-rev23-memory-security-and-runtime-bugs.md) | `P23-01`..`P23-05` | `tests/test_post_rev23_bugfixes.py`, `tests/test_long_term_memory.py`, `tests/test_decision_models.py`, `tests/test_kubernetes.py` | Private-to-shared transition & trace scrubbing, shared/Channel `search_history` intersection, gzip bomb defense, native `openai.AsyncOpenAI` embeddings, lease-fenced atomic `/memory/` & `apply_patch`, `DM-9` `google.genai` schema, and `#memory` race guards |

### 5. Streamable HTTP MCP, GitHub Review MCP & Polling Channels (`mcp_channels`)

| Guide | Case IDs | Automated coverage | Manual / live focus |
| --- | --- | --- | --- |
| [HTTP MCP connections](add-http-mcp-connections.md) | `MCP-01`..`MCP-09` | `tests/test_mcp_connections.py`, `tests/test_mcp_resources_and_images.py`, `tests/acceptance_mcp_skills.py` | Live hosted `https://api.githubcopilot.com/mcp/` OAuth callback, personal bearer isolation, and Worker swap mid-consent |
| [GitHub Review MCP](add-github-review-mcp.md) | `GRM-01`..`GRM-10` | `tests/test_mcp_connections.py` | Live GitHub REST PAT passthrough, large PR diff pagination, and snapshot drift checks |
| [GitHub polling channels](add-github-polling-channel.md) | `GPC-01`..`GPC-05` | `tests/test_channels.py` | Live GitHub repository PR/Issue feed polling, `channel-map.yaml` hot-reload, and `@trigger` inbound runs |
| [GitHub status and execution reports](sync-github-task-status.md) | `GH-01`..`GH-05` | `tests/test_channels.py`, `tests/test_trace_explorer.py` | Live GitHub Open/Closed/Merged badge transitions across Router, Tasks, Conversation tree, and Trace Explorer |

### 6. OpenSandbox Workspaces, Simplified Controls & Approved HTTPS (`sandbox`)

| Guide | Case IDs | Automated coverage | Manual / live focus |
| --- | --- | --- | --- |
| [Sandbox workspace acceptance](add-sandbox-workspaces.md) | `SW-01`..`SW-14` | `tests/test_sandbox.py`, `tests/acceptance_sandbox.py` | Real minikube OpenSandbox + gVisor + Squid PVC lifecycle, `examples/pptx/` Chinese chart generation, and Microsoft PowerPoint / LibreOffice visual inspection |
| [Sandbox controls and Worker web access](simplify-sandbox-controls.md) | `SC-01`..`SC-14` | `tests/test_sandbox.py`, `tests/test_web_search.py`, `tests/test_web_fetch_and_evidence.py`, `tests/acceptance_sandbox.py` | Single-switch Agent sandbox UX, retained project History recovery, and real `AGENTOS_WEB_DNS_MODE=google_doh` resolution on synthetic-DNS networks |
| [Approved HTTPS, public JSON and sandbox projects](enable-approved-sandbox-https.md) | `AH-01`..`AH-05` | `tests/test_sandbox_https_chart.py`, `tests/test_sandbox.py`, `tests/test_web_fetch_and_evidence.py` | Minikube exact-host GitHub CONNECT proxy (`git clone` vs off-policy tunnel denial) and `#thread` inspector sandbox controls |

### 7. GenAI Traces, Trace Explorer, Metrics & Active Watchdog (`observability`)

| Guide | Case IDs | Automated coverage | Manual / live focus |
| --- | --- | --- | --- |
| [Observability](add-observability.md) | `OBS-01`..`OBS-06` | `tests/test_observability.py` | Live `150ms` Turn Trace Inspector waterfall, `/metrics` Prometheus/OpenMetrics scraping, and `AGENTOS_OTEL_LOG_DIR` shipping |
| [Trace explorer](add-trace-explorer.md) | `TE-01`..`TE-04` | `tests/test_trace_explorer.py`, `tests/acceptance_ui.py` | Cross-page 20-task **Compare tasks** / **Compare runs** inspection and trace ID deep-linking |
| [Watchdog V1](add-watchdog.md) | `WD-01`..`WD-16` | `tests/test_watchdog.py`, `tests/test_watchdog_enforcement.py`, `tests/test_watchdog_runtime.py`, `tests/acceptance_watchdog.py` | Real 10-minute healthy PR review (`WD-02`), 195-second slow stream (`WD-03`), and interactive `acceptance_watchdog.py --serve` recovery |
| [Model error diagnostics in traces](surface-model-error-diagnostics-in-traces.md) | `MED-01`..`MED-05` | `tests/test_observability.py`, `tests/test_multi_protocol_runtime.py`, `tests/test_decision_models.py`, `tests/test_image_generation.py`, `tests/test_trace_explorer.py`, `tests/test_e2e_browser.py` | Live upstream HTTP/transport/capability-downgrade/safety error cards in `#turn-trace-inspector`, gateway-host & `?key=` redaction, 30d/90d pruning, and EN/`zh-CN` failed-turn jump shortcut |
| [Cold-start Agent evaluations and sticky canary rollouts](add-eval-framework-and-canary-rollouts.md) | `EV-01`..`EV-06` | `tests/test_evals_and_rollouts.py`, `tests/test_e2e_browser.py` | 5 built-in cold-start seed packs, thread-ACL-enforced redacted trace harvesting, Worker-executed hermetic `pass@k` & `pass^k` A/B benchmarks with zero-output Gemini Decision `score`, sticky per-thread canary rollouts, 1-click historical rollback, error-spike auto-pause, and EN/`zh-CN` `#evals` / `#agent/<id>` UX |
| [Post-Rev25 evaluation and canary rollout hardening](fix-post-rev25-eval-and-rollout-bugs.md) | `EVFIX-01`..`EVFIX-05` | `tests/test_post_rev25_bugfixes.py`, `tests/test_evals_and_rollouts.py`, `tests/test_e2e_browser.py` | Claimability-gated Worker yield & orphan reaping, hermetic mutating/sandbox/image/MCP `recorded` replay, non-admin harvested thread-ACL & URL query/composite Bearer/`/memory/user/` redaction, non-closing multi-protocol rubric judge, and `#evals` / `#edit/<id>` state preservation |
| [Evaluation reproducibility, revision pinning, calibrated rubric judging, and external-write approval advisory](harden-eval-reproducibility-and-guardrails.md) | `EVR-01`..`EVR-04` | `tests/test_eval_reproducibility_and_guardrails.py`, `tests/test_e2e_browser.py` | Frozen `eval_runs.case_snapshots` & SHA-256 `suite_digest` across mid-run case edits/deletes, post-delete non-admin thread-ACL preservation, explicit & bound `model_revision` pinning (`pinned_model_revision_unavailable`), low-confidence Decision judge escalation & fail-closed `inconclusive` rubric verdicts, and bilingual `#new`/`#edit/<id>` external-write approval advisory |

### 8. Kubernetes Release & Persistent Test Ingress (`k8s`)

| Guide | Case IDs | Automated coverage | Manual / live focus |
| --- | --- | --- | --- |
| [Kubernetes release](deploy-agentos-to-kubernetes.md) | `K8-01`..`K8-11` | `tests/test_kubernetes.py` | Real minikube image build/load, Helm install/upgrade/rollback, Worker scaling, gVisor RuntimeClass probes, and `test-1`..`test-10` slot isolation |
| [Persistent test ingress](enable-persistent-test-ingress.md) | `PI-01`..`PI-03` | `tests/test_kubernetes.py` | Live Traefik dynamic ingress discovery across reusable minikube test slots while `dev.agentos.test` remains undisturbed |
| [Manual casebook hygiene and domain index](reorganize-domain-testcases.md) | `RDT-01`..`RDT-03` | `tests/test_image_generation.py -k testcases` | Archive preservation, retired-command hygiene scan, and 8-domain Markdown link integrity |
| [Visual tiered QA runner and full-stack browser E2E suite](add-visual-tiered-qa-runner.md) | `VQA-01`..`VQA-04` | `tests/test_qa_runner.py`, `tests/test_e2e_browser.py`, `scripts/qa.py` | 8-Domain × 4-Tier pytest taxonomy, module-scoped Chrome E2E smoke with Playwright traces/screenshots, `git diff` impact runner, and self-contained HTML report |

> **Historical archives**: Superseded early casebooks (such as the initial SQLite MVP, retired `github_readme`/`weather_lookup` demo tools, configurable workspace specialists, `import-sqlite` cutover, and one-off spec audits) remain intact under `openspec/changes/archive/YYYY-MM-DD-<change>/testcases.md`.

## Set up a test workspace

1. From the repository root in terminal A, start a fresh QA workspace inside an isolated disposable schema in PostgreSQL `agentos_test` (never `public`, leaving `agentos_dev` and `agentos_uat` untouched). The commands below use zsh and free port `5194`. Give each account its own test password when prompted. Leave this terminal open.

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

2. In terminal B, from the same repository, paste the `export AGENTOS_DB=...` line printed by A, then start one Worker. For wheel distribution, use the managed Worker instructions in [distribute-tool-wheels.md](distribute-tool-wheels.md). Use the same database DSN and settings on every restart.

   ```zsh
   uv run agentos worker
   ```

3. Open [the QA workspace](http://127.0.0.1:5194/) and sign in as `owner`. The first sign-in in a fresh profile starts in English. Check that Router opens and **Agents** lists **General Agent** (granting all five `capability_groups` / 22 system tools). For a live GLM-5.4 case, use the server-side key configuration described in [README.md](../README.md). If doing a smoke test, ask General Agent `Reply READY.` and take your usage baseline after it completes.
4. For same-account checks, open two tabs in one browser profile. For cross-account checks, use separate profiles or a regular window and a private window. Give `outsider` a third independent profile. Verify the username in each account menu before recording evidence.
5. Start each independent run with the data named by its case. Note the initial task count and usage in **Tasks** for each affected account. To inspect a run, open its task thread and expand **Tool calls**, **Execution log**, and **Turn Trace Inspector**. Keep the original thread and label a rerun separately if a check fails.
6. Record a row per case or variation. Copy the thread URL, run or receipt IDs, Agent version, locale, actual observation, and **Pass**, **Fail** or **Not run**. Redact cookies, passwords and provider keys from any screenshots or logs you share. After testing, stop only the QA processes you started and drop the disposable `$AGENTOS_QA_SCHEMA` schema in `agentos_test` once review is complete.

| Case ID / variation | Date, role and locale | Thread, Agent version, run or receipt | Observed result / evidence | Outcome |
| --- | --- | --- | --- | --- |
| | | | | |

## Control models and MCP services locally

Use the built-in local stubs when a case needs deterministic tool calls, multi-protocol streaming, image generation, MCP OAuth/bearer discovery, or fault injection without external network calls:

- **Multi-protocol & Gemini image stub (`openai` / `anthropic` / `gemini` + `:generateContent`)**: run `uv run python -m tests.protocol_stub --host 127.0.0.1 --port 18980` (see [add-native-model-protocols.md](add-native-model-protocols.md) and [add-image-generation.md](add-image-generation.md)).
- **Loopback HTTP MCP & GitHub Channel fixture**: run `uv run python tests/mcp_fixture.py --port 5190` and open `http://127.0.0.1:5190/` (see [add-http-mcp-connections.md](add-http-mcp-connections.md) and [add-github-polling-channel.md](add-github-polling-channel.md)).
- **Interactive terminal Chat Completions prompt (`testcases/model_fixture.py`)**:
  1. Stop the QA Worker in terminal B. From the repository root in terminal C run `uv run python testcases/model_fixture.py`. When it prints its local URL, run the following in B with the same `AGENTOS_DB`:

     ```zsh
     AGENTOS_MODEL_URL=http://127.0.0.1:5196/v1 AGENTOS_MODEL_KEY=manual-test uv run agentos worker
     ```

  2. Submit a task in the browser. Terminal C prints the requested model, JSON flag, and offered tools. Enter **one** response line per prompt:

     | Desired reply | Enter in terminal C |
     | --- | --- |
     | Plain reply | `say The notes are ready.` |
     | Ask for a city and wait | `calls [{"name":"ask_user","args":{"text":"Which city?","options":["Shanghai","Singapore"]}}]` |
     | Check weather via built-in search | `calls [{"name":"web_search","args":{"kind":"weather","query":"Shanghai"}}]` |
     | Check offline IANA clock | `calls [{"name":"current_time","args":{"zone":"Asia/Singapore"}}]` |
     | Fetch a public document | `calls [{"name":"web_fetch","args":{"url":"https://docs.python.org/3/library/zoneinfo.html"}}]` |
     | Endpoint failure | `http 503` |

  3. Stop B and C with Ctrl+C and restart the regular QA Worker in B when returning to live model cases.

The project workflow for drafting, verifying and publishing casebooks is in the [development guide](../AGENTS.md#manual-end-to-end-cases).
