# Project Discussion Log

## 2026-12-15 — Platform Roadmap: K8s Sandbox, Observability, and Configurable Workflows

### User Request
Following the PR #7 review comparison (MCP-only GLM-5.4 Max Skill v3/v4 vs. local independent review), the user proposed three platform evolution directions and asked whether they are feasible and how to design them:
1. **Platform Sandbox on K8s**: Add sandboxed code/test execution and deploy on Kubernetes — which virtualization layer should be used?
2. **Observability**: Make each turn's reasoning/inference visible to easily diagnose where an agent went wrong, plus broader monitoring needs.
3. **Configurable Workflows in UI**: Allow configuring workflows from the UI, starting simple (DSL or drag-and-drop).

### Analysis & Recommendations

#### 1. Platform Sandbox on Kubernetes (Virtualization & Security Boundary)
- **Hard security invariant**: Provider credentials (GitHub PAT / OAuth tokens) MUST NEVER enter the sandbox where untrusted PR code/tests run. Use a two-phase lifecycle:
  1. **Prepare phase (outside sandbox / trusted control plane)**: Fetch `base..head` code snapshot (scrubbing token-bearing remote URLs) and pre-hydrate dependency cache/base image without executing untrusted PR build scripts.
  2. **Execute phase (inside sandbox, network-disabled)**: Mount the snapshot into a network-isolated (`NetworkPolicy` egress deny / `--network=none`), credential-free sandbox and expose it via Deep Agents' native `CompositeBackend` / `SandboxBackendProtocol` (`read_file`, `grep`, `glob`, `execute`). Keep GitHub MCP focused on GitHub metadata (PR overview, comments, reviews, CI checks).
- **K8s Virtualization Options**:
  - **gVisor (`runsc`, `RuntimeClass: gvisor`) — Recommended default for Phase 1**: User-space kernel intercepting Linux syscalls; works on any standard cloud K8s VM without requiring nested virtualization/KVM; fast cold start (hundreds of ms, <200ms with warm pool); low memory overhead; native K8s Pod + `NetworkPolicy` + cgroup quotas. Trade-off: ~15–30% overhead on syscall/small-file heavy I/O, which is acceptable for Python `pytest`, `rg`, `git`, Node, and Go reviews.
  - **Kata Containers (Firecracker / Cloud Hypervisor, `RuntimeClass: kata-*`) — Recommended for strict multi-tenant / banking compliance**: True per-Pod microVM with dedicated Linux kernel and near-100% Linux compatibility. Trade-off: requires KVM (bare-metal nodes or cloud nested virtualization) and slightly higher cold-start/memory footprint (mitigated via warm pools).
  - **Raw Firecracker VM pool (e.g., E2B-style snapshots)**: Fastest snapshot restore, but higher custom orchestration cost outside standard K8s Pod primitives.
  - **Avoid plain `runc` containers**: Shared host kernel is insufficient isolation for executing untrusted PR code.
- **Platform abstraction**: Define a thin `SandboxProvider` interface so local dev can use Docker (`--network=none --read-only`) while K8s production switches cleanly between `gvisor` and `kata-*` via `RuntimeClass`.

#### 2. Observability (Per-Turn Inference & End-to-End Diagnostics)
- **Current baseline**: `run_events`, `model_calls` (token/cache/latency/cost counts), and `tool_calls` (args/results/status) already exist.
- **Key additions**:
  1. **Per-Turn Trace Inspector**: Persist per-turn `reasoning` / CoT output, normalized prompt/context delta, tool call arguments/results/durations, cache hit ratio, and budget state (stored in a dedicated trace table or compressed local artifact with TTL and credential redaction so SQLite stays lean). Surface a collapsible **Trace / Step Replay** drawer in the thread UI.
  2. **Hierarchical Span Tree (`trace_id` / `parent_span_id`)**: Correlate parent runs, SubAgents, Workflow nodes, sandbox commands, and grader steps in a timeline/waterfall view, using OpenTelemetry-compatible fields for optional future export (Langfuse / Phoenix / OTel Collector).
  3. **Run Comparison / Eval Replay**: Side-by-side comparison of two runs on the same task/PR (turns, tokens, cache hit rate, failed tool calls, latency, cost, and final output diff) to replace ad-hoc SQL/CSV scripts.
  4. **Operational & Safety Redaction**: Automatic scrubbing of bearer tokens/secrets from traces and configurable retention TTL.

#### 3. UI-Configurable Workflows (DSL-First, Progressive UI)
- **Core architecture**: Use a single immutable, versioned declarative **Workflow DSL (YAML/JSON)** as the source of truth; any visual editor is a projection over the same DSL.
  - **Phase 1**: Structured form + YAML DSL editor on the left, live read-only DAG topology preview on the right (picking existing Agents, Skills, model overrides, and sandbox toggles).
  - **Phase 2**: Upgrade the preview to an interactive drag-and-drop canvas reading/writing the exact same DSL.
- **Minimal v1 Primitives** (compiled directly onto native LangGraph `StateGraph` + existing SQLite Checkpointer to inherit interrupt/resume, rerun, unified budgets, and tracing):
  1. `agent`: Invoke a configured Agent version with input mapping and named output.
  2. `parallel`: Fan-out independent reviewers (e.g., Runtime/State, Security/Auth, Spec/Tests) so each stays under ~40k context instead of a single 100k+ diluted context.
  3. `sequence`: Ordered stages (e.g., `Prepare Sandbox` → `Parallel Review` → `Verifier / Counterexample Check` → `Synthesize Report`).
  4. `condition` / `gate`: Branching or human-in-the-loop approval before high-impact actions.
- **Channel integration**: Extend GitHub Channels to target either an `agent` or a `workflow`.

### Suggested Implementation Order
1. **Observability v1** (Per-Turn Trace + reasoning/tool replay UI) — lowest cost, immediately accelerates debugging of skills, workflows, and sandboxes.
2. **Workflow v1** (Declarative DSL + topology preview + LangGraph execution for `sequence`/`parallel`/`agent`) — immediately enables parallel review + independent verification to cut false positives.
3. **Platform Sandbox v1** (`SandboxProvider` + local Docker / K8s `gvisor` or `kata` + two-phase credential-free execution) — closes the final accuracy gap (repo-wide `rg`, dependency source inspection, `pytest` and counterexample execution).

### What Happened
- Recorded this architecture discussion in `DISCUSSIONS.md`. No code or OpenSpec changes were started yet.

### Open Decisions
- **K8s infrastructure (Updated 2026-12-15)**: User plans to run **local minikube on macOS** for development and verification.
  - **Decision / Recommendation**: Use **gVisor (`runsc`)** with `minikube --container-runtime=containerd` and a NetworkPolicy-enforcing CNI (`--cni=calico` or `cilium`), because Kata Containers requires `/dev/kvm` nested virtualization which is unavailable/unreliable inside macOS minikube VMs, whereas gVisor runs purely in user space on both arm64 and x86_64 Linux VMs. Keep `RuntimeClass` configurable (e.g., `AGENTOS_SANDBOX_RUNTIME_CLASS`) so production K8s clusters can switch between `gvisor` and `kata-*` with zero code changes.
- **Observability scope**: Keep traces self-contained inside AgentOS UI + SQLite/artifact storage first, or also emit OTel/Langfuse spans from v1?
- **Workflow v1 UI**: Confirm starting with DSL/form editor + live DAG preview before building full drag-and-drop editing.
- **Priority**: Confirm whether to tackle Observability, Workflow, or Sandbox first (and open an OpenSpec change for the chosen milestone).

---

## 2026-12-15 — Multi-Agent Group Chat (Agents Collaborating in a Shared Thread)

### User Request
The user asked whether multiple Agents can chat together in a shared room/thread — e.g., the user posts in a group thread "A do X, then B do Y", and B can see A's reply and continue from it.

### Analysis & Recommendations
- **Feasibility & Fit**: Fully feasible and aligns naturally with AgentOS's existing `tasks` / `runs` / `messages` / WebSocket architecture.
  - Differs from **SubAgent** (background black-box delegation hidden behind a lead Agent) and **Workflow** (predefined DAG for repeatable automation): **Group Chat** is ad-hoc, transparent, human-in-the-loop multi-Agent collaboration in one timeline.
- **Four Essential Guardrails**:
  1. **Turn Scheduling & Loop Prevention**: Start with explicit `@Agent` routing (including ordered handoff queues like `@A ... then @B ...` and later optional Agent-to-Agent `@mention` handoff) with a strict `max_hops` cap (e.g., 3–5 autonomous turns per user prompt) and immediate cancellation when a human posts a new message.
  2. **Speaker Attribution in LLM History**: When Agent B runs, Agent A's prior replies MUST be presented as attributed speaker messages (e.g., `[Agent A]: ...` in user/group context), NOT as B's own `assistant` turns, to prevent role confusion.
  3. **Shared Transcript vs. Isolated Internals**: Share the visible group messages (and optional shared sandbox workspace), while keeping each Agent's instructions, skills, model, MCP permissions, and raw intermediate tool traces isolated so Agent A's 80k tool logs do not pollute Agent B's context.
  4. **Minimal Data Model Evolution**: Move execution binding from a single thread-wide `(agent_id, version)` to per-run `(agent_id, version)` (plus thread participant list) so one thread can host multiple Agents while reusing existing sequential `runs`, permissions, metering, and WebSocket push.
- **Phased Rollout**:
  - **Phase 1**: Multi-Agent thread where users can `@AgentA` / `@AgentB` (sequentially or queued in one prompt), each seeing prior visible replies with clear speaker labels.
  - **Phase 2**: Controlled Agent-to-Agent `@mention` autonomous handoff with `max_hops`, budget enforcement, and human interruption.

### What Happened
- Appended multi-Agent group chat design notes to `DISCUSSIONS.md`. No code changes started yet.

### Open Decisions
- Decide whether multi-Agent group chat should be combined with or sequenced alongside Observability, Workflow, and K8s Sandbox.

---

## 2026-12-15 — Observability Deep-Dive & DeepSeek Super-Agent Watchdog

### User Request
Discuss the Observability design in detail, and check what DeepSeek's Super-Agent architecture says about the **Watchdog** mechanism and whether AgentOS can adopt it.

### Research Findings: DeepSeek Super-Agent Watchdog
- **Source**: DeepSeek Harness team's architectural paper *"Exploring Super-agent Design: Towards a More Autonomous Agent System"* and open-source research prototype `dsh-superagent-prototype`.
- **Concept**: Traditional process health checks only verify liveness ("is the worker alive?"), whereas autonomous agents frequently enter **"alive but stuck/drifting"** states (repeating failing commands, searching the wrong path, or burning tokens in unproductive loops). DeepSeek proposes a three-part hierarchy: **Router** (channel event intake & admission matrix) + **Isolated Workers** + **Watchdog** (an independent out-of-band supervisory session scheduled periodically to judge whether workers are making real progress, attempt self-healing/nudges, or escalate plain-language summaries to humans).
- **Implementation status in DeepSeek's repo**: DeepSeek's public prototype notes that the Watchdog is a theoretical/future architectural component rather than a completed implementation in `dsh-superagent-prototype`.

### How AgentOS Can Adopt & Improve Watchdog + Observability Together
Observability and Watchdog share the exact same underlying turn-trace data layer (Observability renders it for humans; Watchdog consumes it for automated guardrails):

1. **Leverage Existing Wire Signals Currently Discarded**:
   - `src/agentos/model_stream.py` and `src/agentos/deep_model.py` already parse `reasoning_content`, intermediate assistant `content` on tool-calling turns, fine-grained streaming timings (`first_data_ms`, `first_reasoning_ms`, `last_reasoning_ms`, `first_content_ms`, `last_output_ms`), cache hit counts, and `model_attempt_failed` events, but `reasoning_content` and prompt deltas are not persisted for UI inspection.
2. **Three-Layer Observability Design**:
   - **Layer 1 — Structured Turn Traces + Separate Payload Storage**: Record per-turn metadata (`run_id`, `turn_index`, `stage`, `parent_span_id`, token/cache stats, latency breakdown, tool call refs, anomaly flags) in SQLite, while storing large text payloads (`reasoning_content`, new context delta, full tool payloads) in a separate trace store (`workspace.traces.sqlite3` or compressed per-run JSONL) with automatic secret redaction and retention TTL.
   - **Layer 2 — Thread Trace Inspector UI**: Collapsible per-run waterfall/timeline drawer in `#thread/<id>` highlighting anomalies (failed tools, empty/repeated calls, cache-hit drops, >60s turns, SubAgent/Grader branches) and showing `Context Delta → Reasoning → Tool Calls & Outputs → Usage/Timing` per turn, plus live WebSocket status while running.
   - **Layer 3 — Run Comparison**: Side-by-side comparison of two runs (turns, cached/uncached tokens, latency, tool failures, cost) directly in the UI.
3. **Two-Tier Pragmatic Watchdog for AgentOS**:
   - **Tier 1 — Zero-Token Deterministic Watchdog (Immediate high ROI)**: Out-of-context rules inspecting turn traces after each step:
     - *Repeated / Empty Tool Loop* (e.g., calling virtual-FS `grep`/`glob` repeatedly with empty `{}` when no local workspace is mounted, or repeating identical failing arguments >= 3 times);
     - *Token Stagnation* (burning high input tokens across N turns without new tool progress or todo advancement);
     - *Action*: Inject a tail-appended `[Watchdog Notice]` on the next turn (same cache-preserving pattern as `BudgetNoticeMiddleware`) to nudge the model first; if the loop persists, pause early (`paused_by_watchdog`) preserving the LangGraph checkpoint before burning the full 2M-token budget.
   - **Tier 2 — Lightweight Model Watchdog (Out-of-band session for long/async runs)**: Periodic or Tier-1-triggered check using a fast/cheap model over `(original goal + compressed recent turn reasoning/tool summary)` to classify `healthy | looping | drifted | blocked` and either inject a corrective hint or pause and post a concise human-readable diagnosis card.

### What Happened
- Researched DeepSeek Super-Agent's Watchdog, inspected existing streaming/metering hooks in `src/agentos/deep_model.py`, `src/agentos/model_stream.py`, and `src/agentos/execution_log.py`, and recorded the combined Observability + Watchdog design in `DISCUSSIONS.md`.

### Open Decisions
- Confirm v1 scope for Observability + Watchdog: e.g., start with **Turn Trace persistence + UI Trace Drawer + Tier-1 Deterministic Watchdog**, leaving Tier-2 LLM Watchdog and external OTel export as v2.

## 2026-12-15 — DeepSeek's description of Watchdog

The user clarified that AgentOS has no Watchdog implementation and asked how DeepSeek describes it in the Super-agent documentation.

Section 6 of the [DeepSeek Harness article](https://mp.weixin.qq.com/s/_2kC-fXw7UjneZSrsC9CVQ), checked through [a Chinese reproduction](https://guobug.github.io/posts/2026/11/01/deepseek-harness-super-agent-architecture/) and [a bilingual reproduction](https://aiday.qingxai.com/blog-exploring-super-agent-design), places an independent, tool-enabled agent session outside the Router and Worker layers. Scheduled messages drive its checks. It handles infrastructure faults, uses a model to assess progress against the overall goal, intervenes when needed and rechecks transient failures until recovery. Maintainers can ask it to diagnose faults or change prompts and trigger rules while the system runs.

Correction to the earlier implementation claim above — the [prototype README](https://github.com/deepseek-ai/dsh-superagent-prototype#readme) only says some designs are omitted. The nine numbered documents do not name a Watchdog. The [execution guide](https://github.com/deepseek-ai/dsh-superagent-prototype/blob/main/docs/003-execution.md#failure-and-recovery) describes retries and restart recovery. The two tiers and repeat thresholds above are AgentOS ideas. No implementation was requested or started. AgentOS scope remains open.

---

## 2026-12-15 — Why Empty Virtual-Filesystem `grep`/`glob` Calls Recurred in PR #7 on Slim

### User Request
Record why the PR #7 review on `slim/native-deep-agent` made 6 empty `grep`/`glob` calls, how the earlier harness branch had previously addressed that class of problem, why it recurred after switching to Slim + `github-custom-mcp`, and the planned lightweight fix.

### Findings (Verified Against Checkpoints & Git History)
1. **What happened in PR #7 (`run 7a6c97b9`, thread `953bf511`)**:
   - Decoded LangGraph checkpoint writes confirmed 5 `grep` calls targeting unmounted repository paths (`mcp-servers/github-custom-mcp/tests/...` for `accept`, `github_unauthorized`, `== 401`, `401`, `event-stream`) and 1 `glob` call (`**/github_custom_mcp/auth.py`).
   - Stock `FilesystemMiddleware(backend=StateBackend())` silently returned `status="success"` with `"No matches found"` / `"No files found"` instead of a path-not-mounted error. The model treated the first four `"No matches found"` responses as genuine negative evidence across turns 11–14 before realizing in turn 14 (`"401" grep returns no matches... the tests directory isn't checked out locally`) and switching back to `read_repo_file`.
   - Separately, `framework_receipt` in `src/agentos/deep_execution.py` records `args={}` and `result={}` for framework tools (`framework=1`), hiding the queried paths/patterns in `workspace.sqlite3` unless the checkpoint blob is inspected.
2. **How the earlier harness branch (`codex/redesign-built-in-agent-harness`) had solved it**:
   - `OrderedFilesystem.save_view` (`page-large-tool-results` / `bound-review-evidence-loops`) unpacked single-line JSON payloads into multi-line searchable `/large_tool_results/` views plus `query_saved_result`.
   - `evidence_harness.py` only credited `read_file`/`grep` against registered `/large_tool_results/` handles (`self.aliases`) as real progress, classifying unmounted path searches as stale turns.
   - `run_guards.py` (`TurnPatterns`) warned after 2 stale/repeated turns (listing valid saved handles) and transitioned to `review_no_progress` synthesis after 3 stale turns.
3. **Why it recurred on `slim/native-deep-agent`**:
   - Slim intentionally removed `evidence_harness.py`, `run_guards.py`, and `OrderedFilesystem` in favor of stock `deepagents` `FilesystemMiddleware`.
   - `github-custom-mcp` bounds serialized responses to `<= 15,000` chars (`< 16,000` eviction threshold) so `/large_tool_results/` remained completely empty (`virtual files: []`), and its 6 tools have no code-search tool—leaving stock virtual-FS `grep`/`glob` exposed and returning silent false-negative `"No matches found"` on repository paths.

### Planned Lightweight Fix (Deferred Until Implementation)
- **Virtual-path guard in `MeteredFilesystemMiddleware.awrap_tool_call` (`src/agentos/deep_graph.py`)**: When no sandbox workspace is mounted, reject `grep`/`glob`/`ls`/`read_file` targeting non-existent paths outside `/skills/`, `/mcp-tools/`, `/large_tool_results/`, `/conversation_history/`, and existing `state["files"]` entries on the **first** call with an explicit recoverable error pointing to configured MCP repository tools instead of silent `"No matches found"`.
- **Framework tool observability**: Record sanitized query metadata (`path`, `pattern`, `offset`, `limit`, match status) on framework tool receipts/traces so SQLite and the upcoming Trace UI show what was queried without inspecting raw checkpoint blobs.
- **Longer-term search**: Add target-revision search via MCP or mount the PR snapshot directly inside the upcoming K8s/minikube `gVisor` sandbox.

### What Happened
- Documented the historical comparison, checkpoint evidence, recurrence cause, and planned lightweight fix in `DISCUSSIONS.md`. No runtime code modified.

---

## 2026-12-15 — Splitting Observability and Watchdog into Two Changes & OTel-Aligned Telemetry Catalog

### User Request
1. Split the work into two separate OpenSpec changes: build **Observability** first, and defer **Watchdog** to a second change after Observability is verified.
2. List the complete set of concrete observability metrics/signals.
3. Evaluate whether Prometheus is needed or whether AgentOS's own UI suffices (user prefers AgentOS's own UI if sufficient, while requiring strict OpenTelemetry compliance for future external time-series / telemetry backend integration).

### Key Technical Corrections & Architectural Decisions
1. **Separate OTel Metrics (Time-Series) vs. OTel Traces/Events (Per-Turn Inference)**:
   - Time-series databases (Prometheus / VictoriaMetrics) ONLY accept **low-cardinality aggregated numerical metrics** (`model`, `provider`, `agent_name`, `tool_name`, `error_type`). High-cardinality identifiers (`thread_id`, `run_id`, `call_id`, `file_path`) and text (`reasoning_content`, prompts) MUST NOT be placed in metric labels (cardinality explosion).
   - Per-turn reasoning, tool arguments/outputs, and step-by-step error diagnosis belong to **OTel Traces (`trace_id`, `span_id`, `parent_span_id`) + Opt-in GenAI Events**, which export to OTLP trace backends (Tempo / Jaeger / ClickHouse / Langfuse / Phoenix) rather than Prometheus.
2. **Do We Need Prometheus Now? No**:
   - AgentOS's own UI + SQLite can serve **both** the workspace-level aggregated monitoring view (computed from OTel-named columns/rollups) and the per-thread interactive Turn Trace Inspector without deploying Prometheus/Grafana.
   - By following official **OpenTelemetry GenAI Semantic Conventions (`gen_ai.*`)** and W3C `trace_id`/`span_id` formats from day one, adding an optional `/metrics` Prometheus scrape endpoint (for low-cardinality metrics) or an OTLP exporter (for spans/metrics) later requires zero schema redesign.
3. **Storage Guardrail**:
   - Keep `workspace.sqlite3` fast by storing only structured OTel span/metric columns there (or indexing spans cleanly) while storing large redacted text payloads (`reasoning_content`, per-turn `input_delta` rather than full repeated history, and sanitized tool I/O) in a dedicated `workspace.traces.sqlite3` with configurable retention TTL.

### Refined Scope for Change 1 (`Observability v1`)
- **Historical aggregate charts deferred to ClickHouse**: No need to build heavy historical analytics dashboards inside AgentOS UI since historical aggregations will come from ClickHouse via Fluent Bit JSONL ingestion.
- **Included in Change 1**:
  1. **Per-Run Traces & Events**: Capture OTel `gen_ai.*` Spans (Run → Turn `chat` → Tool `execute_tool`, including SubAgents, Grader, and sanitized framework tool args/empty-result flags) and redacted Payloads (`reasoning_content`, per-turn `input_delta`, tool I/O) into dedicated `workspace.traces.sqlite3` (with TTL) for the **in-thread Trace Drawer UI**, while optionally emitting identical OTel JSONL log lines for Fluent Bit → ClickHouse/OpenSearch.
  2. **Instantaneous State & Liveness Metrics**: Add a lightweight `worker_heartbeats` table so every `agentos worker` process (even without `AGENTOS_WORKER_ID`) reports liveness every 15s (stale after 45s), combined with live SQLite gauges (`queued`/`running`/`waiting` counts, `oldest_queued_seconds`, `expired_leases`, active `model_cooldowns`, `event_channels` health/lag/deferred backlog, and `uncertain` writes), exposed via **both** a live **Platform → Observability** status page in AgentOS UI and a standard read-only **`GET /metrics`** endpoint (scrapable by Prometheus or Fluent Bit `prometheus_scrape`).

### What Happened
- Refined Change 1 scope to focus on **Traces/Events + Instantaneous State & Liveness Metrics** (deferring heavy historical analytics charts to ClickHouse later). No OpenSpec change or runtime code created yet.




## 2026-12-15 — What OTel GenAI standardizes

The user asked whether OTel GenAI is a specification. I checked the [OpenTelemetry GenAI semantic conventions](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/README.md) and the [client inference conventions](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/client-inference.md). They define common names, meanings, types and units for spans, events and metrics. Capturing prompts and model responses is opt-in.

The conventions are in development. The earlier claim that future integration would require no schema changes was too strong. AgentOS can keep its local UI and storage, pin a revision when implementing telemetry and test the mapping to that revision. No version or exporter was selected and no runtime changes were made.

---

## 2026-12-15 — Worker Autoscaling Feasibility & Prerequisites on Kubernetes

### User Request
Can AgentOS support automatic Worker scaling (scale-up / scale-down)?

### Analysis & Architectural Prerequisites
- **Feasibility**: Yes — and the instantaneous queue gauges planned for Change 1 (`GET /metrics`: `queued` runs count and `oldest_queued_seconds`) are the exact signals needed to drive autoscaling.
- **Why Queue-Driven Scaling (KEDA) Instead of CPU HPA**:
  - AgentOS Workers are network-I/O bound (`await httpx` waiting on LLM SSE streams and remote MCP calls); CPU utilization often stays `< 5%` even when all Workers are saturated and 20 runs are queued.
  - On Kubernetes (including local `minikube`), **KEDA (Kubernetes Event-driven Autoscaling)** can scale the Worker Deployment directly from `queued` depth / queue wait age (e.g., 1 Pod per queued run up to `maxReplicaCount`) without building a custom scaler inside AgentOS.
- **Three Concrete Prerequisites to Handle Cleanly**:
  1. **Graceful Drain on Scale-Down (Protecting Long Runs)**: A PR review run takes 7–10 minutes (up to `max_run_seconds = 1800s`), whereas K8s defaults `terminationGracePeriodSeconds` to `30s`. `main.py` already stops claiming new runs on `SIGTERM` (`stop.set()`) while finishing the active `worker.once()`, so K8s Worker specs MUST set `terminationGracePeriodSeconds >= 1860` (and clean up `worker_heartbeats` on exit) so scale-down drains in-flight runs instead of `SIGKILL`-ing them mid-review.
  2. **Channel Polling Under Scale-to-Zero**: Currently every `agentos worker` starts `ChannelPoller.serve()` (safely serialized across replicas via `event_channels.lease`). Either keep `minReplicaCount: 1` so GitHub polling remains active when idle, or allow separating `ChannelPoller` into a lightweight single-replica poller role if Workers need true `0 -> N` scale-to-zero.
  3. **Database Concurrency Across Multi-Node K8s**: Single-node `minikube` can share a single-node PVC / `hostPath` SQLite (WAL mode) across multiple scaled Worker Pods for local validation, whereas multi-node production K8s autoscaling will require moving shared coordination/checkpoint storage from local SQLite files to PostgreSQL.

### What Happened
- Recorded Worker autoscaling design notes and the three operational prerequisites in `DISCUSSIONS.md`. No runtime changes made.

---

## 2026-12-15 — Updated Sequence: Migrate to PostgreSQL First, Then Observability, Then Watchdog

### User Decision
Keep `minReplicaCount >= 1` for Workers, and reorder the upcoming OpenSpec changes so AgentOS does not build new observability tables on SQLite only to rewrite them later:
1. **Change 1 — Migrate to PostgreSQL** (replace SQLite store and local SQLite checkpointer files with PostgreSQL).
2. **Change 2 — Observability** (per-turn OTel `gen_ai.*` traces/events in PG + optional JSONL log output for Fluent Bit, plus `worker_heartbeats`, live status UI, and `GET /metrics`).
3. **Change 3 — Watchdog** (built atop the verified Observability trace layer).

### Initial Technical Assessment for Change 1 (PostgreSQL Migration)
- **Timing advantage**: On `slim/native-deep-agent`, SQL usage is at its smallest footprint (13 Python modules + `schema.sql`, ~80% centralized in `store.py`).
- **Four scoping decisions proposed to user**:
  1. **PG-only vs. dual SQLite/PG**: Strongly recommend **PostgreSQL-only** (retiring SQLite support and updating `AGENTS.md` / specs accordingly) to avoid dialect-translation glue and unlock `FOR UPDATE SKIP LOCKED`, `JSONB`, and `AsyncPostgresSaver`.
  2. **Driver & Checkpointer**: Use `psycopg[binary,pool]>=3.2` + official `langgraph-checkpoint-postgres` (`AsyncPostgresSaver`), sharing a single driver stack across `Store` and LangGraph checkpoints (eliminating per-lease `.sqlite3` file copying on interrupt/rerun).
  3. **Dialect replacements**: `BEGIN IMMEDIATE` → standard transactions + `FOR UPDATE SKIP LOCKED` on `Store.claim` / `ChannelPoller._claim_channel`; implicit `rowid` → explicit `BIGSERIAL`; `json_extract`/`json_type` → `JSONB` operators; `?` / `INSERT OR IGNORE` / `BLOB` → `%s` / `ON CONFLICT DO NOTHING` / `BYTEA`.
  4. **Existing local data**: Decide whether a one-time `import-sqlite` helper is needed for local `.agentos/slim/workspace.sqlite3` configs/skills or whether fresh `agentos init` suffices.

### What Happened
- Updated the milestone sequence in `DISCUSSIONS.md` and presented the four PostgreSQL migration scoping decisions to align before creating the OpenSpec change.

### Follow-Up: User Decisions & MySQL vs. PostgreSQL Evaluation
- **Confirmed by user**:
  1. **Direct cutover**: Switch directly without maintaining a dual SQLite compatibility layer.
  2. **Three isolated databases**: Provision three separate databases — **`test`** (for automated `pytest` / acceptance suites), **`dev`** (for pre-archive development and verification), and **`uat`** (for post-archive stable runtime testing).
  3. **Migrate existing local SQLite data**: Provide a migration utility (`agentos import-sqlite`) to bring existing `.agentos/slim/workspace.sqlite3` model connections, skills, agents, MCP configs, channels, and history into the new database.
- **User question — Does MySQL support `FOR UPDATE SKIP LOCKED`, `JSONB`, and `psycopg`/LangGraph?**:
  - **SQL features**: MySQL 8.0+ natively supports `FOR UPDATE SKIP LOCKED` and binary-stored `JSON` (`->>'$.field'`), though indexing arbitrary JSON paths requires generated columns/functional indexes rather than PostgreSQL's general-purpose `JSONB` GIN indexes, and MySQL DDL causes implicit commits (non-transactional migrations).
  - **Driver & LangGraph Checkpointer gap (decisive factor)**: `psycopg` is PostgreSQL-only. Crucially, LangChain/LangGraph officially maintains **`langgraph-checkpoint-postgres` (`AsyncPostgresSaver`)** in lockstep with LangGraph releases, whereas **there is NO official LangGraph MySQL checkpointer** (only a third-party community port `langgraph-checkpoint-mysql` using `pymysql`/`aiomysql`/`asyncmy`). Choosing PostgreSQL avoids third-party checkpointer version drift or maintaining a custom MySQL `BaseCheckpointSaver`.
- **Pending final confirmation**: Confirm PostgreSQL (recommended unless target infrastructure strictly mandates MySQL-only) before creating the OpenSpec change.
- **Outcome (`2026-12-15`)**: User confirmed PostgreSQL and requested complete DB design documentation covering concurrency protection, declarative table partitioning, and deadlock prevention. Created and validated OpenSpec change [`migrate-to-postgresql`](openspec/changes/migrate-to-postgresql/proposal.md) (`proposal.md`, `specs/postgresql-storage/spec.md`, `specs/task-conversations/spec.md`, `specs/model-connections/spec.md`, [`design.md`](openspec/changes/migrate-to-postgresql/design.md), [`tasks.md`](openspec/changes/migrate-to-postgresql/tasks.md), and [`testcases.md`](openspec/changes/migrate-to-postgresql/testcases.md)). Awaiting user review and local PostgreSQL connection credentials/DSN before `apply`.



## 2026-12-15 — Starting parallel worktrees from one branch

The user asked how the current development flow uses worktrees and whether several can start from one branch. I checked `git worktree list`, `git status --short --branch` and `openspec status --change migrate-to-postgresql`. The only checkout was on `slim/native-deep-agent` at `e662522`. The PostgreSQL proposal and specs were present locally and untracked at the time of inspection.

[Git worktrees](https://git-scm.com/docs/git-worktree) can share a starting commit with separate branches or detached HEADs. Git normally allows only one checkout of a given branch. [Codex worktree mode](https://learn.chatgpt.com/docs/environments/git-worktrees) defaults to detached HEAD and can carry over local changes. A plain Git checkout starts from committed files. For AgentOS, independent work can proceed in parallel. Dependent changes need the prerequisite commits before integration testing. This was an explanation only. No worktree or branch was created and no workflow change was adopted.

### Follow-up on branch creation order

The user asked whether each task branch starts at the same HEAD and then gets its own worktree. I checked `git worktree add -h`. In the branch-based flow, `git worktree add -b <branch> <path> <commit>` creates the branch and checks it out in the new directory in one operation. The original checkout stays on its branch. No branches or worktrees were created. No action is pending.

### Follow-up on the example directory

The user asked what `../wt-pg` means. From the AgentOS repository root it names a sibling directory called `wt-pg`, an example path for the PostgreSQL worktree. I checked the working directory and confirmed that the example path does not exist. Nothing was created and no action is pending.

### Follow-up on worktree names

The user asked which part of the example names the worktree. Git identifies it by path. The directory is called `wt-pg` and the branch is called `codex/postgresql`. I checked `git help worktree` and `git worktree list --porcelain`. Only the original AgentOS checkout exists. No action is pending.

## 2026-12-15 — Review of the PostgreSQL migration proposal

The user requested a review of `feat/migrate-to-postgresql`. Both the branch and `release/baseline` pointed to `f34cead`. The [OpenSpec change](openspec/changes/migrate-to-postgresql/proposal.md) was untracked in the feature worktree with 0 of 7 tasks complete. This was a design review. I recommend revising the following items before implementation.

### Findings and regression cases

1. **P1 — Preserve the original workspace owner and Agent version.** The [import plan](openspec/changes/migrate-to-postgresql/design.md#L163) uses initialization followed by conflict skipping. [Initialization](src/agentos/store.py#L324) seeds fixed keys including `owner`, `general` and version 1. In a two-workspace SQLite simulation the three inserts were skipped, the original login failed and the bootstrap login succeeded. Create an empty schema without seed data, verify a repeat import represents the same source and reject conflicting data. PGM-05 should check source authentication, locale, Agent instructions and actual content, including a conflicting target with identical row counts.
2. **P1 — Preserve resumable state or stop before writing.** The [copy list](openspec/changes/migrate-to-postgresql/design.md#L164) omits `pending_routes` and `mcp_waits` and makes legacy checkpoints optional for waiting tasks. A synthetic failed route lost both candidates and went to General on retry when the snapshot was omitted. A failed event may also retain a reference to an unavailable SQLite checkpoint. Test a failed route, personal consent, parallel questions and failed-node rerun across the actual migration. For unsupported states, reject the import with an actionable preflight report. See [route recovery](tests/test_route_recovery.py#L10), [consent and question validation](src/agentos/store.py#L1230) and [failed checkpoint lookup](src/agentos/store.py#L1636).
3. **P1 — Protect the control state stored in run_events.** [Time-based pruning](openspec/changes/migrate-to-postgresql/design.md#L91) can remove the [pending questions](src/agentos/store.py#L944), attempt counters and failed checkpoints used by the runtime. Removing old events for a waiting run in a fixture reduced two questions to zero and a reply to the second returned `stale_question`. Move durable state out of expiring data or prevent pruning partitions with live dependencies. Test answering a previous-month question and rerunning a failed task after retention.
4. **P1 — Advance the event sequence on import.** The [DDL](openspec/changes/migrate-to-postgresql/design.md#L75) creates an unowned sequence. With imported event IDs 41 and 42 the [lookup in the importer](openspec/changes/migrate-to-postgresql/design.md#L166) returned NULL and the next ID was 1. Adding `ALTER SEQUENCE run_events_seq_seq OWNED BY run_events.seq` and repeating the reset yielded 43. PGM-05 must check `run_events.seq` explicitly. See [PostgreSQL sequence lookup](https://www.postgresql.org/docs/16/functions-info.html).
5. **P1 — Reject expired Channel poll results.** The [Channel commit predicate](openspec/changes/migrate-to-postgresql/design.md#L122) still matches an expired token until a replacement claims the row. A fixture using [the current poller](src/agentos/channels.py#L1016) advanced the cursor from 0 to 123 after expiry. Lock and validate the Channel row and unexpired lease in the same transaction as all effects. Roll back if the final guarded update fails. Exercise expiry without takeover, takeover, edits, error and backoff.
6. **P2 — Make the partition lifecycle executable.** [PGM-03](openspec/changes/migrate-to-postgresql/testcases.md#L85) requests concurrent detach with a default partition. PostgreSQL rejects that combination. Creating a monthly partition also failed when the default contained matching rows. Choose a supported maintenance path, define how to move default rows and test retention under live writes. Use the same month for the inserted timestamp and the partition bounds. See [ALTER TABLE](https://www.postgresql.org/docs/18/sql-altertable.html).
7. **P2 — Pick one claim protocol.** The [sample query](openspec/changes/migrate-to-postgresql/design.md#L114) locks runs first and then waits on tasks, reversing the [parent-first rule](openspec/changes/migrate-to-postgresql/design.md#L131). [Task 2.1](openspec/changes/migrate-to-postgresql/tasks.md#L12) specifies skip-locked acquisition on both tables. Make the design consistent and test that a locked oldest task does not stall the next eligible task.
8. **P2 — Make acceptance reproducible.** [PGM-02](openspec/changes/migrate-to-postgresql/testcases.md#L55) refers to an MCP/GitHub fixture without a model endpoint for the delay and quota responses. Supply startup, routing and failure controls. Include the fresh-workspace [live acceptance](tests/acceptance.py) and explicitly port the subprocess DSNs at [MCP skills](tests/acceptance_mcp_skills.py#L47) and [delegation](tests/acceptance_delegation.py#L206). Remove the machine-specific path in PGM-05 and the non-English heading suffixes in the design.

### Verification and scope

`openspec validate migrate-to-postgresql --strict` passed. Fourteen current SQLite tests passed across `tests/test_worker_queue.py`, `tests/test_route_recovery.py`, `tests/test_checkpoint_rerun.py` and the out-of-order questions case in `tests/test_delegation_runtime.py`. SQL probes ran in a disposable PostgreSQL 18.7 single-user cluster using the proposed DDL. Store experiments used synthetic temporary SQLite databases. No existing workspace data was opened. No implementation, OpenSpec edits, commit or live cutover was performed. Findings remain open.

### Follow-up on the review report

The user asked to record the findings in [pgreview.md](pgreview.md). I wrote the eight findings in the feature worktree, with evidence, recommended fixes and regression cases. I checked the local references and kept the change artifacts and implementation untouched. All findings remain open.

### 2026-12-15 — Recurring migration reviews

The user requested a fresh review of `feat/migrate-to-postgresql` every ten minutes. I enabled and verified a local Codex schedule at that interval. Each completed review replaces [pgreview.md](pgreview.md) with the current findings, retaining issue IDs and removing resolved items. An incomplete review preserves the previous report. The first scheduled review is pending.

### 2026-12-15 — Limit the PostgreSQL review to three rounds

The user asked for three rounds in total and a final round focused on important issues. I counted the initial [review](pgreview.md) as round 1. I updated the existing local schedule and verified two remaining runs at ten-minute intervals. Round 2 repeats the full review. Round 3 covers only substantiated P0/P1 issues, replaces the report and ends the schedule. Neither scheduled round has run yet.

### 2026-12-15 — OpenSpec updates for PG-01 through PG-08 and three-round re-check schedule

Updated all [`migrate-to-postgresql`](openspec/changes/migrate-to-postgresql/proposal.md) OpenSpec artifacts (`proposal.md`, `specs/postgresql-storage/spec.md`, `specs/task-conversations/spec.md`, `specs/model-connections/spec.md`, [`design.md`](openspec/changes/migrate-to-postgresql/design.md), [`tasks.md`](openspec/changes/migrate-to-postgresql/tasks.md), and [`testcases.md`](openspec/changes/migrate-to-postgresql/testcases.md)) to resolve `PG-01` through `PG-08` from [`pgreview.md`](pgreview.md), and verified `openspec validate --all --strict` (12 passed, 0 failed):

- **PG-01 & PG-02**: Split `Store.initialize_schema()` from `Store.initialize()` so `agentos import-sqlite` creates tables without default seed collisions; migrated all tables including `pending_routes`, `mcp_waits`, `mcp_consents`, `mcp_view_choices`, `thread_checkpoints`, and reachable LangGraph checkpoints (all `checkpoint_ns` subgraphs and pending writes) into `AsyncPostgresSaver`, with pre-flight live-lease/encryption checks and full-row conflict rollback.
- **PG-03**: Promoted runtime recovery state out of expiring `run_events` into durable columns on `runs` (`attempts`, `first_started_at`, `question_id`, `rubric`, `has_rubric`, `error_code`, `failed_checkpoint_ref`) and `thread_checkpoints` (`question_id`, `question_options`, `pending_questions`), and guarded `prune_run_events_partitions` against detaching partitions referenced by non-terminal runs.
- **PG-04**: Added `ALTER SEQUENCE run_events_seq_seq OWNED BY run_events.seq;` so `pg_get_serial_sequence('run_events', 'seq')` resolves non-null and advances past imported IDs.
- **PG-05 & PG-07**: Added atomic wall-clock `AND lease_until > %s FOR UPDATE` fencing across `ChannelPoller` commit/error/backoff paths, and unified `Store.claim()` on single-step `FOR UPDATE OF t, r SKIP LOCKED`.
- **PG-06 & PG-08**: Removed `run_events_default` so PostgreSQL 18 `DETACH PARTITION ... CONCURRENTLY` succeeds with dynamic UTC monthly partition creation; added deterministic `/fixture/model/state` controls for `PGM-02`, schema-isolated `search_path` DSNs for acceptance suites, portable `$SOURCE_SQLITE_COPY` steps in `PGM-05`, and English-only headings.

Scheduled three sequential 10-minute follow-up checks of [`pgreview.md`](pgreview.md) (Round 1/3 armed).

## 2026-12-15 — Reusable three-round review process for future changes

The user requested a skill for three GPT reviews alternating with three external updates. They chose content checks every ten minutes for future changes and retained the current PostgreSQL review schedule and filename.

I installed the personal Codex skill `$openspec-review-cycle`. On invocation for a new change, it uses `<change-name>.md` at the target worktree root. The first review runs immediately. Changed content in the selected paths triggers the next round. Round 3 covers only P0/P1 issues. The third detected update ends the cycle without another review or a claim that the last edits passed verification. The external editor performs the edits. Detection cannot establish authorship or completion.

The installed helper passed five isolated Git tests and the skill validator, Ruff and strict mypy. No new live cycle was started. The existing [PostgreSQL report](pgreview.md) and its scheduled review instructions were left intact.

### 2026-12-15 — PostgreSQL migration review round 2/3 completed

I rechecked the revised untracked plan against `release/baseline` at `f34cead` and replaced [pgreview.md](pgreview.md) with five P1 and four P2 findings. PGM-05 still directs testers to delete the development database. No destructive step was run. The review also found a queued rerun checkpoint gap, premature loss of interrupt IDs, missing model revision sequence handling and three omitted runtime SQL modules. OpenSpec validated all 12 items, 21 SQLite baseline tests passed, and a temporary PostgreSQL 18.7 cluster confirmed the revised event sequence and partition DDL. The implementation remains at 0/7 tasks. Round 3 is pending and limited to substantive P0/P1 issues.

### 2026-12-15 — Follow-up OpenSpec updates after pgreview check 1/3 (review round 2/3 findings)

Inspected updated [`pgreview.md`](pgreview.md) (`5 P1` + `4 P2`: `PG-10`, `PG-02`, `PG-03`, `PG-09`, `PG-11`, `PG-12`, `PG-13`, `PG-14`, `PG-08`), verified every finding against `src/agentos/` and PostgreSQL 18 semantics, audited all remaining SQLite idioms across `src/agentos/*.py`, updated [`proposal.md`](openspec/changes/migrate-to-postgresql/proposal.md), [`specs/postgresql-storage/spec.md`](openspec/changes/migrate-to-postgresql/specs/postgresql-storage/spec.md), [`design.md`](openspec/changes/migrate-to-postgresql/design.md), [`tasks.md`](openspec/changes/migrate-to-postgresql/tasks.md), and [`testcases.md`](openspec/changes/migrate-to-postgresql/testcases.md), and confirmed `openspec validate --all --strict` passes (`12 passed, 0 failed`):

- **PG-10**: Removed `dropdb` from `PGM-05`; isolated conflict and clean import rehearsals inside disposable schemas in `agentos_test` (`import_conflict_<uid>`, `import_clean_<uid>`) with pre/post `agentos_dev` sentinel verification.
- **PG-02**: Added `runs.resumed_from_run` and extended `sqlite_import.py` reachable-checkpoint discovery to trace already-queued `mode = 'rerun'` runs back to their source failed run's `failed_checkpoint_ref` (covered by thread `(e)` in `PGM-05`).
- **PG-03**: Retained `thread_checkpoints.pending_questions` across answer enqueue (updating only when `Store.finish` commits the next checkpoint or clears an invalidated interrupt) and pinned `runs.answered_interrupt_id` at enqueue time so parallel-question resumption (`Command(resume={I2: ...})`) survives Worker crashes and lease reclaims.
- **PG-09 & PG-14**: Declared `model_connection_revisions.revision BIGSERIAL PRIMARY KEY` plus explicit insertion-order `seq BIGSERIAL UNIQUE NOT NULL` columns across all 7 remaining `rowid`-ordered tables (`users`, `agents`, `model_calls`, `plugin_wheels`, `plugin_installs`, `channel_events`, `mcp_waits` — 12 owned sequences total), pre-verifying `pg_get_serial_sequence` and synchronizing watermarks transactionally via `LOCK TABLE ... IN EXCLUSIVE MODE` + `ALTER SEQUENCE ... RESTART WITH ...` instead of non-transactional `setval()`.
- **PG-11**: Added `model_recovery.py`, `mcp_oauth.py`, and `skills.py` to the 16-module migration scope, explicitly covering `dict_row` aggregate aliases, native `JSONB` reads without double `json.loads()`, `LEAST()` replacing 2-arg SQLite `MIN()`, and `GROUP BY deferred_task` replacing invalid `SELECT DISTINCT ... ORDER BY`.
- **PG-12**: Refined `prune_run_events_partitions` to ignore historical `runs.state = 'waiting'` rows on already-terminal tasks while still protecting active tasks, active runs, and unconsumed `thread_checkpoints.interrupt_id`; split `PGM-03` into `PREV3_TAG` (terminal tasks with historical `waiting` runs) and `PREV2_TAG` (actively waiting task).
- **PG-13 & PG-08**: Fixed the exact `BYTEA` column inventory (`mcp_servers.client_secret`, `plugin_wheels.content`, etc.), required pre-flight decryption of every active non-empty Fernet ciphertext (skipping empty `X''` invalidated consent verifiers and reporting only `(table, pk, column)`), and added `/v1/primary/chat/completions`, `/v1/fallback/chat/completions`, `reset_counts: true`, and separate fresh-workspace `tests/acceptance.py` steps.

Armed 10-minute timer for follow-up check 2/3.

### 2026-12-15 — PostgreSQL migration review round 3/3 completed

The user requested a final P0/P1-only review. I replaced and verified [pgreview.md](pgreview.md) against the revised [migration plan](openspec/changes/migrate-to-postgresql/design.md) and `release/baseline` at `f34cead`. Five P1 risks remain for the external editor to address. They concern replay from live snapshots, queued reruns that failed before checkpoint creation, request counts after pruning, missing cache data in cost estimates and late tool receipts. All 12 OpenSpec items and 24 SQLite baseline tests passed. Temporary fixtures and PostgreSQL 18.7 confirmed the relevant baseline and SQL behavior. The implementation is still at 0/7 tasks and end-to-end migration remains unverified. This completes the three requested reviews.

### 2026-12-15 — Interpreting convergence after the third PostgreSQL review

The user asked why all three rounds still showed five P1 findings. I compared the [second-round handoff](DISCUSSIONS.md#L317) with the [final report](pgreview.md). The revised plan addresses the five original round 2 examples. PG-02 now concerns a different case in which routing failed before a checkpoint existed. PG-15 through PG-18 first appeared in round 3. The count hid that distinction. The plan still needs decisions on import eligibility and retention of request counts. Snapshot isolation matters before any live rehearsal, and cache pricing and late receipt handling can be checked during implementation. PG-18 depends on how audit writes are handled. No fourth review was started. The final report, schedule state and skill were left unchanged.

### 2026-12-15 — Final OpenSpec updates resolving review round 3/3 P1 findings (PG-15, PG-02, PG-16, PG-17, PG-18)

Cancelled the remaining wait timer at the user's request after [`pgreview.md`](pgreview.md) Round 3/3 (`5 P1`, `0 P0`) published, verified all five findings against `src/agentos/` and `openspec/specs/task-conversations/spec.md`, updated [`proposal.md`](openspec/changes/migrate-to-postgresql/proposal.md), [`specs/postgresql-storage/spec.md`](openspec/changes/migrate-to-postgresql/specs/postgresql-storage/spec.md), [`design.md`](openspec/changes/migrate-to-postgresql/design.md), [`tasks.md`](openspec/changes/migrate-to-postgresql/tasks.md), and [`testcases.md`](openspec/changes/migrate-to-postgresql/testcases.md), and confirmed `openspec validate --all --strict` passes (`12 passed, 0 failed`):

- **PG-15**: Restricted executable `PGM-05` Worker rehearsals strictly to synthetic SQLite fixture snapshots pointing exclusively to loopback `tests/mcp_fixture.py` endpoints; specified offline import-only inspection (zero Workers) for pre-cutover checks on real snapshots and permanent shutdown of legacy SQLite processes before one-way `agentos_uat` / `agentos_dev` cutover.
- **PG-02**: Distinguished valid checkpointless pre-graph/router queued reruns (`resumed_from_run` resolves to a prior failed run with `failed_checkpoint_ref IS NULL` and `pending_routes` preserved — permitted without a `.sqlite3` checkpoint file) from mid-graph queued reruns with non-null `failed_checkpoint_ref` (which must exist on disk and migrate into `AsyncPostgresSaver`).
- **PG-16**: Added `runs.requests_logged BOOLEAN` and durable non-partitioned `run_model_requests(run, model, count)` (updated in `Store.trace(..., 'model_request', ...)` and backfilled during `import-sqlite`) so `metering.py` preserves exact historical model-request counts (`2` requests vs `1` receipt after timeout + retry) and `requests_complete` even after historical `run_events` partitions are detached and dropped.
- **PG-17**: Replaced bare `LEAST(m.input, m.cached_input)` in `metering.py` with NULL-safe `CASE WHEN m.input IS NOT NULL AND m.cached_input IS NOT NULL THEN LEAST(m.input, m.cached_input) END`, preventing unreported cache usage (`cached_input IS NULL`) from mispricing uncached inputs at `cached_rate`.
- **PG-18**: Clarified Run lease-expiry fencing so stale leases commit zero state/message/checkpoint/saved-artifact/assignment mutations while `Store.tool_call` still persists at most one deduplicated (`UNIQUE (run, model_turn, call_id) WHERE model_turn IS NOT NULL AND call_id IS NOT NULL`) `status = 'superseded'` audit receipt and returns `False` so late results cannot enter model context or deliverable evidence.

All three review rounds are complete and the `migrate-to-postgresql` OpenSpec artifacts are ready for `apply` upon user confirmation and local PostgreSQL connection DSN setup.

### 2026-12-15 — Final review criteria and requested PostgreSQL follow-up

The user requested explicit third-round decisions and a focused recheck of the latest [PostgreSQL proposal](openspec/changes/migrate-to-postgresql/proposal.md). I updated the personal `$openspec-review-cycle` skill to follow up on known issues and admit new findings in round 3 only with evidence of a serious blocker to the current transition. The helper requires a pass, conditional pass or block verdict on final publication. Ten isolated workflow tests, skill validation, Ruff and strict mypy passed.

I replaced [pgreview.md](pgreview.md) with the requested post-update decision. The proposal passes for Apply. PG-02 and PG-15 through PG-18 are addressed in the plan and cases. All 12 OpenSpec items and 13 SQLite baseline tests passed. Isolated checks covered pre-graph routing recovery, pricing with missing cache counts, request counts after partition removal and duplicate receipt handling. Implementation and end-to-end cutover remain unverified. No schedule was restarted and no implementation or OpenSpec artifact was changed by the review.

### 2026-12-15 — PostgreSQL migration implementation (`apply`) completed in isolated worktree

The user asked me to perform a final self-review of the `migrate-to-postgresql` OpenSpec artifacts and proceed directly with `apply` inside the isolated worktree (`.worktrees/migrate-to-postgresql` on branch `feat/migrate-to-postgresql`). All 7 tasks (`1.1` through `4.1`) in [`tasks.md`](openspec/changes/migrate-to-postgresql/tasks.md) are complete:

- **Database & Schema Architecture**: Provisioned local PostgreSQL 18.7 databases (`agentos_test`, `agentos_dev`, `agentos_uat`), implemented [`src/agentos/db.py`](src/agentos/db.py) (`psycopg[binary,pool]` sync/async pools with `UTC`/`lock_timeout = '5s'`/`statement_timeout = '60s'`/`idle_in_transaction_session_timeout = '30s'`, SQLSTATE transient retry, fail-fast DSN validation, `DEFAULT`-free UTC monthly `run_events` partitioning with online `DETACH PARTITION ... CONCURRENTLY`, and non-snapshot `pg_try_advisory_lock` cold-start bootstrap serialization preventing `PostgresSaver.setup()` `CREATE INDEX CONCURRENTLY` virtual-XID deadlocks), converted [`src/agentos/schema.sql`](src/agentos/schema.sql) (`JSONB`, `BYTEA`, 12 explicit owned sequences, durable recovery columns, and `run_model_requests`), and documented the full architecture in [`docs/DATABASE.md`](docs/DATABASE.md).
- **Runtime, Queues, Fencing, and Shared Checkpoints**: Separated `Store.initialize_schema()` from `Store.initialize()`, ported all 16 runtime modules to PostgreSQL (`FOR UPDATE OF t, r SKIP LOCKED` run claiming, `FOR UPDATE SKIP LOCKED` Channel claiming, wall-clock lease-expiry fencing with deduplicated `status = 'superseded'` late-tool audit receipts, NULL-safe cache-hit pricing, and partition-pruned request-count durability), and replaced local `.sqlite3.checkpoints/` files in [`src/agentos/deep_execution.py`](src/agentos/deep_execution.py) with shared `AsyncPostgresSaver` server-side lease-branch cloning.
- **Lossless SQLite Cutover CLI**: Implemented [`src/agentos/sqlite_import.py`](src/agentos/sqlite_import.py) (`uv run agentos import-sqlite <sqlite-path>`) with pre-flight active-lease rejection, Fernet decryption verification across all 6 encrypted `BYTEA` columns, pre-graph (`failed_checkpoint_ref IS NULL`) and mid-graph queued-rerun checkpoint resolution, full-column conflict rollback, `AsyncPostgresSaver` transfer, and transactional 12-sequence synchronization via `LOCK TABLE ... IN EXCLUSIVE MODE` + `ALTER SEQUENCE ... RESTART WITH ...`.
- **Verification Results**:
  - `openspec validate --all --strict`: `12 passed, 0 failed`.
  - `uv run ruff check src/ tests/` & `uv run mypy --strict src/`: `0` errors across all 29 source files and test suites.
  - `uv run pytest tests/ --ignore=tests/acceptance_ui.py --cov=src/agentos --cov-report=term-missing`: `249 passed` (`90%` total line coverage across `6,358` statements; zero leftover disposable schemas in `agentos_test`).
  - `uv run pytest tests/acceptance_ui.py`: `72 passed`.
  - `uv run python tests/acceptance_mcp_skills.py` & `uv run python tests/acceptance_delegation.py`: both multi-process acceptance suites passed.
  - `uv build`: built `dist/agentos_workspace-0.1.0.tar.gz` and `dist/agentos_workspace-0.1.0-py3-none-any.whl`; initialized `agentos_dev` schema (`60` tables/partitions) non-destructively. Live external LLM provider `tests/acceptance.py` was not executed because no external provider API key (`ZAI_API_KEY` / `.secrets/zai-key`) is configured in this environment.
- **Open Work**: Ready for OpenSpec `verify` (`PGM-01` through `PGM-05` verification report and publishing `testcases/migrate-to-postgresql.md`), followed by `archive` and post-archive `agentos_uat` import.

### 2026-12-15 — Local SQLite workspace migrated into `agentos_dev`

At the user's request, confirmed all legacy SQLite API/Worker processes were stopped (`0` active run or Channel leases), loaded the source workspace's `AGENTOS_CREDENTIAL_KEY` in-memory without exposing secret values, and ran `agentos import-sqlite .agentos/slim/workspace.sqlite3` twice against `postgresql:///agentos_dev`:

- **First run**: Pre-flight verified all `7` encrypted Fernet secrets (`model_connection_revisions`, `event_channels`, `mcp_servers`) and `2` reachable checkpoint branches; migrated `1` workspace, `3` users, `4` agents (`7` versions), `5` model connections (`5` revisions, next `revision = 12`), `4` skill releases, `1` MCP server (`6` tools), `1` GitHub Channel (`3` cursors, `5` channel events, `1` channel thread), `2` tasks, `3` runs, `6` messages, `80` tool calls, `28` model calls, `272` `run_events` (next `seq = 273`), `2` backfilled `run_model_requests` rows, and `148` `AsyncPostgresSaver` checkpoint rows.
- **Second run (idempotency check)**: Completed cleanly with `0` duplicate rows or checkpoints and `100%` per-table row-count parity across all tables. No Worker was started during the import.

### 2026-12-15 — Post-implementation PostgreSQL code review and edge-case hardening

Reviewed all 29 Python source modules, `schema.sql`, frontend JS contracts, lock ordering, and `sqlite_import.py` against `release/baseline` (`f34cead`) and PostgreSQL 18 `READ COMMITTED` / `JSONB` semantics. Fixed six edge cases and added [`test_code_review_edge_cases_jsonb_null_concurrent_versioning_and_branch_cleanup`](tests/test_postgresql_storage.py#L1443):

1. **`JSONB` `'null'::jsonb` vs. SQL `NULL` on completed write tools returning `None`** ([`pending_writes.py`](src/agentos/pending_writes.py), [`sqlite_import.py`](src/agentos/sqlite_import.py)): `psycopg` decodes `'null'::jsonb` to Python `None`; switched `check_existing_write` and `reserve_write` to check `(result_json IS NOT NULL) AS has_result` in SQL and preserved `Jsonb(None)` (`'null'::jsonb`) across `import_sqlite_workspace` and repeat idempotent checks.
2. **`READ COMMITTED` concurrent version/revision allocation races** ([`skills.py`](src/agentos/skills.py), [`store.py`](src/agentos/store.py), [`model_connections.py`](src/agentos/model_connections.py), [`rollouts.py`](src/agentos/rollouts.py)): Added canonical top-down `FOR UPDATE` parent locks (`workspaces` for `skills.publish` and `Rollouts.upload`, `agents` when updating an existing agent in `Store.save_agent`, and `model_connections` when updating an existing connection in `model_connections.save`) so concurrent admin edits allocate strictly sequential versions without `UniqueViolation` errors.
3. **Large-snapshot `import-sqlite` session timeouts** ([`sqlite_import.py`](src/agentos/sqlite_import.py)): Added `SET LOCAL lock_timeout = '30s'`, `SET LOCAL statement_timeout = '0'`, and `SET LOCAL idle_in_transaction_session_timeout = '300s'` inside the single cutover transaction so multi-checkpoint msgpack deserialization on large snapshots cannot hit the 30s runtime idle-in-transaction guardrail.
4. **Schema-scoped table checks** ([`store.py`](src/agentos/store.py)): Replaced unqualified `to_regclass(...)` checks (which fall back across `search_path` to `public`) with `_table_exists_in_current_schema()`.
5. **Chronological multi-turn `answered_interrupt_id` backfill** ([`sqlite_import.py`](src/agentos/sqlite_import.py)): Resolved `answered_interrupt_id` during the chronological `ORDER BY seq ASC` `run_events` pass so earlier answered `ask_user` turns retain their own `interrupt_id` even when a later turn on the same thread paused on new parallel questions.
6. **Unreferenced failed/expired checkpoint branch cleanup** ([`store.py`](src/agentos/store.py)): Pruned unreferenced `thread_id:<lease>` branches on checkpointless run failures and expired-lease reclaims so abandoned lease branches do not accumulate in `checkpoints` / `checkpoint_blobs` / `checkpoint_writes`.

Verified `ruff check`, `mypy --strict`, `uv build`, and `85` targeted regression tests (`test_postgresql_storage.py`, `test_skills.py`, `test_model_connections.py`, `test_rollouts.py`, `test_slim_review_regressions.py`, `test_checkpoint_rerun.py` — all `85 passed`).

### 2026-12-15 — PostgreSQL implementation review before cutover

The user requested a code review of the current migration. I reviewed the uncommitted implementation in `feat/migrate-to-postgresql` against `release/baseline` at `f34cead`, including the new database, import and test files. This was a one-off implementation review. The earlier [proposal review](pgreview.md) remains unchanged.

I recommend holding cutover. Seven isolated regression cases reproduced four issues.

- P1. [Lease checks](src/agentos/store.py#L1864) precede the [receipt insert](src/agentos/store.py#L2535). Blocking the insert until another Worker reclaimed the run let the prior lease publish a completed receipt visible to the grader. A [renewal](src/agentos/store.py#L1877) blocked on a row lock also succeeded after expiration. Recheck current ownership and wall time after acquiring locks before allowing publication or renewal.
- P1. [Checkpoint discovery](src/agentos/sqlite_import.py#L407) accepted a readable file missing the referenced checkpoint. [Checkpoint transfer](src/agentos/sqlite_import.py#L465) also skipped a conflicting target record. Validate the precise source thread and checkpoint before import and verify matching content on repeated imports.
- P2. Concurrent identical requests in [dispatch](src/agentos/store.py#L1153) returned HTTP 200 and 500. Identical [reruns](src/agentos/store.py#L2306) returned 200 and 409. Serialize the idempotency check on author and request ID before reading existing requests.
- P2. [Partition provisioning](src/agentos/db.py#L320) cached a new month before commit. After rollback, retrying a write on the same store raised a missing-partition error. Publish the cache entry after commit or discard it on rollback.

All 249 existing backend tests passed in a temporary PostgreSQL 18.7 cluster, as did Ruff, strict mypy and all 12 OpenSpec items. The seven additional cases were kept outside the repository. No UI or live cutover was exercised. Fixes and regression checks remain open.

### 2026-12-15 — Follow-up code review of the PostgreSQL migration

The user requested another code review. I checked the latest worktree against `release/baseline` at `f34cead`. I recommend holding the next cutover. The new [edge-case test](tests/test_postgresql_storage.py#L1442) passed, but the seven earlier regression cases still failed. The [tool callback](src/agentos/store.py#L2598) and [renewal](src/agentos/store.py#L1897) still accepted stale leases after lock waits. [Source checkpoint discovery](src/agentos/sqlite_import.py#L445) and [target checkpoint comparison](src/agentos/sqlite_import.py#L508) missed a missing referenced ID and conflicting metadata. [Concurrent dispatch](src/agentos/store.py#L1169) and [rerun](src/agentos/store.py#L2365) returned different responses for identical requests. [Partition caching](src/agentos/db.py#L320) still survived a rolled-back creation.

An eighth isolated case reproduced a new import blocker. The baseline SQLite store persists a tool result of None as JSON text `null`. The [importer](src/agentos/sqlite_import.py#L1421) binds that value as SQL NULL, violating the [non-null result constraint](src/agentos/schema.sql#L225). Preserve JSON null using the same explicit JSONB wrapping as [pending tool writes](src/agentos/sqlite_import.py#L1487), then verify the same snapshot imports twice.

All 125 selected repository tests, Ruff, strict mypy and 12 OpenSpec checks passed. The eight reproductions ran separately in a temporary PostgreSQL cluster. The review changed no implementation or OpenSpec files. No live database, UI or provider was tested. All five findings remain open.

### 2026-12-15 — Resolved all P1/P2 external implementation review findings (lease revalidation, checkpoint integrity, JSON null, idempotency, partition cache)

Fixed all three P1 blockers and both P2 issues reported in the external implementation reviews and added deterministic regression coverage in [`test_external_review_p1_p2_lease_race_checkpoint_integrity_idempotency_and_partition_rollback`](tests/test_postgresql_storage.py#L1567):

1. **P1 — Post-lock & pre-commit Worker/Channel lease revalidation** ([`store.py`](src/agentos/store.py), [`pending_writes.py`](src/agentos/pending_writes.py), [`channels.py`](src/agentos/channels.py)): `Store._lock_and_check_lease` locks parent `tasks` and `runs` rows `FOR UPDATE` top-down **before** reading `time.time()` (with `LOCK TABLE tool_calls IN ROW EXCLUSIVE MODE` preceding row locks in `Store.tool_call` so table-level write blocks also wait before holding `runs` row locks), and `Store.renew`, `Store.finish`, `Store.tool_call`, `Store.saved_tool_result`, `Store.bind_route`, `pending_writes.*`, and `ChannelPoller` re-verify wall-clock expiry both post-lock and immediately before commit. Stale or mid-write-expired `tool_call` receipts are downgraded to `status = 'superseded'` and return `False` so they never enter grading receipts or model history, and renewals delayed past `lease_until` return `False`.
2. **P1 — Source checkpoint `thread_id`/`checkpoint_id` pre-flight validation & target savepoint content conflict detection** ([`sqlite_import.py`](src/agentos/sqlite_import.py)): Pre-flight opens every reachable `.sqlite3` checkpoint file, verifies the exact `thread_id` and root `checkpoint_id` (`checkpoint_ns == ''`) exist in `checkpoints` with matching msgpack payload `id`, checks for stray target checkpoint branches, and verifies 100% content parity across `checkpoints`, `checkpoint_blobs`, and `checkpoint_writes` via a rolled-back savepoint whenever target rows already exist.
3. **P1 — Legacy SQLite `tool_calls.result = 'null'` (`None`) preservation** ([`sqlite_import.py`](src/agentos/sqlite_import.py)): Wrapped required and optional `JSONB` columns via `_parse_jsonb_required` / `_parse_jsonb_optional` so JSON `'null'` in `tool_calls.result`, `tool_calls.args`, `run_events.data`, `plugin_wheels.manifest`, and `pending_tool_writes.result_json` binds as `'null'::jsonb` (`Jsonb(None)`) instead of SQL `NULL` and imports idempotently on repeated runs.
4. **P2 — Concurrent `(ws, author, request_id)` idempotency** ([`store.py`](src/agentos/store.py)): Serialized `Store.enqueue` and `Store.rerun` on `(ws, author, request_id)` via transaction-scoped `pg_advisory_xact_lock` before checking existing runs or locking tasks so concurrent identical requests consistently return `200` (and conflicting payloads return `409`).
5. **P2 — Commit-gated partition cache updates** ([`db.py`](src/agentos/db.py), [`execution_log.py`](src/agentos/execution_log.py), [`sqlite_import.py`](src/agentos/sqlite_import.py)): Staged newly verified/created `run_events` partitions on `TxConn._staged_partitions` and promoted only catalog-confirmed committed partitions into `Database.provisioned_months` after transaction commit (with savepoint self-healing on `CheckViolation`), preventing rolled-back transactions or savepoints from poisoning subsequent writes.

### 2026-12-15 — PostgreSQL review, checkpoint fix and local startup

The user requested a fresh review of `feat/migrate-to-postgresql`, then asked me to fix the remaining issue and start the API, Worker and MCP server after regression tests passed. All eight earlier reproductions passed. A Worker test with a simulated model showed that accepting a child checkpoint instead of the referenced root could complete a task without passing the reply to the model. A mismatched serialized ID could leave the task waiting.

Three new [regression cases](tests/test_postgresql_storage.py#L1271) failed before the fix. [Import validation](src/agentos/sqlite_import.py#L417) now requires referenced roots in the expected thread and verifies each serialized ID against the SQLite row. All three cases then passed with empty target task and checkpoint tables. I updated [PGM-05](openspec/changes/migrate-to-postgresql/testcases.md#L124). The five previous findings and the remaining import issue are closed for the tested cases.

All 254 backend tests passed with 89% coverage, along with 13 independent checks, 45 GitHub MCP tests, Ruff, strict mypy, the package build and all 12 OpenSpec checks. Read-only checks of `agentos_dev` confirmed both reachable references matched the latest roots and all 148 checkpoint payload IDs matched. I started the three local services against the existing workspace without reimporting SQLite or changing the saved environment files. The workspace returned HTTP 200 on port 5184, the unauthenticated session check returned 401, the Worker had a fresh active heartbeat and could claim tasks, and MCP health returned HTTP 200 on port 8765. Live model requests, authenticated GitHub actions and browser acceptance remain untested.

### 2026-12-15 — Enforce dedicated non-`public` PostgreSQL schema (`agentos`) across `agentos_dev` and `agentos_uat`

- **User request & decision**: The user requested that `agentos_dev` and `agentos_uat` place all tables in a dedicated schema rather than PostgreSQL's default `public` schema. Confirmed via clarification questions:
  1. Keep `agentos_dev` and `agentos_uat` as two separate databases, each using dedicated schema **`agentos`** (with `public` cleared and unused).
  2. Default runtime connections without an explicit DSN `search_path` to dedicated schema `agentos` (configurable via `AGENTOS_DB_SCHEMA`, auto-created via `CREATE SCHEMA IF NOT EXISTS` during `Store.initialize_schema()`), remove `,public` fallback from `with_search_path`, and hard-reject `public` schema in both DSN/settings validation and runtime connection hooks.
- **What happened**:
  - Updated [`proposal.md`](openspec/changes/migrate-to-postgresql/proposal.md), [`design.md`](openspec/changes/migrate-to-postgresql/design.md), [`specs/postgresql-storage/spec.md`](openspec/changes/migrate-to-postgresql/specs/postgresql-storage/spec.md), [`tasks.md`](openspec/changes/migrate-to-postgresql/tasks.md), [`testcases.md`](openspec/changes/migrate-to-postgresql/testcases.md), [`docs/DATABASE.md`](docs/DATABASE.md), and [`README.md`](README.md).
  - Implemented `DEFAULT_DB_SCHEMA = "agentos"`, `validate_non_public_schema`, `resolve_scoped_dsn`, strict `-csearch_path=<schema>` (no `,public`), `CREATE SCHEMA IF NOT EXISTS` inside `Database.schema_init_lock()`, and runtime `current_schema() != 'public'` guards in [`src/agentos/db.py`](src/agentos/db.py) and [`src/agentos/store.py`](src/agentos/store.py).
  - Added regression coverage in [`tests/test_postgresql_storage.py`](tests/test_postgresql_storage.py) (`16/16` passed, `openspec validate --all --strict` `12/12` passed, `ruff check` and `mypy --strict` passed).
  - Cleared `agentos_dev.public`, set `ALTER DATABASE agentos_dev SET search_path TO agentos;` and `ALTER DATABASE agentos_uat SET search_path TO agentos;`, losslessly re-imported `.agentos/slim/workspace.sqlite3` twice into `agentos_dev` (`agentos` schema: `60` tables/partitions, `3` users, `4` agents, `2` tasks, `3` runs, `80` tool calls, `28` model calls, `272` events, `148` checkpoints; `public` schema: `0` tables, `0` views, `0` sequences), verified `agentos_uat` (`current_schema = agentos`, `0` tables in `public` and `agentos`), and restarted the local API (`5184`) and Worker against `agentos_dev` (`agentos` schema).

### 2026-12-15 — Verified and archived `migrate-to-postgresql`, published casebook, and imported `agentos_uat`

- **User request**: Archive `migrate-to-postgresql` once all checks are complete.
- **What happened**:
  - Wrote [`verification.md`](openspec/changes/archive/2026-12-15-migrate-to-postgresql/verification.md), published the byte-identical manual casebook to [`testcases/migrate-to-postgresql.md`](testcases/migrate-to-postgresql.md), and updated [`testcases/README.md`](testcases/README.md) (including updating the manual QA setup instructions to use an isolated disposable schema in PostgreSQL `agentos_test`).
  - Synced all delta requirements into main specs ([`openspec/specs/postgresql-storage/spec.md`](openspec/specs/postgresql-storage/spec.md), [`openspec/specs/task-conversations/spec.md`](openspec/specs/task-conversations/spec.md), and [`openspec/specs/model-connections/spec.md`](openspec/specs/model-connections/spec.md)), archived the change to [`openspec/changes/archive/2026-12-15-migrate-to-postgresql/`](openspec/changes/archive/2026-12-15-migrate-to-postgresql/), and verified `openspec validate --all --strict` (`12/12` main specs passed, `0` active changes remaining).
  - Completed the post-archive two-pass idempotent `agentos import-sqlite` cutover of `.agentos/slim/workspace.sqlite3` into `postgresql:///agentos_uat` inside dedicated schema `agentos` (`60` tables/partitions, `7` verified secrets, `3` users, `4` agents, `2` tasks, `3` runs, `80` tool calls, `28` model calls, `272` events, `148` checkpoints; `public` schema: `0` tables, `0` views, `0` sequences; zero Workers started against `agentos_uat`).

---

## 2026-12-16 — Observability Storage Boundaries, Dual-File OTel JSONL Best Practice, and `add-observability` OpenSpec Plan

### User Questions & Decisions
Following the merge of PR #8 (`feat/migrate-to-postgresql` → `release/baseline` at `28a8084`), we explored and locked in the exact scope and storage boundaries for **Change 2 (`add-observability`)** (keeping **Watchdog** deferred to Change 3):

1. **In-DB vs. Out-of-DB Boundary (PostgreSQL `agentos` schema)**:
   - **In PostgreSQL (`agentos` schema)**:
     - `trace_spans`: `DEFAULT`-free UTC monthly `RANGE`-partitioned structured OTel `gen_ai.*` span tree (`trace_id` 32-hex, `span_id` 16-hex, `parent_span_id`, timings, token/cache counts, budget snapshots, and anomaly badges including empty virtual-FS `grep`/`glob` queries), default **`90`-day** retention (`DETACH PARTITION ... CONCURRENTLY` + `DROP TABLE`).
     - `trace_payloads`: Independent `DEFAULT`-free UTC monthly `RANGE`-partitioned table storing redacted `reasoning_content`, intermediate `content`, **per-turn incremental `input_delta` only** (never repeating full 100k prior-turn prompts), and bounded tool I/O previews (`16 KB` cap), default **`30`-day** retention.
     - `worker_heartbeats`: Compact `1`-row-per-Worker `UPSERT` snapshot table (`15s` heartbeat, `>45s` `stale`, `SIGTERM` `draining`, deleted on clean exit, dead `stale` rows pruned after **`24` hours**) covering both standalone and managed Workers.
   - **Not in PostgreSQL**:
     - Per-token SSE streaming chunks (kept in memory and broadcast live via throttled PostgreSQL `LISTEN`/`NOTIFY` → WebSocket with zero per-chunk DB writes);
     - Full repeated historical prompt transcripts;
     - Historical time-series metric sample points (both `#observability` and `GET /metrics` compute instantaneous live gauges directly from existing PostgreSQL indexes);
     - Long-term telemetry archive streams (emitted to rolling local files under `AGENTOS_OTEL_LOG_DIR` for Fluent Bit → ClickHouse / OpenSearch).
2. **OTel JSONL File Separation Best Practice**:
   - **User asked**: Whether mixing Trace (`span`) and inference/system Logs (`log`) into a single JSONL file matches industry best practice.
   - **Correction & Decision**: Mixing `resourceSpans` and `resourceLogs` in one `.jsonl` file is **not** best practice because Fluent Bit `tail` pipelines and OTLP schemas treat Traces and Logs as distinct typed streams with different volume/rotation profiles. Adopted the OTel File Exporter + Fluent Bit best practice: configure one directory (`AGENTOS_OTEL_LOG_DIR`) and write **two separate size-rotated JSONL files**—`traces.jsonl` and `logs.jsonl`—correlated by W3C `trace_id` and `span_id`.
3. **Permissions, Live Streaming, and Worktree Setup**:
   - **In-thread Trace Inspector (`GET /api/threads/{thread}/traces` & live stream)**: Visible to any member authorized to view that thread (ordinary invitation rules or dynamic `AGENTOS_CHANNEL_MAP` repository rules).
   - **Platform → Observability (`#observability`, `GET /api/observability`)**: Read-only visible to all authenticated workspace members (filtering Channel rows by `AGENTOS_CHANNEL_MAP` for non-admins and omitting secrets and unshared private thread titles).
   - **`GET /metrics`**: Authenticated via `Authorization: Bearer <AGENTOS_METRICS_TOKEN>` (for K8s Prometheus / KEDA) or an authenticated workspace `admin` session.
   - **Live streaming**: Stream in-progress `reasoning_content` and active tool state over WebSocket in real time, persisting once per completed turn/tool.
   - **Worktree**: Created isolated worktree `.worktrees/add-observability` on branch `feat/add-observability` off `release/baseline` (`28a8084`).

### What Happened
- Created `.worktrees/add-observability` (`feat/add-observability` @ `28a8084`) and prepared all `add-observability` OpenSpec artifacts: [`proposal.md`](openspec/changes/archive/2026-12-18-add-observability/proposal.md), [`specs/observability/spec.md`](openspec/changes/archive/2026-12-18-add-observability/specs/observability/spec.md), [`specs/workspace-branding/spec.md`](openspec/changes/archive/2026-12-18-add-observability/specs/workspace-branding/spec.md), [`specs/workspace-access/spec.md`](openspec/changes/archive/2026-12-18-add-observability/specs/workspace-access/spec.md), [`design.md`](openspec/changes/archive/2026-12-18-add-observability/design.md), [`tasks.md`](openspec/changes/archive/2026-12-18-add-observability/tasks.md), and [`testcases.md`](openspec/changes/archive/2026-12-18-add-observability/testcases.md) (`OBS-01` through `OBS-06`). No runtime code modified yet; awaiting plan review before `apply`.

### 2026-12-16 — First design review of add-observability

The user requested a review of [add-observability](openspec/changes/archive/2026-12-18-add-observability/proposal.md) and selected the three-round process. I reviewed all eight planning files against `release/baseline` at `28a8084` and published the [review report](add-observability.md). I recommended holding Apply until the plan addresses two privacy issues involving credentials split across live frames and authorization for notifications, queued updates and private run identifiers. Five other findings cover lease handoff, partition age, dashboard metrics, telemetry encoding and the manual setup.

All 13 OpenSpec items passed strict validation. I checked scenario titles, modeled the retention dates, tested the proposed matching rule with synthetic fragments, and confirmed the existing fixture returns a JSON response to a streaming request. The latest proposal uses 90 days for spans and 30 days for payloads. No service, database, implementation or reviewed artifact was modified. I verified an active ten-minute local heartbeat scoped to the change directory. The next review waits for changed content. Round three will decide readiness for Apply, and the third external update will stop the cycle without a fourth review.

### 2026-12-16 — Round 1/3 independent verification and OpenSpec updates for OBS-R1 through OBS-R7

Independently verified all 7 Round 1 findings (`OBS-R1` through `OBS-R7`) from [`add-observability.md`](add-observability.md) against `src/agentos/model_stream.py`, `src/agentos/store.py`, `src/agentos/schema.sql`, `src/agentos/db.py`, `src/agentos/model_recovery.py`, `src/agentos/workspace_events.py`, `src/agentos/worker_plugins.py`, and `tests/mcp_fixture.py`—confirming all 7 are genuine codebase/spec findings—and updated [`proposal.md`](openspec/changes/archive/2026-12-18-add-observability/proposal.md), [`specs/observability/spec.md`](openspec/changes/archive/2026-12-18-add-observability/specs/observability/spec.md), [`specs/workspace-access/spec.md`](openspec/changes/archive/2026-12-18-add-observability/specs/workspace-access/spec.md), [`design.md`](openspec/changes/archive/2026-12-18-add-observability/design.md), [`tasks.md`](openspec/changes/archive/2026-12-18-add-observability/tasks.md), and [`testcases.md`](openspec/changes/archive/2026-12-18-add-observability/testcases.md):

1. **OBS-R1 (P1 — Split-chunk streaming secret redaction)**: Specified stateful `StreamRedactor` holding back incomplete trailing secret prefixes/candidates (`<= 512` chars; redacting unfinished candidates on overflow or stream abort) before UTF-8 codepoint frame slicing, and expanded redaction to `Cookie`/`Set-Cookie` headers, `trace_spans.attributes`, `trace_spans.error_code`, `traces.jsonl`, and `logs.jsonl`.
2. **OBS-R2 (P1 — Schema-encrypted `NOTIFY`, zero auth cache, queue purge, and `active_run` privacy)**: Added per-schema `observability_secrets` Fernet encryption + schema-derived channel on database-wide `pg_notify`, eliminated the 2s permission cache in `WorkspaceEvents` in favor of pre-send `Store.session_can_access_task` checks that immediately purge queued frames on sign-out or `AGENTOS_CHANNEL_MAP` revocation, and hid private `active_run` IDs from non-admin viewers on `GET /api/observability` (exposing only `has_active_run: bool`).
3. **OBS-R3 (P2 — Stable Run `trace_id`, takeover attempt isolation, and atomic root-span completion)**: Persisted deterministic `runs.trace_id` and `runs.committed_lease`, tagged spans with `(attempt, lease)`, opened root Run spans in `Store._start` (marking prior leases `superseded` and broadcasting `attempt_reset` on takeover), and finalized root Run spans atomically inside `Store.finish` before `runs.lease` clears to `NULL`.
4. **OBS-R4 (P2 — Whole-UTC-month `bound_end <= cutoff` retention math and `OBS-01` schema alignment)**: Defined `30d`/`90d` as minimum whole-UTC-month retention windows (`bound_end <= now - retention_days`), updated `observability/spec.md` and `OBS-01` to test distinct calendar months (`M-5`, `M-3`, `M-2` with active wait, `M-1` straddling cutoff) against a fixed UTC clock, and connected `OBS-01`'s verification API directly to `$OBS_UPG` on port `5195`.
5. **OBS-R5 (P2 — Exact SQL gauge definitions)**: Counted active waiting threads via `tasks.status = 'waiting'` (excluding historical answered `runs.state = 'waiting'` rows on finished tasks), added `runs.queued_at` for accurate `oldest_queued_seconds`, and added non-sensitive attribution columns (`ws`, `revision`, `connection_id`, `connection_name`, `model`) to `model_cooldowns`.
6. **OBS-R6 (P2 — Standard OTLP JSON File Exporter schema & Prometheus/OpenMetrics negotiation)**: Standardized `traces.jsonl` on OTLP `{"resourceSpans": [...]}` and `logs.jsonl` on OTLP `{"resourceLogs": [...]}` (`traceId`/`spanId`), and defined `Accept` content negotiation on `GET /metrics` between default Prometheus `0.0.4` (`text/plain; version=0.0.4; charset=utf-8`) and OpenMetrics `1.0.0` (`application/openmetrics-text; version=1.0.0; charset=utf-8` with `# EOF`).
7. **OBS-R7 (P2 — Controllable SSE/scripted `tests/mcp_fixture.py` and shared manual setup)**: Added SSE chunked reasoning/content streaming and multi-step `tool_calls` scripting to `tests/mcp_fixture.py`, shared `$OBS_DIR/obs.env` (`AGENTOS_WORKER_TOKENS`, `AGENTOS_API_URL=http://127.0.0.1:5194`, `AGENTOS_CHANNEL_MAP`), and paused Workers before measuring queue age in `OBS-05`.

### 2026-12-16 — Second design review of add-observability

The user requested a follow-up after an external edit. I reviewed the seven earlier findings against the updated [plan](openspec/changes/archive/2026-12-18-add-observability/design.md) and replaced the [review report](add-observability.md). OBS-R4, R5 and R6 are resolved for the planning stage. I recommended holding Apply pending two privacy corrections. The proposed regex missed a synthetic credential adjacent to Chinese text, and the dashboard would disclose private Run IDs to administrators outside ordinary thread membership. OBS-R3 and R7 still need explicit handling of queued frames during takeover and reproducible manual steps.

All 13 OpenSpec items passed strict validation. I checked the delta titles, scenario coverage, month boundaries, synthetic redaction cases, verification directive parser and temporary channel map. No live database, provider or browser tests ran. The scope and application code are unchanged. The next content update will trigger the final readiness review.

### 2026-12-16 — Round 2/3 independent verification and OpenSpec updates for OBS-R1, OBS-R2, OBS-R3, and OBS-R7

Independently verified all 4 remaining Round 2 findings from [`add-observability.md`](add-observability.md) (`OBS-R4`, `OBS-R5`, and `OBS-R6` having closed in Round 2) against Python 3 Unicode `\b` regex semantics and `src/agentos/store.py` (`parse_verify_directive` at line 59 and `_can_access_task_row` at line 461)—confirming all 4 are genuine—and updated [`specs/observability/spec.md`](openspec/changes/archive/2026-12-18-add-observability/specs/observability/spec.md), [`specs/workspace-access/spec.md`](openspec/changes/archive/2026-12-18-add-observability/specs/workspace-access/spec.md), [`design.md`](openspec/changes/archive/2026-12-18-add-observability/design.md), [`tasks.md`](openspec/changes/archive/2026-12-18-add-observability/tasks.md), and [`testcases.md`](openspec/changes/archive/2026-12-18-add-observability/testcases.md):

1. **OBS-R1 (P1 — CJK-adjacent token redaction & Cookie header line termination)**: Replaced Unicode `\b` boundaries with explicit ASCII credential-character negative lookarounds (`(?<![A-Za-z0-9_...])` / `(?![A-Za-z0-9_...])`) across both full-string redaction and `StreamRedactor` so tokens directly touching Chinese/CJK characters (`"前缀中文ghp_...后缀中文"`) always match, and separated trailing CJK prose onto a new line after `Cookie:` in `OBS-02` so full-line `Cookie:` redaction does not swallow non-header prose.
2. **OBS-R2 (P1 — Uninvited administrator `active_run` privacy on `#observability`)**: Aligned `GET /api/observability` with `Store._can_access_task_row` (`src/agentos/store.py:463`): `active_run` is disclosed only when `user["admin"]` is `True` **and** `r.ws == user["ws"]` **and** the administrator holds current task access to that Run's thread (invited member on an ordinary thread, or same-workspace Channel thread); uninvited same-workspace admins and other-workspace admins see only summary state and `has_active_run`. Updated `OBS-04` to create the private ordinary task as `bob` and test before and after inviting `owner`.
3. **OBS-R3 (P2 — Buffered slow-client frame purge on lease takeover & claim-time root span boundary)**: Purged already-queued old-attempt frames across all WebSocket client `live_queue`s on `attempt_reset`, added active/winning `lease` verification inside pre-send `Store.session_can_deliver_live_frame`, included run claim/takeover in the spec's persisted write boundaries, and added a paused slow-client takeover test to `OBS-02`.
4. **OBS-R7 (P2 — Two-line `/verify` prompt, post-`OBS-03` roster restoration, and cross-terminal `$OBS_DIR` discovery)**: Provided a complete two-line task prompt above `/verify Check evidence completeness` in `OBS-02` (satisfying `parse_verify_directive`), wrote `"${TMPDIR:-/tmp}/agentos-obs-latest-env"` in `Shared Setup` so new terminals load `$OBS_DIR/obs.env` deterministically, and restored `bob`'s `demo/billing` mapping and `alice`'s login at the end of `OBS-03`.

### 2026-12-16 — Third design review of add-observability

The user requested a final readiness decision after the second external update. The [third review](add-observability.md) passed the [proposal](openspec/changes/archive/2026-12-18-add-observability/proposal.md) for Apply with no remaining blockers. The revisions address OBS-R1, R2, R3 and R7. The other three findings remained closed. All 13 OpenSpec checks passed. Offline checks covered 24 credential boundary combinations, the reassembled synthetic sample, the two-line task prompt, roster restoration and shell syntax. The OBS-04 invitation example should use the existing [members endpoint](src/agentos/api.py#L240). The seven implementation tasks remain unstarted, and runtime acceptance has not run. The cycle now waits for the third external update and will then stop without another review.

### 2026-12-16 — Round 3/3 completed: `add-observability` OpenSpec plan approved for `apply`

Verified Round 3/3 of [`add-observability.md`](add-observability.md) (`PASS` — 0 remaining blockers, all 7 findings `OBS-R1` through `OBS-R7` closed) and corrected the `OBS-04` invitation endpoint note in [`testcases.md`](openspec/changes/archive/2026-12-18-add-observability/testcases.md) to match [`src/agentos/api.py:240`](src/agentos/api.py#L240) (`POST /api/threads/<bob_thread>/members`). Verified `openspec validate --all --strict` (`13/13` passed). All three scheduled review rounds are complete; ready to begin `apply` upon user confirmation.

### 2026-12-16 — Independent codebase-grounded OpenSpec self-review of `add-observability`

At the user's request (`"之后你也review一下这些spec"`), performed an independent full-stack review of all 7 planning artifacts under [`openspec/changes/add-observability/`](openspec/changes/archive/2026-12-18-add-observability/proposal.md) against `src/agentos/` (`schema.sql`, `db.py`, `store.py`, `deep_model.py`, `deep_execution.py`, `deep_graph.py`, `model_stream.py`, `model_recovery.py`, `channels.py`, `workspace_events.py`, `api.py`, `main.py`, `sqlite_import.py`), `docs/DATABASE.md`, and all 12 accepted main specs in `openspec/specs/`. Identified and tightened 7 subtle implementation-level details across [`proposal.md`](openspec/changes/archive/2026-12-18-add-observability/proposal.md), [`design.md`](openspec/changes/archive/2026-12-18-add-observability/design.md), [`tasks.md`](openspec/changes/archive/2026-12-18-add-observability/tasks.md), and [`testcases.md`](openspec/changes/archive/2026-12-18-add-observability/testcases.md) without changing user-agreed product scope:

1. **PostgreSQL 16–18 `DETACH PARTITION ... CONCURRENTLY` FK constraint & per-table commit-gated partition caches**: Explicitly specified that `trace_spans` and `trace_payloads` carry outgoing `run TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE` (matching `run_events`) with **no** incoming FK referencing partitioned `trace_spans` (which PostgreSQL rejects during `DETACH PARTITION ... CONCURRENTLY`), and isolated commit-gated partition caches per parent table (`Database.provisioned_table_months`, keeping `Database.provisioned_months` aliased to `run_events` for `sqlite_import.py` compatibility).
2. **`FatalRunError` vs. LangGraph `GraphInterrupt` (`GraphBubbleUp`) span finalization & full tool surface coverage**: Because `FatalRunError` / `BusinessToolError` subclasses `GraphBubbleUp` (`src/agentos/deep_model.py:37`), specified checking `isinstance(exc, FatalRunError)` first (`'superseded'` vs. `'error'`), finalizing non-`FatalRunError` `GraphBubbleUp` (`ask_user` and MCP personal OAuth `interrupt(...)`) spans as `'interrupted'`, covering all tool surfaces (`_business_tool`, `ask_user`, `_FRAMEWORK_TOOLS` including `task`'s `Command` vs. error-`ToolMessage` return convention at `src/agentos/deep_graph.py:340`, `OperationDiscovery` rejections, and `/verify` grader FS tools), and handling pre-observability historical runs (`0` `trace_spans` rows) gracefully.
3. **Quoted JSON header redaction & MCP prose-safe `Bearer` matching**: Extended header redaction (and `StreamRedactor` holdback) to match quoted JSON header pairs (`"Cookie": "sid=..."`) alongside unquoted HTTP header lines, and prevented `Bearer` redaction from clobbering non-secret MCP auth prose (`bearer token`, `bearer auth`, `bearer connection`) even before sentence punctuation.
4. **Lock-hierarchy safety on `worker_heartbeats` & zero-lock `pg_notify`**: Specified `worker_heartbeats.active_run` as unconstrained `TEXT` (no `REFERENCES runs(id)` FK so `15s` heartbeats never acquire `FOR KEY SHARE` locks on `runs`) and required mid-stream `150ms` `pg_notify` calls to hold zero table locks while keeping `Store._start`'s `attempt_reset` `pg_notify` transactional.
5. **Complete low-cardinality `GET /metrics` gauge catalog & cross-workspace admin test precision**: Enumerated the exact `agentos_*` Prometheus/OpenMetrics metric families and label sets in `design.md` (matching `OBS-05` verbatim across both `AGENTOS_METRICS_TOKEN` and `admin` session scrapes), aligned `OBS-04`'s cross-workspace check with `src/agentos/api.py:98-105` (`owner` in `"workspace"` inspecting `GET /api/observability` while a Worker executes a Run in `ws_other`), and provided exact `Store.run_observability_housekeeping(...)` commands in `OBS-01` and `OBS-04`.
6. **Schema identifier consistency & `workspace-branding` UI alignment**: Synced `proposal.md` (`observability_secrets`, `runs.committed_lease`) with `design.md` / `tasks.md` / `testcases.md`, and explicitly documented HTML escaping (`esc(...)`), WCAG 2.1 AA localized status text chips, tabular figures, and non-primary disclosure styling for the `#thread/<id>` trace toggle.

Re-ran `openspec validate --all --strict --no-interactive` (`13/13` passed, `0` warnings) and `git diff --check`. Ready to proceed to `apply` upon user confirmation.

### 2026-12-16 — Completed `apply` implementation for `add-observability`

At the user's instruction (`"压缩上下文，然后apply吧"` / `"能继续了吗"`), completed all seven implementation tasks (`1.1` through `4.2`) in [`openspec/changes/add-observability/tasks.md`](openspec/changes/archive/2026-12-18-add-observability/tasks.md) inside `.worktrees/add-observability` (`feat/add-observability`):

1. **Stateful streaming redaction & partitioned PostgreSQL schema (`1.1`)**: Added [`src/agentos/redaction.py`](src/agentos/redaction.py) (`redact_text`, `redact_value`, `StreamRedactor` with CJK-adjacent ASCII credential lookarounds, `512`-char holdback, and `slice_utf8_frames`) and extended [`src/agentos/schema.sql`](src/agentos/schema.sql), [`src/agentos/db.py`](src/agentos/db.py), [`src/agentos/store.py`](src/agentos/store.py), and [`docs/DATABASE.md`](docs/DATABASE.md) with `runs.trace_id` / `runs.committed_lease` / `runs.queued_at`, workspace-scoped `model_cooldowns` metadata, per-schema `observability_secrets` Fernet key, `worker_heartbeats`, and `DEFAULT`-free UTC monthly partitioned `trace_spans` (`90d` default) and `trace_payloads` (`30d` default) with online `DETACH PARTITION ... CONCURRENTLY` pruning.
2. **GenAI span hierarchy, dual-file OTLP JSONL export, and encrypted live streaming (`1.2`, `2.1`, `2.2`)**: Added [`src/agentos/telemetry.py`](src/agentos/telemetry.py) (`RunTelemetry`, `TurnLiveBuffer`, `ContextVar` span propagation, incremental `input_delta`, and `fcntl.flock`-synchronized rolling `traces.jsonl` + `logs.jsonl` OTLP JSON export), instrumented Router, `MeteredChatModel`, parallel `SubAgent` `invoke_agent` subtrees, `TelemetryToolMiddleware` (including virtual-filesystem `empty_result` detection without altering `Store.tool_call` `file_evidence` linking), `model_recovery.py`, and `channels.py`, exposed `GET /api/threads/{thread}/traces`, and upgraded [`src/agentos/workspace_events.py`](src/agentos/workspace_events.py) with a dedicated autocommit `LISTEN` connection, `attempt_reset` old-lease queue purge, and pre-send session/task/lease verification.
3. **Universal Worker heartbeats, `#observability` API, Prometheus/OpenMetrics exporter, and bilingual UI (`3.1`, `4.1`)**: Added `WorkerHeartbeatDaemon` (`15s` heartbeats, graceful `SIGTERM` draining finishing in-flight runs before exit deletion, `>45s` `stale` classification, and `24h` dead-row cleanup via `Store.run_observability_housekeeping`), added [`src/agentos/observability_api.py`](src/agentos/observability_api.py) (`GET /api/observability` enforcing `Store._can_access_task_row` privacy on `active_run` and `GET /metrics` negotiating Prometheus `0.0.4` vs. OpenMetrics `1.0.0`), updated [`README.md`](README.md), and added [`src/agentos/static/observability.js`](src/agentos/static/observability.js) plus bilingual EN/`zh-CN` updates in `workspace.js`, `strings.js`, `workspace.css`, and cache-busted `index.html`.
4. **Full verification (`4.2`)**: Verified `openspec validate --all --strict --no-interactive` (`13/13` passed), `ruff check src/ tests/` (`0` issues), `mypy --strict src/` (`0` issues across 32 files), `pytest tests/ --ignore=tests/acceptance_ui.py --cov=src/agentos` (`262 passed`, `89%` total coverage), `pytest tests/acceptance_ui.py` (`73 passed`), `python tests/acceptance_mcp_skills.py` (`PASS`), `python tests/acceptance_delegation.py` (`PASS`), `uv build` (`PASS`), and confirmed `0` leftover `test_%` / `acc_%` schemas in `agentos_test`, `0` tables in `public`, and `agentos_dev` / `agentos_uat` untouched. Ready for `verify` (or code review) next.

### 2026-12-17 — Resolved code review findings `OBS-C1` through `OBS-C8`

Reviewed and verified all eight code review findings (`OBS-C1`–`OBS-C3` P1 blockers and `OBS-C4`–`OBS-C8` P2 improvements), reproduced them with failing regression tests (`test_code_review_regressions_obs_c1_through_c8` in [`tests/test_observability.py`](tests/test_observability.py)), and implemented fixes across backend and frontend:

1. **`OBS-C1` (P1 — Closing quote at streaming chunk boundary in [`src/agentos/redaction.py`](src/agentos/redaction.py))**: Pre-redacted closed-delimiter quoted/escaped-quoted sensitive key and HTTP header matches (`_CLOSED_QUOTED_PATTERNS`) in `StreamRedactor.push()` and `abort()` before candidate prefix scanning so a closing quote sitting at the end of a chunk is never mistaken for a new opening quote, and fixed unquoted HTTP header regex backtracking when a quoted header value spans chunks. Verified exhaustively across 2- and 3-chunk splits.
2. **`OBS-C2` (P1 — JSON-encoded string arguments/results in [`src/agentos/redaction.py`](src/agentos/redaction.py) / [`src/agentos/deep_model.py`](src/agentos/deep_model.py))**: Added bounded recursive JSON string parsing in `_redact_inner` (scrubbing `convert_to_openai_messages` `tool_calls[].function.arguments` and JSON `ToolMessage.content`) and extended quoted/escaped-quoted regexes across all `_SENSITIVE_DICT_KEYS` (`password`, `token`, `access_token`, `client_secret`, etc.) while keeping numeric `*_tokens` counters intact.
3. **`OBS-C3` (P1 — `send_lock` race in [`src/agentos/workspace_events.py`](src/agentos/workspace_events.py))**: Moved `_verify_and_classify_live_frame` (`Store.session_can_deliver_live_frame`) and `sub.closed` coordination **inside** `async with send_lock:` immediately prior to `socket.send_json({"live_trace": frame})`, closing the race window when logout, YAML revocation, or Worker lease takeover occurs while waiting for `send_lock`.
4. **`OBS-C4` (P2 — Out-of-order async live chunks in [`src/agentos/telemetry.py`](src/agentos/telemetry.py) / [`src/agentos/deep_graph.py`](src/agentos/deep_graph.py))**: Stamped `seq` synchronously on the Worker event loop and replaced concurrent `asyncio.to_thread` tasks with a single per-Run FIFO sender queue (`RunTelemetry.schedule_live` + `flush_live`).
5. **`OBS-C5` (P2 — Shared message counter between main Agent and Rubric Grader in [`src/agentos/deep_model.py`](src/agentos/deep_model.py))**: Keyed `prior_message_count` by `f"{parent_span_id}:{self.stage}"` so `stage="grader"` and each SubAgent invocation maintain independent `input_delta` histories.
6. **`OBS-C6` (P2 — Duplicate Prometheus/OpenMetrics cooldown series across revisions in [`src/agentos/observability_api.py`](src/agentos/observability_api.py))**: Aggregated `model_cooldowns` with `MAX(c.until)` grouped by `(ws_label, conn_label, model_label, reason)` (plus post-redaction Python deduplication) so each unique label set appears at most once per `/metrics` scrape.
7. **`OBS-C7` (P2 — Truncated >16 KB `input_delta` losing preview text in [`src/agentos/telemetry.py`](src/agentos/telemetry.py) & [`src/agentos/static/observability.js`](src/agentos/static/observability.js))**: Reserved serialized JSON envelope headroom in `compute_input_delta` so `Store.record_trace_span` preserves the truncated `list[dict]` preview, and updated `renderSpanPayload` (`formatPayloadJson`) to render `_preview` strings cleanly alongside the `Truncated at 16 KB` badge.
8. **`OBS-C8` (P2 — Unnecessary live trace subscriptions & DB checks across non-thread windows in [`src/agentos/workspace_events.py`](src/agentos/workspace_events.py) & [`src/agentos/static/workspace.js`](src/agentos/static/workspace.js))**: Scoped browser `live_trace` subscriptions to the currently open `#thread/<thread_id>` (`syncLiveTraceSubscription()` sending `{"subscribe": "live_trace", "thread_id": ...}` on `#thread/<id>` and `{"unsubscribe": "live_trace"}` elsewhere) and filtered notifications by `live_thread_id` before enqueuing or querying PostgreSQL.

### 2026-12-16 — One-off code review of add-observability

The user requested a single review of the implementation without the three-round workflow. I compared the tracked and new files on `feat/add-observability` against `release/baseline` at `28a8084` and the [observability requirements](openspec/changes/archive/2026-12-18-add-observability/specs/observability/spec.md). I recommend holding the merge until the three P1 findings below are fixed. The earlier approval covered the plan. I left the implementation and review report unchanged and started no schedule.

#### P1 findings

- **OBS-C1 — Quoted header values reach live frames.** [StreamRedactor.push](src/agentos/redaction.py#L294) treats the closing quote at the end of a chunk as a possible opening quote for the next key. It scrubs a prefix missing that closing quote. Synthetic Cookie, X-API-Key and Basic Authorization values survived a forced flush through [TurnLiveBuffer](src/agentos/telemetry.py#L579) and frame encryption/decryption. Consume complete quoted pairs before emitting any prefix. Check every split, timer flush and abort, including each individual frame.
- **OBS-C2 — Serialized tool data bypasses key-based redaction.** [OpenAI history conversion](src/agentos/deep_model.py#L383) encodes function arguments as JSON strings. [Tool result capture](src/agentos/deep_graph.py#L460) similarly passes strings into the [redactor](src/agentos/redaction.py#L145). A synthetic password survived in `trace_payloads.input_delta` and the thread traces API. A separate synthetic refresh token in a JSON tool result reached `logs.jsonl`. Scrub parsed structured data in a telemetry-only copy before truncation and serialization. Test malformed data and preserve numeric token counts.
- **OBS-C3 — The socket can send an already revoked frame.** [send_live_traces](src/agentos/workspace_events.py#L326) authorizes before waiting for the shared send lock. With a blocked writer, the test session logged out after dequeue. The database returned `session_invalid` before the lock was released, yet the mock socket received one frame. Simulated task denial and lease takeover had the same result. Dequeue outside the lock, then validate the retained metadata inside the lock immediately before sending. Cover all three transitions while the lock is held.

#### P2 findings

- **OBS-C4 — Live text can arrive out of order.** [Independent thread jobs](src/agentos/telemetry.py#L540) can complete in reverse order. With a delayed first notification, two slices arrived reversed. The [browser](src/agentos/static/workspace.js#L1856) appends in arrival order and a late start clears accumulated text. Serialize delivery per stream and test delayed start and delta notifications.
- **OBS-C5 — Message counts cross independent conversations.** [Counter selection](src/agentos/deep_model.py#L434) inherited the root agent scope during grading. The first grader call in the existing hierarchy test reported eight previous messages for a fresh two-message input. [Subagent scopes](src/agentos/deep_graph.py#L357) also reuse the agent type across invocations. Separate counters by logical transcript and invocation. Test equal-length fresh histories so the second input cannot silently become empty.
- **OBS-C6 — Cooldown samples collide across revisions.** Two active revisions with the same workspace, connection name, model and reason emitted two [samples](src/agentos/observability_api.py#L393) for one label set, with approximately 400 and 600 seconds remaining. Aggregate by exported labels, for example with the maximum remaining time. Check uniqueness in both formats per the [Prometheus exposition rules](https://prometheus.io/docs/instrumenting/exposition_formats/).
- **OBS-C7 — Long input previews disappear.** An 18,000-character input produced a [preview object](src/agentos/telemetry.py#L151) in the API. The [inspector](src/agentos/static/observability.js#L284) only renders arrays. A rendering check showed a truncation warning without any preview text. Preserve a bounded list or render the escaped preview object.
- **OBS-C8 — Live subscriptions fan out to unrelated windows.** [Every signed-in socket](src/agentos/static/workspace.js#L3012) subscribes even on unrelated pages. [Workspace-wide delivery](src/agentos/workspace_events.py#L156) queues each frame and schedules database permission checks for every subscriber. Scope subscriptions to the open thread, unsubscribe on navigation and retain the final authorization check. Verify that unrelated tabs cause no per-frame database work.

All 262 non-browser regression tests, the [observability browser test](tests/acceptance_ui.py#L2306), Ruff, strict mypy, 13 OpenSpec checks and `git diff --check` passed. I used disposable schemas in `agentos_test`, controlled messages, delayed notifications and a mock socket for the extra checks. The remaining browser tests and live provider acceptance were outside this review. All findings remain open.

### 2026-12-16 — Start local services for add-observability

The user asked to bring the services up. I started the [API and managed Worker](src/agentos/main.py) from the feature worktree and the [GitHub MCP server](mcp-servers/github-custom-mcp/README.md) on loopback. I checked the local credential configuration against the existing database, saved a private schema backup and confirmed its archive index before startup. The API initialized the observability tables in PostgreSQL `agentos_dev`, schema `agentos`. The saved environment files and UAT were unchanged.

The workspace and observability asset returned HTTP 200 on port 5184, anonymous session and metrics requests returned 401, and MCP health returned 200 on port 8765. Both listeners stayed on 127.0.0.1. The managed Worker stayed active and idle with a subsequent heartbeat. The enabled Channel synchronized and one new ingestion run completed. I sent no model requests or authenticated MCP calls. The outstanding review findings above remain open.

### 2026-12-16 — Why GLM and DeepSeek both appeared

The user asked why two models were called after startup. A read-only check of run events, model bindings, receipts and trace spans showed one new task using [automatic routing](src/agentos/store.py#L1680) at 21:43:43 China time. The [router](src/agentos/runtime.py#L481) used the workspace default GLM model to select one of four candidates. General Agent v2 then used its [configured model](src/agentos/model_connections.py#L54), DeepSeek Flash, for the answer. Each stage succeeded once. The earlier channel ingestion had no model request. Explicitly mentioning the desired agent on a new task skips automatic selection. No settings were changed and no further action was requested.

### 2026-12-17 — Router and agent roles

The user asked whether the Router counts as an agent. I checked the [routing prompt](src/agentos/runtime.py#L89), [execution flow](src/agentos/runtime.py#L561) and [schema](src/agentos/schema.sql#L20). The Router acts as a dispatcher. It selects an agent ID in a single model step, and the selected version runs the task in the same run. The two roles have separate records and only the executing agent enters the tool loop. No implementation change was requested.

### 2026-12-17 — Built-in web search

The user requested a general web search tool for official documentation, weather and time, with optional proxy support. They chose a built-in catalog entry and keyless sources independent of GLM. I confirmed that Codex also has a search tool and implemented [add-web-search](openspec/changes/archive/2026-12-17-add-web-search/proposal.md) in a separate worktree. The [Worker](src/agentos/web_search.py) uses Exa, Open-Meteo and the system clock. The administrator must grant search on an Agent version. No existing grants, credentials or service proxy settings changed.

Initial direct tests exposed a bot challenge on an HTML search page and a language mismatch for a Chinese city name. I selected Exa and added localized geocoding. Further [tests](tests/test_web_search.py) caught a repeated local hour, malformed upstream content and a needless proxy dependency for offline clocks. The fixes passed 281 backend tests, three focused browser tests, lint, typing, build and OpenSpec validation. Real keyless results reached isolated Worker receipts using a controlled chat model. See [verification](openspec/changes/archive/2026-12-17-add-web-search/verification.md) for unrun live-model checks, deployment considerations and service limits. The development services remain unchanged and the change is open for review.

### 2026-12-17 — Run the web search build locally

The user asked to run the API, Worker and MCP after [web search](openspec/changes/archive/2026-12-17-add-web-search/proposal.md) was implemented. The previous Worker was idle with six completed runs. I backed up the local development schema and checked the archive index, gracefully stopped the two observability processes, then started the API on loopback port 5184 and its managed Worker from this worktree. The unchanged GitHub MCP server remained healthy on loopback port 8765. Both the workspace and MCP health check returned 200. The API served the search branch's localized assets, denied anonymous catalog access and the Worker registered as active with advancing heartbeats after the launcher exited.

The development database remains PostgreSQL `agentos_dev`, schema `agentos`. Run, model request and stored trace counts were unchanged at the follow-up check. This branch does not include the observability UI. No proxy, agent grants or UAT settings were changed. An administrator can enable Web search in the Agent editor for new conversations. No live conversation was submitted.

### 2026-12-17 — Locate the local administrator login

The user asked where to find the local administrator password. I confirmed the private login file contains the expected username and a populated password field and pointed the user to it. No credential was displayed, changed or tested against the service.

### 2026-12-17 — Missing Observability menu

The user asked why Observability was missing. I verified that the API on port 5184 and its Worker run the web search checkout. The served [workspace menu](src/agentos/static/workspace.js) omits Observability and its JavaScript asset returns HTTP 404. The feature remains in the separate `feat/add-observability` checkout. This explains the missing entry regardless of account permissions. No service, branch or permission was changed.

### 2026-12-17 — Single review of the built-in search implementation

The user asked for a code review of web search. I checked the working tree against the [planned behavior](openspec/changes/archive/2026-12-17-add-web-search/specs/web-search/spec.md) and recorded [four reproducible findings](add-web-search.md). I recommend holding the merge until official-source attribution and SQLite import preflight are corrected. Streaming completion and offline time zone handling also need follow-up. The 62 targeted tests passed. The additional checks used controlled responses and disposable schemas in PostgreSQL `agentos_test`. No implementation changes, service restarts or recurring review were performed.

### 2026-12-17 — Fix the four web search findings and restart the local services

The user requested fixes for the [four review findings](add-web-search.md), regression first and then an API and Worker restart. The user clarified that SQLite is no longer used. This supersedes the import preflight recommendation. We addressed the collision during PostgreSQL startup, preserved published and pending plugin ownership and kept existing grants separate from built-in search. The importer was left alone. [Web search](src/agentos/web_search.py) now uses structured source records, consumes complete matching stream replies promptly and resolves installed time zone keys locally.

The [regressions](tests/test_web_search.py) reproduced each issue before correction. The full suite passed 292 tests at 89% total coverage. Three focused UI tests, strict type checks, lint and package build passed. Public documentation, weather and clock lookups succeeded with a controlled chat model. The [verification report](openspec/changes/archive/2026-12-17-add-web-search/verification.md) identifies unexecuted live model and browser steps.

After confirming an idle queue, we restarted the API and managed Worker on the same PostgreSQL database and schema. The workspace returned 200 on port 5184 and Worker heartbeats advanced. GitHub MCP stayed healthy on port 8765 without a restart. No deployment proxy or Agent permissions changed.

### 2026-12-17 — Verify web search before archiving and merging

The user asked for verification, archive on success and a merge into `feat/add-observability`. We checked seven tasks and ten scenarios in the [verification report](openspec/changes/archive/2026-12-17-add-web-search/verification.md). The expanded browser suite found an outdated asset version in the initial document. We refreshed both the translation and workspace script URLs and reran the checks. All 292 automated tests and 73 browser cases passed. A disposable browser workspace also confirmed offline time zone handling and recovery after removing a broken search proxy. Model responses were controlled. Live model selection and final citation wording remain unverified. The [manual cases](testcases/add-web-search.md) match the original.

The [verified search change](openspec/changes/archive/2026-12-17-add-web-search/verification.md) was archived on 2026-12-17. We added the [web search requirements](openspec/specs/web-search/spec.md) and updated the [Agent catalog requirement](openspec/specs/agent-configuration/spec.md), preserving every existing scenario. The next step is local integration into the observability branch.

### 2026-12-17 — Merge the archived web search change into observability

The user requested the local merge into `feat/add-observability` after verification and archive. Both branches originally pointed at `28a8084` with separate working changes. We preserved the existing observability work in `7585a93`, then merged search implementation `ad1a8cc` and [archive](openspec/changes/archive/2026-12-17-add-web-search/verification.md) `b114d71`. The combined Store retains the observability key and search identity. Worker tracing and search dispatch are both enabled. We kept both sets of documentation and recomputed the script URLs from the merged files. The [observability change](openspec/changes/archive/2026-12-18-add-observability/proposal.md) remains active.

On the merged tree all 300 automated tests passed with 89% coverage, as did all 74 browser cases, MCP and skill acceptance, delegation and restart recovery, Ruff, strict mypy, build and all 14 OpenSpec checks. In a disposable PostgreSQL workspace a member could not change grants. The old thread had zero search receipts and spans. In the new thread four successful public lookups produced four matching `execute_tool` spans. The separate browser check recorded four successful offline time zones and one error for a blocked city lookup. A fresh test Worker without that proxy returned Shanghai time and a successful span. These checks used controlled model responses and real public sources. No live model request, remote push or development service switchover was performed for this merge.

### 2026-12-17 — Run the merged search and observability services

The user asked to switch the local API and Worker to the merged branch and restart them. We confirmed the queue was idle, saved a private PostgreSQL schema backup and checked its archive index, then gracefully stopped both search-only processes and started their replacements in `feat/add-observability` at `1a88808`. The API and Worker retained PostgreSQL `agentos_dev`, schema `agentos`, and the existing local configuration. The GitHub MCP process on port 8765 stayed up.

The API returned 200 on loopback port 5184. The workspace, localization, style and [Observability](src/agentos/static/observability.js) assets matched the merged worktree. The anonymous tool catalog, observability and thread trace routes returned 401. Both process working directories matched the merged checkout, and the managed Worker registration and 15-second observability heartbeat advanced after launch. We did not submit a conversation or change Agent grants.

### 2026-12-17 — Find per-conversation traces

The user asked where to view a trace from the Observability dashboard. We checked the [conversation toolbar](src/agentos/static/workspace.js) and [trace inspector](src/agentos/static/observability.js). The dashboard summarizes activity. The Turn trace inspector beside Execution log opens the detailed waterfall for a conversation. A read-only metadata check found a local owner conversation with three spans, including two chat spans. We provided a direct link in chat and left the service and conversation data unchanged.

### 2026-12-17 — Search traces across conversations and compare tasks

The user asked for a global trace list on Observability, searchable links into the correct conversation and a comparison of multiple tasks by turns, tokens and time. The existing collection change had completed its seven tasks. We kept that scope intact and created the [trace explorer](openspec/changes/archive/2026-12-18-add-trace-explorer/proposal.md) on the same branch.

The dashboard now lists accessible runs with metadata filters, pagination and links to the exact run. The comparison covers 2–20 distinct tasks across pages and aggregates each task's own runs. It uses the latest canonical trace for each run, excludes idle gaps and background ingestion, and distinguishes estimates, partial usage and missing values. It includes token and cache breakdowns, elapsed execution, tool errors and estimated cost. Only the conversation inspector opens detailed payloads.

The [API tests](tests/test_trace_explorer.py) and [browser cases](tests/acceptance_ui.py#L2658) exposed stale page changes, a raw run ID in the dashboard and clipped mobile columns. We corrected these and checked inherited access rules against the thread implementation. All 304 automated tests and 76 Chrome cases passed, with 89% aggregate coverage. The [verification report](openspec/changes/archive/2026-12-18-add-trace-explorer/verification.md) records the controlled test scope, and the [casebook](testcases/add-trace-explorer.md) is published. After an idle-queue check we restarted just the API on port 5184. The deployed assets matched the checkout, both endpoints denied unauthenticated requests and Worker and MCP remained online. The change remains open for review.

### 2026-12-17 — Explain repeated task titles in trace search

The user asked whether two trace rows with the same title meant duplicate tasks. A read-only check confirmed one completed task and one conversation with two runs. The first run paused for clarification and a reply started the second run. Both had a single attempt. The [explorer](src/agentos/trace_explorer.py) lists one row per run and [task comparison](src/agentos/static/trace_explorer.js) selects distinct task IDs. No service or implementation changes were made.

### 2026-12-17 — Group traces by task and clarify completed work

The user asked to show one expandable row per task, compare tasks directly and explain the status after answering a clarification. We checked an existing conversation using read-only metadata. The first run had stopped for input. The reply started another run and the final response completed the task. No question was pending.

The [trace explorer](src/agentos/trace_explorer.py) now pages and selects distinct tasks. Status filters and comparison columns use the current task state. The [list](src/agentos/static/trace_explorer.js) expands in run order, identifies search hits and shows all runs in task totals. The conversation inspector and the list distinguish earlier interruptions from a current request for input. No historical run state was rewritten.

The new [API](tests/test_trace_explorer.py) and [browser tests](tests/acceptance_ui.py#L2658) first reproduced duplicate rows, a completed task leaking through the waiting filter, split pagination and a clipped status on phones. The final regression passed 306 tests and 77 Chrome cases, including the update while the task stayed expanded. The build and [verification](openspec/changes/archive/2026-12-18-add-trace-explorer/verification.md) passed and the [manual cases](testcases/add-trace-explorer.md) were refreshed. After checking for active work we restarted only the local API. The Worker and MCP stayed online. The change remains open for review.

### 2026-12-18 — Verify and archive the trace explorer

The user asked to verify the task-grouped trace explorer and archive it if the checks passed. The [verification report](openspec/changes/archive/2026-12-18-add-trace-explorer/verification.md) maps the six completed tasks to two requirements and six scenarios. The full suite passed with 306 tests, 89% statement coverage and 77 Chrome cases. The retry check, two additional checks for inherited access and selection limits, type checks, lint and build passed. A separate API and Worker in a disposable PostgreSQL test schema completed the real-model acceptance case. The task totals matched the model receipt and the trace ID matched the inspector. The temporary processes and schema were removed.

We refreshed the [manual cases](testcases/add-trace-explorer.md), synchronized the [trace explorer specification](openspec/specs/trace-explorer/spec.md), and confirmed its purpose and all requirement and scenario blocks matched the delta. The [archived change](openspec/changes/archive/2026-12-18-add-trace-explorer/proposal.md) retained all seven files. The separate add-observability change remains active.

### 2026-12-18 — Verify observability and commit both archives together

The user requested verification of add-observability, archive on success and one local commit with the trace explorer. We verified all seven tasks and eleven scenarios across observability, workspace access and navigation. The full run passed 306 automated tests with 89% statement coverage, 77 Chrome cases, MCP and skills acceptance, delegation recovery, Ruff, strict mypy and the package build. In disposable PostgreSQL schemas both standalone and managed Workers drained on SIGTERM, completed their tasks and removed their heartbeats. Four concurrent writers produced valid, correlated rolling trace and log files. The post-test check found no test or acceptance schemas and no public tables.

We corrected the local database connection, fixture arguments, waiting counter and English descriptions in the [manual cases](testcases/add-observability.md). The revised setup created three test accounts and the schema was removed. The [verification report](openspec/changes/archive/2026-12-18-add-observability/verification.md) records the exercised paths and limits. We published the [observability specification](openspec/specs/observability/spec.md), updated the [access](openspec/specs/workspace-access/spec.md) and [navigation](openspec/specs/workspace-branding/spec.md) requirements, and checked that unrelated requirements stayed intact. We grouped the [observability archive](openspec/changes/archive/2026-12-18-add-observability/proposal.md) with the [trace explorer archive](openspec/changes/archive/2026-12-18-add-trace-explorer/proposal.md), its implementation and the acceptance guides for the requested local commit. No active OpenSpec changes remain.

### 2026-12-16 — Coordinate review and fixes through the change report

The user requested one-minute checks, a separate Fix skill and serialized work. I updated the personal `$openspec-review-cycle` skill and installed `$openspec-fix-cycle`. A paired cycle uses one heartbeat for both roles. After resolving and verifying feedback, Fix replaces the entire report with `reviewed`. Review also accepts the earlier spelling `reivewed`. The helper preserves the last report in local Git metadata and holds a repository-wide reservation across worktrees. Only an explicit handoff advances the cycle. The third handoff closes it without a fourth review.

Both skills passed validation. Seven isolated helper tests passed, including concurrent claims, stale verification and final handoff. The user deferred the live paired workflow until the next change. The existing `add-observability` heartbeat remains review-only and now checks every minute for the external editor's final marker. I preserved the round-three report and left the proposal and manual cases unchanged.

### 2026-12-16 — PostgreSQL startup on macOS

The user asked how to start PostgreSQL automatically. Homebrew and launchd confirmed that PostgreSQL 18 already starts when the local user logs in. A read-only readiness check confirmed that the server accepts connections on port 5432. I explained how to switch to a system service that runs under the data directory owner if startup before login is needed. No service was restarted or reconfigured.

### 2026-12-16 — Stop the add-observability handoff check

The user no longer needed the scheduled check. I deleted the one-minute `add-observability` heartbeat and confirmed its removal. The third review report and both reusable skills remain available. No further checks are scheduled for this cycle.

### 2026-12-16 — Check Fix skill discovery in Antigravity

The user asked whether Antigravity had the Fix skill. I found `openspec-fix-cycle` and its shared Review helper in Codex's personal skills directory. Antigravity's global folder links ten other OpenSpec skills. Neither the Fix skill nor a discovery entry for it was present in the checked global or project locations. I left the installations and schedules unchanged.

### 2026-12-16 — Share Review and Fix between Codex and Antigravity

The user wants either app to handle fixes. I kept both personal skills in Codex and linked `openspec-review-cycle` and `openspec-fix-cycle` into Antigravity's global skills directory. The instructions now distinguish separate roles in the same worktree from a single conversation handling both roles. I confirmed both names in Antigravity CLI's `/skills` panel and validated both installations. Seven helper tests passed. In disposable repositories, I exercised three handoffs in each direction through the two installed paths, including mutual exclusion and restoration of the final report. These checks used synthetic reports. No live change or recurring task was started.

### 2026-12-18 — Update the main checkout after PR #9

The user asked to switch to `release/baseline` and pull the latest code. The main checkout already had that branch checked out. We fetched origin and fast-forwarded six commits from `28a8084` to [6e99f30](https://github.com/tinywysnight-collab/tiny-super-agent/commit/6e99f30ed515921b3c912efa25507b6ac56853ba), which includes [PR #9](https://github.com/tinywysnight-collab/tiny-super-agent/pull/9). All five existing local discussion entries were restored byte for byte. The other worktrees and running services were left unchanged.

### 2026-12-18 — Restart the local services from the release baseline

The user asked to restart the API, Worker and GitHub review MCP server with the latest code on `release/baseline`. We confirmed the branch matched origin at [6e99f30](https://github.com/tinywysnight-collab/tiny-super-agent/commit/6e99f30ed515921b3c912efa25507b6ac56853ba), synchronized both environments from their lockfiles and checked that the Worker was idle and the queue empty. All three old processes exited gracefully. We started the services from the main checkout with the existing loopback ports and PostgreSQL database `agentos_dev`, schema `agentos`. The API served six assets matching the checkout, the Worker renewed its heartbeat and the MCP server completed initialization and listed six read-only tools. These local checks did not call a model or the GitHub API.

### 2026-12-18 — Explore Watchdog intervention and recovery

The user asked how to improve the proposed deterministic rules and optional model review after Observability. We revisited the PR #7 empty searches and checked the [virtual filesystem and budget middleware](src/agentos/deep_graph.py), [trace fields](src/agentos/telemetry.py), [stream timers](src/agentos/model_stream.py) and [checkpoint recovery](src/agentos/deep_execution.py). No active OpenSpec change was found.

The recommendation is to flag a confirmed unavailable search scope immediately, track repeated outcomes per agent invocation and separate in-flight stalls from completed turns that add no evidence. Start with observation and targeted hints. Reserve a resumable wait for persistent, well-supported blockers and preserve the [uncertain-write safeguards](tests/test_checkpoint_rerun.py). Keep optional goal review advisory and account for its cost. Thresholds, rollout and the scope of automatic pauses remain open for calibration against traces. This was a design discussion only.

### 2026-12-18 — Explain the task status after PR #9 merged

The user asked why the task for [PR #9](https://github.com/tinywysnight-collab/tiny-super-agent/pull/9) did not reflect its merge. GitHub confirmed the merge at 16:41:46 Shanghai time. The repository feed cursor reached that timestamp and the channel reported no error. A read-only database check found only the initial `channel_ingest` record, already completed at creation at 16:40:31, and no Agent execution. The [channel handler](src/agentos/channels.py) reuses the existing thread and checks for mentions. The [channel table](src/agentos/schema.sql) has no PR state field. We recommended displaying GitHub state separately from Agent execution status. No product code or task data changed.

### 2026-12-18 — Plan Watchdog V1 and make interventions visible

The user approved deterministic V1, deferred the side model to V2 and requested OpenSpec new and fast-forward only. They asked whether a healthy ten-minute PR review would be interrupted and how to find affected tasks. The [design](openspec/changes/archive/2026-12-18-add-watchdog/design.md) defaults to observation. Even under enforcement, elapsed time, volume and turn count alone cannot interrupt productive work. A long single call can raise a diagnostic. Existing Agent budgets and timeouts still apply.

The [trace explorer delta](openspec/changes/archive/2026-12-18-add-watchdog/specs/trace-explorer/spec.md) separates observations, actual interventions and historical pauses from current task status. A member can follow a matched run to the decision, evidence and outcome. The [proposal](openspec/changes/archive/2026-12-18-add-watchdog/proposal.md), four deltas, design, [19 tasks](openspec/changes/archive/2026-12-18-add-watchdog/tasks.md) and [16 manual cases](openspec/changes/archive/2026-12-18-add-watchdog/testcases.md) were prepared. Strict change validation passed. The cases reference all 32 scenario titles, including retained scenarios. WD-02 covers a productive 10.5-minute review and WD-13 covers finding affected tasks. Implementation, running the cases and publishing the verified guide remain pending.

### 2026-12-18 — Review and refine Watchdog and GitHub status OpenSpec changes

The user asked to review the newly drafted OpenSpec changes after ten minutes for modified behaviors and missing requirements, and then requested applying the updates directly to the specification artifacts. We reviewed [add-watchdog](openspec/changes/archive/2026-12-18-add-watchdog/proposal.md) and [sync-github-task-status](openspec/changes/archive/2026-12-18-sync-github-task-status/proposal.md) against the accepted specifications and runtime code.

We updated [add-watchdog](openspec/changes/archive/2026-12-18-add-watchdog/design.md) across six deltas ([watchdog](openspec/changes/archive/2026-12-18-add-watchdog/specs/watchdog/spec.md), [agent-configuration](openspec/changes/archive/2026-12-18-add-watchdog/specs/agent-configuration/spec.md), [observability](openspec/changes/archive/2026-12-18-add-watchdog/specs/observability/spec.md), [task-conversations](openspec/changes/archive/2026-12-18-add-watchdog/specs/task-conversations/spec.md), [trace-explorer](openspec/changes/archive/2026-12-18-add-watchdog/specs/trace-explorer/spec.md), and [interface-localization](openspec/changes/archive/2026-12-18-add-watchdog/specs/interface-localization/spec.md)), [tasks.md](openspec/changes/archive/2026-12-18-add-watchdog/tasks.md), and [testcases.md](openspec/changes/archive/2026-12-18-add-watchdog/testcases.md) (covering all 47 scenarios): added an optional per-Agent `watchdog_mode` ceiling override capped by the Worker rollout mode, Worker `watchdog_mode` heartbeats plus 24-hour `#observability` and low-cardinality `/metrics` gauges, durable `runs.watchdog_summary` metadata resilient to 90-day `trace_spans` partition pruning, `completed` framework receipt semantics for `path_correction` and `child_returned` without synthetic `tool_failures`, `Execution log` reasons, `POST /api/tasks/{task}/rerun` checkpoint decision reconciliation across mode downgrades, in-place localization of system Watchdog diagnoses and canonical recovery option buttons without translating `ask_user` options, and Watchdog markers in per-run and per-call execution tables. We also updated [sync-github-task-status](openspec/changes/archive/2026-12-18-sync-github-task-status/design.md), its [event-channels](openspec/changes/archive/2026-12-18-sync-github-task-status/specs/event-channels/spec.md) and [trace-explorer](openspec/changes/archive/2026-12-18-sync-github-task-status/specs/trace-explorer/spec.md) deltas, [tasks.md](openspec/changes/archive/2026-12-18-sync-github-task-status/tasks.md), and [testcases.md](openspec/changes/archive/2026-12-18-sync-github-task-status/testcases.md) (all 6 scenarios) to cover historical Issue reconciliation, preservation of conversation-tree activity order during historical backfills, and full manual casebook blocks. Product implementation for `add-watchdog` and the remaining tasks in `sync-github-task-status` remain open.

### 2026-12-18 — Reconcile GitHub status and display both execution reports

The user requested independent GitHub and Agent states, historical PR synchronization and the two tables previously used for PR evaluation. We located the earlier PR #2 model comparison and PR #7 step reports. The user wanted both views in AgentOS. The [change](openspec/changes/archive/2026-12-18-sync-github-task-status/proposal.md) also covers older linked issues and preserves conversation ordering. The task list, Router, conversation tree, trace explorer and thread show the GitHub lifecycle separately. Observability now compares individual runs across one or more tasks, with model steps in the conversation inspector and a labeled receipt fallback for single-attempt history.

We restarted the local API and Worker and confirmed PRs [#7](https://github.com/tinywysnight-collab/tiny-super-agent/pull/7), [#8](https://github.com/tinywysnight-collab/tiny-super-agent/pull/8) and [#9](https://github.com/tinywysnight-collab/tiny-super-agent/pull/9) each received one merge update with no extra model work. PR #7 matched the original 11 calls, 501,790 tokens and 34 tool calls. The [verification report](openspec/changes/archive/2026-12-18-sync-github-task-status/verification.md) records 309 passing automated tests, 89% coverage, 78 passing Chrome cases, the independent Watchdog validation warning and the limits of live checks. The [manual casebook](testcases/sync-github-task-status.md) is published. The change remains active for review.

### 2026-12-18 — Check Review and Fix scheduling and mutual exclusion

The user asked whether the two OpenSpec cycle skills poll every minute and skip overlapping work. Both use the same repository-wide reservation across linked worktrees. A configured cycle checks once per minute and skips a busy check without advancing the round. The seven isolated tests in `openspec-review-cycle/scripts/test_cycle.py` passed. A separate disposable-repository check confirmed both directions of exclusion. No local Codex schedule or active reservation was present at inspection. Antigravity links to the same skills, but its running schedules were not verified. No cycle was started or changed.

### 2026-12-18 — Check cycle skill installations

The user asked which clients have both cycle skills. Codex lists both. Antigravity links to the same manifests and shared helper. Neither skill appeared in the Claude Code, Gemini CLI or shared agent skill directories checked. The Claude and Gemini CLI commands were unavailable on the current PATH, so their live catalogs remain unverified. No installation or scheduling changes were made. The [earlier lock check](#2026-12-18--check-review-and-fix-scheduling-and-mutual-exclusion) covers the shared helper.

### 2026-12-18 — Clarify the scope of three-round reviews

The user asked whether the cycle was limited to specs. The [observability plan](openspec/changes/archive/2026-12-18-add-observability/proposal.md) went through a planning review with no extra tracked paths. Its implementation received a separate one-off review. The cycle can include source and tests through repeated `--include` arguments at startup. Planning fixes stay within the planning artifacts. No workflow changes were requested or made.

### 2026-12-18 — Select spec or code for three Review and Fix rounds

The user requested a startup choice for the two personal OpenSpec cycle skills. Both Codex and Antigravity now resolve the same updated skills. A new cycle defaults to spec. Code mode selects implementation and test paths from the requested change and passes them as explicit includes. Each mode runs three Review and Fix pairs with the same one-minute checks and repository-wide reservation. New code reports use `<change>.code.md` so the completed spec report remains intact. Existing reports retain their paths. This extends the [earlier scope discussion](#2026-12-18--clarify-the-scope-of-three-round-reviews).

The 13 isolated tests in `openspec-review-cycle/scripts/test_cycle.py`, Ruff, strict mypy and manifest checks passed. The installed Antigravity path also passed the two-mode handoff test. No live change or timer was started. Real model behavior remains untested.

### 2026-12-18 — Finalize verification and archive sync-github-task-status

The user asked to finish `sync-github-task-status` first. We verified all six tasks (`1.1` through `1.4`, `2.1`, and `2.2`) against the implementation, enforced ascending key ordering on `retry_details` updates in [channels.py](src/agentos/channels.py), and tightened requirement lengths in [add-watchdog](openspec/changes/archive/2026-12-18-add-watchdog/proposal.md) so project-wide strict validation succeeds without warnings.

Ruff, strict mypy, `uv build`, 309 automated tests with 89% coverage, the targeted Chrome UI acceptance checks, and `openspec validate --all --strict` all passed. We archived [2026-12-18-sync-github-task-status](openspec/changes/archive/2026-12-18-sync-github-task-status/proposal.md), synced its deltas into [event-channels](openspec/specs/event-channels/spec.md) and [trace-explorer](openspec/specs/trace-explorer/spec.md), confirmed byte equality of [sync-github-task-status.md](testcases/sync-github-task-status.md) and updated [testcases/README.md](testcases/README.md). Only `add-watchdog` remains active in `openspec/changes/` (`16/16` items passing `openspec validate --all --strict`).

### 2026-12-18 — Review the Watchdog plan without automated fixes

The user requested three rounds of [Watchdog](openspec/changes/archive/2026-12-18-add-watchdog/proposal.md) spec review and explicitly excluded Fix. [Round one](add-watchdog.md) identified conflicting takeover billing rules, an unreachable pending-pause test setup, an unspecified general-purpose child mode, a whole-month pruning fixture error and ambiguous 24-hour counters. Strict change validation passed and the manual casebook references all 47 scenario titles. No planning or implementation files changed. The one-minute review-only check awaits an external handoff before round two.

### 2026-12-18 — Relocate the two shared cycle skills

The user reported that Antigravity denied access to the original Codex-backed skill links. Both skill directories now reside under Antigravity's global skills folder, with Codex linking back to them. All six files retained their hashes. Both paths passed manifest checks, the 13 isolated helper tests passed and two temporary repositories confirmed mutual exclusion in both directions. The [Watchdog](openspec/changes/archive/2026-12-18-add-watchdog/proposal.md) review schedule and handoff were left intact. This session did not start Fix. Antigravity's own protected reader still needs a live retry.

### 2026-12-18 — Review the General Agent tool set

The user asked which general tools to add and whether editing and search already exist. We checked the [runtime tool list](src/agentos/deep_graph.py), [tool exposure test](tests/test_worker_plugins.py) and [Agent permissions](openspec/specs/agent-configuration/spec.md). The engine already provides `edit_file`, `grep` and `glob` in the thread's virtual filesystem. The optional [web search](src/agentos/web_search.py) returns excerpts. We recommended prioritizing public page reading, attachment parsing and downloadable outputs, then considering isolated computation and scheduling. Priorities remain open. No product code or configuration changed.

### 2026-12-18 — Compare coding agent tools

The user asked whether Codex and OpenCode have similar tools. We checked the [Codex CLI instructions](https://github.com/openai/codex/blob/main/codex-rs/protocol/src/prompts/base_instructions/default.md), [OpenCode tools](https://opencode.ai/docs/tools/) and [Claude Code reference](https://code.claude.com/docs/en/tools-reference). All three support file search and edits. Some expose dedicated tools and others use shell commands, depending on model and platform. For AgentOS, we recommended keeping the current file tools and prioritizing page retrieval for research or authorized repository access for code review. No implementation was requested or started.

### 2026-12-18 — Resolve round-one Watchdog spec review findings

The user joined the [add-watchdog](openspec/changes/archive/2026-12-18-add-watchdog/proposal.md) spec cycle as Fix in Antigravity after relocating the shared skills. We claimed round 1 (`mode=spec`, `role=fix`) and resolved `WD-R1` through `WD-R5` within `openspec/changes/add-watchdog/`:

- **WD-R1**: Separated canonical winning/active-attempt Watchdog decisions, badges, step rows, turn counts and execution durations from run-wide billing totals (`model_requests`, `model_calls`, tokens, cache, `estimated_usd` and tool counts), preserving all valid pre-expiry receipts across attempts (`1,000 + 600 = 1,600` in `WD-16`) while rejecting post-expiry late callbacks.
- **WD-R2**: Defined ordered pre-model nodes (`watchdog_decide` → `watchdog_act`) where `watchdog_act` checks budget/deadline precedence before consuming `pending_decision`, and updated `WD-11` to reach genuinely persisted `wrap_up` (`max_model_calls=5`) and `pause` (`max_model_calls=6`) checkpoints verified via `audit checkpoint` across `enforce`, `nudge` and `observe` reruns (keeping `T6 model_http_503` as a separate dispatch control).
- **WD-R3**: Specified that built-in `general-purpose` subagents inherit their calling parent's effective mode while configured workspace specialists resolve `min(worker_mode, specialist_version_mode)` from their own pinned `task_delegate_versions` independently of the parent (`WD-12`).
- **WD-R4**: Aligned `WD-13` with whole-UTC-month `bound_end <= now - 90 * 86400` pruning (`M_expired` detaching with `spans = 0` vs `M_retained` straddling partition remaining attached) before confirming `Paused` survival via `runs.watchdog_summary`.
- **WD-R5**: Specified `runs.watchdog_summary.last_event_at >= now - 86400`, active-plus-committed canonical run inclusion, 1-per-run deduplication, mutually exclusive `paused` / `intervened` / `observed` 24-hour buckets independent of prior runs on the same task, live non-stale `agentos_watchdog_workers{mode}` series, and exact numeric expectations in `WD-13`.

Snapshot `5f016dda342f1a50314de0b00eec85952d243a8aa381637fa2a4ef52d5fccfeb` passed `openspec validate --all --strict` (16/16), 47/47 scenario coverage, requirement length (`<= 500`), relative link checks and `utc_month_bounds` verification across month boundaries. Round 1 handoff acknowledged; one-minute Fix polling continues for rounds 2 and 3.

### 2026-12-18 — Include tool ownership in the planned tools change

The user asked who implements each tool and requested that the upcoming OpenSpec change to improve general tools **include the implementation source of each tool**. When drafting that change, distinguish upstream behavior, AgentOS extensions and enablement conditions for existing and proposed tools. Use the [earlier comparison](#2026-12-18--compare-coding-agent-tools) as context. The candidate additions and priorities remain open.

We ran the [AgentOS graph](src/agentos/deep_graph.py) with a recording fake model and in-memory checkpoints. With no business grants the main model received ten tools. Deep Agents 0.7.46 implements `ls`, `read_file`, `write_file`, `edit_file`, `delete`, `glob`, `grep` and `task`. LangChain 1.5.2 implements `write_todos`. AgentOS defines `ask_user` using LangGraph interrupts and [resumes the conversation](src/agentos/deep_execution.py). Granting [web_search](src/agentos/web_search.py) added one AgentOS tool for web, weather and local time. The probe checked tool binding without calling external services.

AgentOS configures versioned permissions, scope isolation, receipts and tracing. MCP servers and wheel packages supply their own implementations, including this repository's [six GitHub review tools](mcp-servers/github-custom-mcp/src/github_custom_mcp/server.py). For the future design, evaluate the framework's optional `execute` with a sandbox backend and multimodal `read_file` before proposing new tools. The current graph excludes `execute`. Image and PDF handling through AgentOS was not tested. No OpenSpec change was created or product code modified.

### 2026-12-18 — Follow up on the Watchdog planning review

After the external handoff, [round two](add-watchdog.md) closed WD-R1 through WD-R5 at the planning stage. WD-R6 identifies a mismatch in [WD-13](openspec/changes/archive/2026-12-18-add-watchdog/testcases.md#L207) between the event-time pause gauge and the [run queue-time filter](src/agentos/trace_explorer.py#L58). All 16 strict validations passed. The 16 cases reference all 47 scenario titles. Review remains read-only and awaits the next external handoff.

### 2026-12-18 — Resolve round-two Watchdog spec review finding (WD-R6)

We claimed round 2 (`mode=spec`, `role=fix`) for [add-watchdog](openspec/changes/archive/2026-12-18-add-watchdog/proposal.md) and resolved `WD-R6` in [design.md](openspec/changes/archive/2026-12-18-add-watchdog/design.md#L92) and [testcases.md](openspec/changes/archive/2026-12-18-add-watchdog/testcases.md#L201) (`WD-13`): pinned the active waiting run's `queued_at` to `now - 12m`, kept `watchdog_paused_24h = 2` (`last_event_at >= now - 86400`), updated Trace Explorer **Paused + Last 24 hours** to expect `1` task (because `COALESCE(r.queued_at, t.created) >= now - 86400` and `paused = true` must hold on the same run, excluding the `now - 25h` Run 1 and unpaused Run 2), and specified clearing the time and status filters back to `Paused` (`4` tasks) before running `prune spans 90`. Snapshot `6640ac1458acd24230b82366b0f4bad578455c4089169762739571102ffe1b8e` passed `openspec validate --all --strict` (17/17) and 47/47 scenario and filter arithmetic checks. Round 2 handoff acknowledged; waiting for round 3 closure review.

### 2026-12-18 — Resume the Watchdog schedule and complete the third spec review

The user asked to resume the existing one-minute review schedule and run round three without Apply. We restored the schedule and [published a passing third review](add-watchdog.md). WD-R1 through WD-R6 are closed at the design stage. Across 12 reference months, [WD-13](openspec/changes/archive/2026-12-18-add-watchdog/testcases.md#L207) consistently counted two runs with recent pauses, one task whose paused run was queued in the last day, and four tasks with only the Paused filter. All 17 strict OpenSpec checks and 13 focused baseline tests passed. The 16 manual cases reference all 47 scenario titles. The schedule awaits the final external Fix acknowledgment. No Apply or Watchdog end-to-end acceptance ran. The [long review case](openspec/changes/archive/2026-12-18-add-watchdog/testcases.md#L35) remains for implementation testing.

### 2026-12-18 — Acknowledge clean round-three Watchdog spec closure and stop Fix polling

We claimed round 3 (`mode=spec`, `role=fix`) for [add-watchdog](openspec/changes/archive/2026-12-18-add-watchdog/proposal.md). The [round-three closure report](add-watchdog.md) carried verdict `pass` (`通过`) with zero open findings or remaining conditions (`WD-R1` through `WD-R6` all closed). Per `openspec-fix-cycle`, we verified unchanged snapshot `6640ac1458acd24230b82366b0f4bad578455c4089169762739571102ffe1b8e` without manufacturing edits (`openspec validate --all --strict` 17/17 passed), acknowledged the final round-three handoff for the reviewer's `finish` step, and stopped the Antigravity one-minute Fix schedule. Implementation (`apply`) of `add-watchdog` remains awaiting the user's go-ahead.

### 2026-12-18 — Finish Watchdog review polling

The final external handoff was received. The helper restored the [passing third-round report](add-watchdog.md), marked the three-round spec cycle complete and released its reservation. The local Review heartbeat was deleted. WD-R1 through WD-R6 are closed for planning. No fourth review, Fix or Apply was run by this check.

### 2026-12-18 — Plan general tools, narrow execution scope and set selection defaults

The user requested a change to improve common Agent tools and keep their implementation sources visible in the specs. We created [improve-general-agent-tools](openspec/changes/improve-general-agent-tools/proposal.md). After initially choosing per-Agent execution, the user explicitly moved sandboxed Shell and Python to a future standalone change. We removed those requirements and kept the current command restriction. No separate execution change was opened.

The user then asked to include the other tools offered by open-source agents unless unusually complex. The [design](openspec/changes/improve-general-agent-tools/design.md) maps the Codex, OpenCode and Deep Agents catalogs to retained, extended, new and provider-supplied capabilities. It explains the deferrals for host-dependent tools, persistent background work and privileged control flows.

The user specified that system tools start checked, administrators can uncheck them, MCP starts unchecked and every tool needs a functional description in the UI. The [Agent configuration delta](openspec/changes/improve-general-agent-tools/specs/agent-configuration/spec.md) covers 23 system tools, explicit empty selections and independent MCP resource access. We proposed retaining prior permissions on upgrade and keeping wheel tools unchecked. The [localization delta](openspec/changes/improve-general-agent-tools/specs/interface-localization/spec.md) covers inline help in both languages on phones and desktops.

All four planning artifacts are ready. Strict validation passed project-wide (17/17). The [22 manual cases](openspec/changes/improve-general-agent-tools/testcases.md) reference all 53 scenarios across nine deltas. The 23 system rows match the 23 UI descriptions. The [28 implementation tasks](openspec/changes/improve-general-agent-tools/tasks.md), case execution, publication and archive remain open. No product code, live Agent settings or accepted specs changed in this planning session.

### 2026-12-18 — Review and tighten improve-general-agent-tools planning artifacts

The user asked for a full review and revision of [improve-general-agent-tools](openspec/changes/improve-general-agent-tools/proposal.md). Cross-checking the proposal, design, nine capability deltas, task list and manual casebook against the current FastAPI/PostgreSQL codebase, installed `deepagents 0.7.46` / `langchain 1.5.2` / `mcp` SDK internals, and active Watchdog work surfaced eight concrete architectural and implementation gaps, which we resolved across [proposal.md](openspec/changes/improve-general-agent-tools/proposal.md), [design.md](openspec/changes/improve-general-agent-tools/design.md), [model-connections](openspec/changes/improve-general-agent-tools/specs/model-connections/spec.md), [http-mcp-connections](openspec/changes/improve-general-agent-tools/specs/http-mcp-connections/spec.md), [tasks.md](openspec/changes/improve-general-agent-tools/tasks.md) and [testcases.md](openspec/changes/improve-general-agent-tools/testcases.md):

1. **Deep Agents 0.7.46 required middleware & tool deselection**: Accounted for `create_deep_agent`'s mandatory `FilesystemMiddleware` / `SubAgentMiddleware` and auto-inserted `general-purpose` subagent by passing filtered `tools=[...]` to `MeteredFilesystemMiddleware`, stripping main-only tools (`search_history`, `rename_thread`, `send_update`, `export_file`) from `general-purpose`'s explicit tool list, placing a late-stage scope tool-filter middleware after `SubAgentMiddleware`, suppressing specialist prompt injection and mounts when `task` is off, omitting `"tools"`/`"tool_choice"` on empty toolsets, denying `/attachments/**` and `/generated/**` across `ls`/`glob`/`grep` when `read_file` is off, filtering disabled tool hints from `_aprocess_large_message`, and separating wheel-upload `RESERVED_TOOL_NAMES` from `_RESERVED_MODEL_NAMES` wire-name aliasing so `GT-02`'s `web_fetch` wheel coexists with built-ins while preserving historical checkpoint `wire_name` hashes.
2. **Per-attempt media hydration across Primary → Fallback (`GT-09`)**: Aligned `model-connections` and `GT-09` with per-run `run_model_bindings` revision pinning, set explicit `False` profile flags so `UnsupportedContentMiddleware` never treats missing profile keys as supported, and moved media hydration inside `MeteredChatModel._agenerate` per dispatch attempt (emitting ephemeral post-tool `user` blocks rather than `role: "tool"`, reserving deterministic metadata-derived media token estimates instead of base64 lengths, preventing binary dispatch on internal failover to a text-only fallback, and isolating HTTP 400/415/422 format rejection from streaming/reasoning retry heuristics).
3. **Crash-safe in-flight supplement absorption (`GT-15`, `GT-16`)**: Defined how supplements queued during an active run wake `sleep` without holding DB connections, enter the main Agent's next turn once via `ConversationMiddleware`, and stay `state = 'queued'` until `Store.finish` commits the active run's winning checkpoint (`completed` or `waiting`), atomically marking delivered supplement runs `included` and advancing `thread_checkpoints.input_seq` so supplements are neither lost on Worker crash nor re-executed as separate runs.
4. **Manual compaction budget propagation (`GT-14`)**: Specified sharing a single `SummarizationMiddleware` instance with `SummarizationToolMiddleware` in `create_deep_agent` and re-raising `GraphBubbleUp` / `FatalRunError` (`run_turn_limit`, `run_input_budget`, `run_deadline`, `superseded`) before stock `SummarizationToolMiddleware._arun_compact`'s broad `except Exception` handler swallows hard run limits.
5. **Typed owner-only `rename_thread` confirmation (`GT-17`) & `messages.kind`**: Added durable `tasks.title_revision` and a dedicated typed confirmation endpoint rejecting free-text replies, attachments and non-owner callers (HTTP 403 while keeping the proposal open for the creator), distinguishing idempotent same-`request_id` retries from HTTP 409 new-`request_id` replays, and excluding `messages.kind = 'progress'` from `model_history`, draft extraction and question-option matching.
6. **Endpoint-bound MCP resource grants & non-read-only invalid-image persistence (`GT-18`, `GT-19`)**: Versioned resource grants by endpoint identity (`builtin:mcp_resources:<server_id>:<identity_gen>`) so URL/auth/OAuth changes retire old grants on existing Agent versions while token rotation preserves them, included personal-auth resource grants in `Store.thread` connection banners, mapped `-32601` to recoverable `mcp_method_not_supported`, and specified persisting definitive `mcp_invalid_image_output` outcomes on `pending_tool_writes` so malformed image responses from non-read-only MCP tools neither repeat provider execution on recovery nor misclassify as `tool_outcome_unknown`.
7. **Dial-pinned `web_fetch` & batch patch conflict semantics (`GT-04`, `GT-10`)**: Specified dial-time DNS validation + IP pinning via a custom `httpcore` network backend (preserving canonical IDNA host for TLS SNI and `Host` with streaming 1 MiB wire and decoded limits) and aligned `apply_patch` sibling-batch overlap rejection (`batch_conflict` with `_file_data_reducer` `None` tombstones) so independent single-file writes in the same turn complete cleanly per `GT-10`.
8. **Diagnostic payload sanitization & schema bootstrap (`GT-22`)**: Extended the allowlisted tool-metadata sanitizer to `parse_calls`, `Store.tool_call`, `TelemetryToolMiddleware`, `compute_input_delta` (sanitizing tool call arguments and tool/media result blocks on subsequent turns), live frames and OTLP JSONL exports, and required registering all additive tables/columns in `Store._initialize_schema_locked` while preserving `versions.system_tools = NULL` on `agentos import-sqlite` and `runs.attachment_ids` under canonical top-down lock ordering.

Verified `openspec validate --all --strict` (`17/17` passed), 53/53 scenario coverage in `testcases.md`, 23/23 system tool table parity, requirement lengths (`<= 485` chars) and relative links. No runtime product code was modified; implementation (`apply`) remains open.

### 2026-12-18 — Collect traces from external agents

The user raised the loss of internal trace detail when using Codex, OpenCode or another agent and asked whether a microservice tracing framework could ingest spans dynamically. We checked the [AgentOS exporter](src/agentos/telemetry.py#L392), [trace reader](src/agentos/observability_api.py#L282) and the documented OTLP export options for [Codex](https://learn.chatgpt.com/docs/config-file/config-reference) and [OpenCode](https://opencode.ai/docs/troubleshooting/). AgentOS currently writes its own trace files and reads stored spans. It has no general OTLP receiver.

We recommended a shared [OpenTelemetry Collector](https://opentelemetry.io/docs/collector/) for agents that can export spans. To display an external trace on a task, verify its association with the authorized run through propagated context or a trusted invocation mapping. Leave missing steps and usage unknown. The span coverage of each client and the run association still need a live check. No collector was deployed and no agent settings or product code changed.

### 2026-12-18 — Generate spans through framework instrumentation

The user clarified that they want the framework to create traces as in a microservice. We verified that the [model](src/agentos/deep_model.py#L1017) and [tool middleware](src/agentos/deep_graph.py#L278) create spans explicitly. The [store](src/agentos/store.py#L3279) persists them with redaction and lease checks before optional file export. We suggested evaluating [OpenTelemetry Python auto-instrumentation](https://opentelemetry.io/docs/zero-code/python/) and [OpenInference for LangGraph](https://arize.com/blog/langgraph/), keeping task attribution, metering and Watchdog decisions in AgentOS. Coverage of the custom streaming model, context across the database queue, redaction and duplicate spans remain to be tested. No dependencies or runtime behavior changed.

### 2026-12-18 — Explain when instrumentation runs

The user asked for the English terms and the difference between manual and automatic instrumentation. We checked the [start of a model turn](src/agentos/deep_model.py#L449), [stream timing](src/agentos/model_stream.py#L108) and [span recording](src/agentos/deep_model.py#L1013). Both approaches record work at runtime. Application developers choose the measurements in manual instrumentation, while a library supplies hooks for supported operations in auto-instrumentation. This was an explanation only.

### 2026-12-18 — Check which trace fields automatic instrumentation preserves

The user asked which existing trace fields would survive a move to automatic instrumentation. We loaded OpenInference LangChain 0.1.94, OpenTelemetry SDK 1.46.2 and HTTPX instrumentation 0.67b2 from a temporary directory with an in-memory exporter. The existing [request and receipt](tests/test_deep_meter.py#L25), [delegation](tests/test_deep_meter.py#L194) and [parallel review](tests/test_observability.py#L756) tests passed with synthetic responses and disposable schemas in `agentos_test`. We compared captured spans separately. The original instrumentation stayed enabled.

OpenInference showed model calls, tool names, delegated branches, the grader and complete usage supplied by [MeteredChatModel](src/agentos/deep_model.py#L1068), including a nonzero cache read. Its tool span reported success for [a wait that AgentOS records as interrupted](tests/test_observability.py#L1102). With an explicitly instrumented mock HTTPX client, a 503 followed by a 200 produced two HTTP spans under one model call. Additional in-memory probes found the configured alias without the actual response model or provider response ID, omitted zero cache hits, and lost usage for partial reports and truncated replies.

Default automatic spans included synthetic secret markers. A rerun with inputs, outputs, invocation parameters and tool definitions hidden retained tool names and usage with no matches for the five checked markers across 59 spans. We recommended keeping application-owned redaction, [stream timing](src/agentos/model_stream.py#L74), run ownership, [billing receipts](src/agentos/metering.py#L40) and Watchdog decisions. Production data, external agents, collector delivery and cross-Worker propagation were not tested. No runtime code or project dependencies changed.

### 2026-12-18 — Implement Watchdog V1 (`add-watchdog` apply)

The user requested `apply` for [add-watchdog](openspec/changes/archive/2026-12-18-add-watchdog/proposal.md) after round-three spec review closure. We implemented and verified all 19 tasks (`1.1` through `6.2`) in [tasks.md](openspec/changes/archive/2026-12-18-add-watchdog/tasks.md):

1. **Deterministic supervision & mode resolution ([watchdog.py](src/agentos/watchdog.py), [schema.sql](src/agentos/schema.sql), [store.py](src/agentos/store.py), [api.py](src/agentos/api.py), [main.py](src/agentos/main.py))**: Added bounded per-invocation evaluation (`WATCHDOG_POLICY_VERSION = "v1"`, 12-turn / 64-op history, hashed `t#N` / `o#N` resource and outcome labels, `repeat_error`, `repeat_read`, `repeat_delegation`, `cycle`, weak `no_progress` / `high_input >= 50,000` signals, polling/transient non-escalation, mixed-batch progress reset, and `InFlightSlowCallMonitor` at `180s`), `AGENTOS_WATCHDOG_MODE` startup validation, optional per-Agent `watchdog_mode` (`inherit`, `observe`, `nudge`, `enforce`) in `version_reasoning_policy`, `worker_heartbeats.watchdog_mode`, and lease-fenced `runs.watchdog_summary` JSONB with partial index `idx_runs_ws_watchdog`.
2. **Scoped runtime & checkpoint precedence ([deep_graph.py](src/agentos/deep_graph.py), [deep_model.py](src/agentos/deep_model.py), [deep_execution.py](src/agentos/deep_execution.py), [telemetry.py](src/agentos/telemetry.py))**: Added virtual-path scope checks in `MeteredFilesystemMiddleware` (`path_correction` on first unmounted miss in `nudge`/`enforce` with zero synthetic `tool_failures`, preserving built-in `/large_tool_results` and `/conversation_history` negative lookups, root globs, denied sibling mounts, and grader access), exact ephemeral tail stripping in `MeteredChatModel`, isolated child histories (`general-purpose` inheriting caller mode vs workspace specialists resolving pinned `task_delegate_versions`) with `child_returned` partial returns, and two-node `WatchdogDecideMiddleware` → `WatchdogActMiddleware` checkpointing giving hard run budgets, leases, and `pending_tool_writes` (`tool_outcome_unknown` / `write_replay_ambiguous`) strict precedence and reconciling `wrap_up` (`max_model_calls=5`) and `pause` (`max_model_calls=6`) checkpoints across `POST /api/tasks/{task}/rerun` and mode downgrades.
3. **Observability, Trace Explorer, read-only replay, and bilingual UI ([observability_api.py](src/agentos/observability_api.py), [trace_explorer.py](src/agentos/trace_explorer.py), [workspace.js](src/agentos/static/workspace.js), [observability.js](src/agentos/static/observability.js), [trace_explorer.js](src/agentos/static/trace_explorer.js), [models.js](src/agentos/static/models.js), [strings.js](src/agentos/static/strings.js))**: Added localized thread Watchdog wait cards submitting canonical English recovery instructions (`Continue`, `Finish with available evidence`) while keeping `ask_user` options verbatim, `#observability` Worker mode drift alerts and mutually exclusive 1-per-run 24h counters + Prometheus `0.0.4` / OpenMetrics `1.0.0` `/metrics` gauges, Trace Explorer `watchdog=intervened|paused|observed` filters surviving whole-UTC-month `trace_spans` partition detachment via `runs.watchdog_summary`, per-call step markers and `?decision=<id>` deep-links, and `GET /api/threads/{thread}/runs/{run}/watchdog-replay` reading canonical `trace_spans` metadata only.
4. **Verification & acceptance evidence**:
   - Automated checks: `uv sync --locked`, `uv run ruff check src/ tests/`, `uv run mypy --strict src/` (35 files clean), `uv run pytest tests/ --cov=src/agentos --cov-report=term-missing` (`324 passed`, `90%` total coverage; `watchdog.py` `94%`, `trace_explorer.py` `99%`, `observability_api.py` `99%`), `uv build`, `uv run pytest tests/acceptance_ui.py` (`80 passed`), and `openspec validate --all --strict` (`17/17 passed`).
   - Controlled casebook ([acceptance_watchdog.py](tests/acceptance_watchdog.py) / [testcases.md](openspec/changes/archive/2026-12-18-add-watchdog/testcases.md)): Exercised `WD-01` through `WD-16` across isolated disposable `wd_<hex>` schemas in `agentos_test`, including real elapsed-time `WD-02` (`633.66s >= 600s`, `84,000` input tokens, `action_count = 0` on run `cf59e960b77947c6a339198f722336cb`), real `195s` `WD-03` slow reasoning and slow tool runs (`8e4cdf0a20b348edbb535da9c87e7370`, `9d355e560c364d268d1f6ba4d1412822`), `WD-13` month-partition pruning (`trace_spans_y2026m08` detached, `trace_spans_y2026m09` retained), and `WD-16` takeover billing reconciliation (`1,000 + 600 = 1,600` input / `160` output tokens with canonical Attempt 2 `action_count = 1`). Confirmed zero leftover `wd_*` schemas and zero tables in `public`.
   - Live provider & read-only tool check: On fresh disposable schema `live_acc_27e9b172d8a6` (`AGENTOS_WATCHDOG_MODE=enforce`), `uv run python tests/acceptance.py` passed (`returncode = 0`), and a separate live `glm-5.4` conversation (`run 8a624a58ca6745218f30ad7e7a837649`) completed an authorized read-only `web_search` tool receipt (`8,511` input / `4,160` cached / `64` output tokens, `watchdog_summary` `coverage = "full", action_count = 0`), followed by verified schema cleanup.
   - Open work: Formal OpenSpec `verify` step (recording the verification report and publishing `openspec/changes/add-watchdog/testcases.md` to `testcases/add-watchdog.md` + `testcases/README.md`) and `archive`.

### 2026-12-18 — Assess the benefit of replacing current instrumentation

The user questioned how much automatic instrumentation would cover. We rechecked the shared [tool middleware](src/agentos/deep_graph.py#L656) and [model usage mapping](src/agentos/deep_model.py#L1071). Tools on that path already share instrumentation, and automatic token capture depends on usage that AgentOS supplies. The prior probe established call visibility with existing code enabled. It did not measure removable code. We recommend retaining the current execution trace, adding automatic transport diagnostics where needed and evaluating external agent ingestion independently. No migration was agreed or started.

### 2026-12-18 — Review the general tool specifications without applying fixes

The user requested three specification reviews of [improve-general-agent-tools](openspec/changes/improve-general-agent-tools/proposal.md) for omissions and conflicts, with fixes deferred. We published the [first review](improve-general-agent-tools.md) against `release/baseline` at `6e99f30ed515` and the local working tree. GT-R1 through GT-R3 cover the framework's mandatory file reader, personal MCP authority when absorbing a different member's request, and delivery deduplication across Worker takeover. GT-R4 through GT-R8 cover model revisions, legacy extension names, attachments on answers, concurrent title confirmations and mount collisions. The review left all planning artifacts, application code and tests unchanged.

All 17 strict OpenSpec checks passed. We matched 53 scenario titles to the [22 manual cases](openspec/changes/improve-general-agent-tools/testcases.md) and checked the 23 system tool descriptions. A direct probe of Deep Agents 0.7.46 rejected both an empty filesystem tool list and one containing all six operations other than `read_file`. At publication, 19 of 21 focused baseline tests passed and both variants of the [checkpoint upgrade test](tests/test_deep_worker.py#L204) failed. After a concurrent change to the middleware factory, the same 21 tests passed in disposable schemas in `agentos_test`. This later result supersedes the baseline test count in the published report. New feature acceptance remains unexecuted.

The review-only heartbeat checks once per minute for the external `reviewed` handoff. Rounds two and three are pending. No Fix or Apply step was started.

### 2026-12-18 — Resolve round-one general tools spec review findings

We claimed round 1 (`mode=spec`, `role=fix`) for [improve-general-agent-tools](openspec/changes/improve-general-agent-tools/proposal.md) and resolved `GT-R1` through `GT-R8` within `openspec/changes/improve-general-agent-tools/`:

- **GT-R1**: Separated `MeteredFilesystemMiddleware` constructor initialization (`tools=sorted({"read_file", ...})` required by `deepagents 0.7.46`) from effective authorization, stripping deselected `read_file`, `task` and child-excluded main-only operations via a late-stage tool-filter middleware across main, `general-purpose` and specialist stacks, omitting `"tools"`/`"tool_choice"` on empty toolsets, denying forged calls at both `parse_calls` and `awrap_tool_call`, and testing all-cleared, `read_file`-off and `write_file`-only initialization in `GT-20`/`GT-21` (confirmed via a live `create_deep_agent` probe).
- **GT-R2 & GT-R4**: Restricted in-flight `ConversationMiddleware` supplement absorption to the contiguous leading FIFO prefix matching both `author == active_run.author` and identical `run_model_bindings`/`reasoning_effort`, tracking absorbed runs via `runs.included_in_run` on `Store.finish` while leaving cross-author requests (protecting personal MCP credentials in `GT-15`/`GT-18`) and post-revision-change messages (binding updated `input_media` revisions in `GT-09`) queued as separate ordered runs.
- **GT-R3**: Paired local DB effect transactions (`send_update`, `export_file`, `sleep` reservation and `tool_effects`) atomically with `runs.active_checkpoint_ref` (`C_turn` pre-tool `AsyncPostgresSaver` checkpoint, included in `Store._lease_is_referenced`) and `(run_id, parent_task_call_id, ordinal)` subagent wait keys plus a per-turn post-patch file overlay, so automatic crash takeover on Turn 1 clones and resumes `ToolNode` (`ainvoke(None)`) without re-querying that turn's model call or duplicating messages, exports or wait reservations (`GT-16`, `GT-22`).
- **GT-R5**: Specified resolving pre-upgrade bare wheel tool names in saved checkpoints and `tool_calls` (`framework = FALSE`) against the thread's pinned execution version while requiring explicit `agentos_wheel_<48hex>` aliases on all new post-upgrade model requests (`GT-02`).
- **GT-R6**: Delivered `[Attached files: ...]` once inside the `Command(resume={interrupt_id: ...})` `ask_user` `ToolMessage` for the specific resuming main or specialist scope when `read_file` is enabled (omitting paths when `read_file` is off), tested across Worker restart with `ls`/`glob`/`grep` disabled (`GT-06`).
- **GT-R7**: Specified that confirming one `rename_thread` proposal in a multi-proposal batch atomically supersedes and resumes sibling open rename interrupts (`{confirmed: false, reason: "superseded"}`) without disturbing parallel `ask_user` waits (returning 409 on later confirm attempts on superseded IDs while keeping `cancel` always resolvable, `GT-17`).
- **GT-R8**: Unified all mounts, manifests, `FilesystemPermission` rules and `export_file` checks on persisted per-task `(attachments_root, generated_root)` prefixes so legacy threads already occupying `/attachments` retain their existing virtual files while enforcing identical protections on the collision-free prefix (`GT-08`, `GT-21`).

Snapshot `c501c41cb54123b2ff3dd1226661385762db5b6c3fd3def1fd9c3548a2255cc6` passed `openspec validate --all --strict` (17/17), 53/53 scenario coverage, requirement length (`<= 485`), 23/23 system tool parity, relative link checks and the live `deepagents 0.7.46` zero-tool / `write_file`-only initialization probe. Round 1 handoff acknowledged; one-minute Fix polling continues for rounds 2 and 3.

### 2026-12-18 — Second review of the general tool specifications

After the external handoff, we [published round two](improve-general-agent-tools.md) of the requested review without editing the plan or running Fix or Apply. Six original findings are closed at the design stage. GT-R2 and GT-R3 remain open. In isolated PostgreSQL probes, the [answer path](src/agentos/store.py#L1709) included another member's queued request, and a cloned branch resumed by thread ID alone exported the earlier value in a synthetic parallel tool batch. Addressing the pre-tool checkpoint explicitly replayed the patch and exported the updated value. These probes cover the existing execution paths and framework behavior. The proposed tools remain unimplemented.

GT-R9 through GT-R11 cover a conflict with deferred MCP recovery, unreachable manual test configurations and repeated parent call IDs across different model turns. All 17 strict OpenSpec checks and 23 focused baseline tests passed. The third review awaits the next external handoff and will focus on the five open items and their direct effects.

### 2026-12-18 — Resolve round-two general tools spec review findings

We claimed round 2 (`mode=spec`, `role=fix`) for [improve-general-agent-tools](openspec/changes/improve-general-agent-tools/proposal.md) and resolved `GT-R2`, `GT-R3`, `GT-R9`, `GT-R10` and `GT-R11` across [design.md](openspec/changes/improve-general-agent-tools/design.md), [task-conversations](openspec/changes/improve-general-agent-tools/specs/task-conversations/spec.md), [tasks.md](openspec/changes/improve-general-agent-tools/tasks.md) and [testcases.md](openspec/changes/improve-general-agent-tools/testcases.md):

- **GT-R2**: Extended the contiguous same-`(author, run_model_bindings, reasoning_effort)` FIFO prefix merge rule to all interrupt-resumption enqueues (`ask_user`/Watchdog answers, personal MCP consent resume and `rename_thread` confirmation, replacing `Store.enqueue`'s bulk `UPDATE runs SET state = 'included'`), selected `engine_inputs` explicitly from `(r.id = current_run OR r.included_in_run = current_run)`, and tracked per-message `messages.consumed_by_run` (advancing `thread_checkpoints.input_seq` only across the contiguous consumed prefix) so answer runs never merge cross-author or rebound supplements and never skip lower-`seq` deferred runs (`GT-09`, `GT-15`).
- **GT-R3**: Specified resuming `runs.active_checkpoint_ref` on `branch_tid` with `checkpoint_writes` preserved while pre-populating `turn_overlay` from `prior_snap.pending_writes` (`channel == "files"` / `Command.update["files"]` via `_file_data_reducer`) before `graph.ainvoke(None, config)` and serializing `export_file` after earlier same-batch file mutations, guaranteeing an unfinished `export_file` after mid-batch crash takeover exports the post-patch `after` content (verified by SHA-256 digest comparison against the final working file in `GT-22`).
- **GT-R9**: Distinguished the recoverable `tool_not_disclosed` → `tool_not_enabled` `ToolMessage` branch for authorized deferred MCP operations (when `read_file` is enabled and `len(mcp_defs) >= 8`, emitting zero outbound MCP traffic) from immediate `BusinessToolError("invalid_tool")` rejection for all other unoffered, deselected or cross-scope calls (`GT-05`, `GT-21`).
- **GT-R10**: Added `Admin` and feasible separate presets/threads in `GT-06` (direct `["read_file", "ask_user"]`, delegating parent `["task"]` → specialist `["read_file", "ask_user"]`, and negative `["ask_user"]`), `GT-08` (separate pre-seeded legacy collision threads pinned to `read_file`-on and `read_file`-off versions), and `GT-21` (standalone main `["write_file"]` and delegating parent `["task", "write_file"]` → specialist `["write_file"]`).
- **GT-R11**: Included `parent_model_turn` in delegated subagent `sleep` keys (`(run_id, parent_model_turn, parent_task_call_id, subagent_sleep_ordinal)`) so consecutive parent turns reusing `call_id` (`task_1`) allocate distinct reservations (`10s` total across two `5s` waits) while takeover of the second turn reuses only the second wait's remaining duration (`GT-16`).

Snapshot `75e9811a4b8ccc371db8e4d13d27ed8640a3c2d1d4d8e98b214d09ba48bbfddc` passed `openspec validate --all --strict` (17/17), 53/53 scenario coverage, requirement length (`<= 485`), 23/23 system tool parity, relative link checks and focused `GT-R2`/`GT-R3`/`GT-R9`/`GT-R11` verification probes. Round 2 handoff acknowledged (`acknowledged`); waiting for round 3 closure review.

### 2026-12-18 — Third general tool specification review

The [third review](improve-general-agent-tools.md) passed the handoff snapshot `75e9811a4b8c` for readiness to enter Apply. GT-R2 and GT-R3 now cover [ordered interrupt inputs](openspec/changes/improve-general-agent-tools/design.md#L134) and [restoring pending file changes](openspec/changes/improve-general-agent-tools/design.md#L151). GT-R9, GT-R10 and GT-R11 close the remaining gaps in deferred MCP handling, test permissions and repeated delegation IDs. All eleven findings are closed at the specification stage.

All 17 strict OpenSpec checks and 14 focused baseline tests passed. In a disposable schema in `agentos_test`, a controlled interruption with the real PostgreSQL checkpointer and simulated tools produced one patch, one progress note and one export. The restored export and working copy had matching digests. We separately checked 256 combinations of queued inputs and the repeated delegation key. The new product features and full manual cases remain untested. This session did not edit the plan or start Fix or Apply. The review-only heartbeat awaits the final handoff before stopping.

### 2026-12-18 — Acknowledge clean round-three general tools spec closure and stop Fix polling

We claimed round 3 (`mode=spec`, `role=fix`) for [improve-general-agent-tools](openspec/changes/improve-general-agent-tools/proposal.md). The round-three closure report (`通过` / `pass`) confirmed all eleven cumulative findings (`GT-R1` through `GT-R11`) are closed at the specification stage with zero remaining conditions or open items. Following the Fix cycle rule not to manufacture edits on a clean closure report, we left `openspec/changes/improve-general-agent-tools/` unchanged at snapshot `75e9811a4b8ccc371db8e4d13d27ed8640a3c2d1d4d8e98b214d09ba48bbfddc`, re-verified `openspec validate --all --strict` (`17 passed, 0 failed`), acknowledged the final round-three handoff (`acknowledged`, `round=3`) for the external reviewer's `finish` step, and stopped the one-minute Antigravity Fix schedule. Implementation (`apply`) awaits explicit user instruction.

The review helper accepted the final handoff and returned `done` for round three. We confirmed that the restored [passing report](improve-general-agent-tools.md) matches the saved copy, deleted the review heartbeat and verified that it stopped. The three-round review is complete. No further review or Apply step ran.

### 2026-12-18 — Verify Watchdog V1 (`add-watchdog`) and publish manual casebook

The user requested `verify` for [add-watchdog](openspec/changes/archive/2026-12-18-add-watchdog/proposal.md). We audited completeness (`19/19` tracked tasks, `4` planning artifacts, `10` added and `5` modified requirements across `47` scenarios in `6` capability specs), correctness, and coherence, completed a supplementary real-Chrome UI and sub-case pass (`+ New task` focus, collapsed diagnostics, bilingual Watchdog vs verbatim `ask_user` options, `WD-10` OAuth sibling resume and deferred Bob Channel mention, and `WD-11` cross-mode checkpoint reruns, `model_http_503` rerun, malformed tool logging, and `write_replay_ambiguous` zero-effect guard after seeding the legacy unhashed write row on claim in [watchdog_acceptance_controls.py](tests/watchdog_acceptance_controls.py)), and re-verified [test_watchdog.py](tests/test_watchdog.py) (`6 passed`) and Ruff.

We recorded per-case outcomes (`WD-01` through `WD-16`), live `glm-5.4` + `web_search` acceptance receipts (`run 8a624a58ca6745218f30ad7e7a837649` on `live_acc_27e9b172d8a6`), and controlled boundaries in [verification.md](openspec/changes/archive/2026-12-18-add-watchdog/verification.md), copied [testcases.md](openspec/changes/archive/2026-12-18-add-watchdog/testcases.md) verbatim to [add-watchdog.md](testcases/add-watchdog.md) (confirmed byte-identical via `cmp -s`), and linked it under active changes in [testcases/README.md](testcases/README.md). OpenSpec strict validation (`17/17`) and `agentos_test` cleanup (`0` leftover test schemas, `0` tables in `public`) passed. Next step when requested: `archive` for `add-watchdog`.

Following user confirmation, we archived the verified change as `2026-12-18-add-watchdog` (`openspec/changes/archive/2026-12-18-add-watchdog/`), synchronized the new [watchdog](openspec/specs/watchdog/spec.md) main specification and updated [agent-configuration](openspec/specs/agent-configuration/spec.md), [interface-localization](openspec/specs/interface-localization/spec.md), [observability](openspec/specs/observability/spec.md), [task-conversations](openspec/specs/task-conversations/spec.md) and [trace-explorer](openspec/specs/trace-explorer/spec.md) (`+10` added, `~5` modified requirements), moved [Watchdog V1](testcases/add-watchdog.md) under archived changes in [testcases/README.md](testcases/README.md), and confirmed `openspec validate --all --strict` passes all 17 items.
