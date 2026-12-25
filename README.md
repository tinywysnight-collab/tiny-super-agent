# Super Agent workspace

A Python workspace for configuring agents, dispatching asynchronous tasks, and collaborating in invitation-only threads. The interface starts in English and supports 简体中文.

## Model connections

The workspace administrator can open **Model connections**, choose a native wire **Protocol** (`openai` for OpenAI-compatible `/chat/completions`, `anthropic` for Anthropic Messages `/v1/messages`, or `gemini` for Gemini Developer API `/v1beta/models/*:streamGenerateContent`), enter the API base URL, model ID, single-request **Context window** (default `128000` tokens), and **Supported input media** (`image` for PNG/JPEG up to 16 MP, `pdf` for original unencrypted PDFs up to 50 pages or `pdf_text` for local text extraction, omitted or empty connections and environment fallback models with `revision IS NULL` run text-only), and optionally enter a provider API key. Select **Workspace default** to use the connection for automatic routing, stage planning, and Agents that inherit the default. In **Agents**, create or edit an Agent, choose its primary connection, and optionally configure **Reasoning and fallback policy** (extended reasoning with default `reasoning_effort`, and an automatic `fallback_model_connection`—which may use any protocol—used when account quota exhaustion cools down the primary connection across Workers or transient retries are exhausted). Extended reasoning maps deterministically across protocols (`reasoning_effort` on `openai`, window-bounded `thinking.budget_tokens` on `anthropic`, and mutually exclusive Gemini 3 `thinking_level` or Gemini 2.5 `thinking_budget` under `thinkingConfig` on `gemini`), while completely omitting reasoning fields when disabled or after a single-target HTTP 400/422 parameter rejection. Each dispatch attempt evaluates the active target connection revision's `protocol`, `context_window`, and `input_media` (encoding native image/PDF blocks for `openai`, `anthropic`, or `gemini`, downgrading media references when failing over to a text-only fallback, or retrying once text-only on an HTTP 400/415/422 media-format rejection), without persisting base64 bytes or raw provider reasoning signatures in trace payloads. When an Agent enables extended reasoning, the composer exposes a per-turn reasoning effort selector. Changes apply without restarting the API or Workers.

Workspace administrators can edit three optional USD rates per million tokens under Model connections. New turns use the saved rates for their cost estimates. Blank rates are unknown, and zero represents a free token category. Usage normalizes single-source raw wire receipts across OpenAI, Anthropic, and cumulative Gemini streams, showing reported cache-hit and cache-miss input tokens while marking omitted Gemini output counts `partial`. Separate cache-write charges are outside the estimate.

Provide the same stable `AGENTOS_CREDENTIAL_KEY` to the API and Workers outside the database. The API encrypts web-entered keys with Fernet before writing `BYTEA` tokens to PostgreSQL. Workers decrypt stored credentials strictly in server-side `provider()` (never inheriting `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, or `GOOGLE_API_KEY` from process environment variables on configured or keyless connections, never placing keys in URL query strings, and blocking `30x` HTTP redirects), sending keys only in protocol headers (`Authorization: Bearer`, `x-api-key` + `anthropic-version: 2023-06-01`, or `x-goog-api-key`). An empty replacement field preserves the configured key only when both `protocol` and `base_url` remain unchanged; re-enter the provider key when changing either the protocol or base URL. Deployment-managed credentials continue to serve legacy model names and the initial workspace default (`protocol="openai"`).

Each accepted message binds the current Agent model for that turn. A later reply in the same thread can use another provider and receives the thread context. The thread keeps its bound instructions, skills, tool permissions and approval identity. The execution log displays the connection and the model for each request and receipt.

### Built-in Gemini image generation (`kind="image"`)

Administrators can also create dedicated **Image generation** (`kind="image"`) connections under **Platform → Model connections** using `protocol="gemini"` (for example `gemini-2.5-flash-image` or `gemini-3-pro-image-preview` against `https://generativelanguage.googleapis.com`). Image connections stay separate from the workspace chat default and conversational primary/fallback pickers, cannot be flipped between `chat` and `image` once referenced by any current or historical Agent version, and optionally enable `"image"` in `input_media` to permit outbound `source_images` reference-image editing (`pdf` and `pdf_text` are rejected on `kind="image"`).

In **Agents → Reasoning and fallback policy**, bind an optional **Image model connection** (`image_model_connection`, requiring both `files_read` and `files_write`) and **Max image calls per run** (`max_image_calls`, `1–32`, default `8`). Bound Agent versions dynamically expose `generate_image(prompt, source_images=None, aspect_ratio=None, size=None)` (`aspect_ratio` in `1:1`, `16:9`, `9:16`, `4:3`, `3:4`, `3:2`, `2:3`; `size` in `1K`, `2K`) to the main Agent and its `general-purpose` helper without expanding the 22-tool `SYSTEM_TOOL_NAMES` catalog (`"generate_image"` is reserved in `RESERVED_MODEL_NAMES` so Python wheel plugins with ID `"generate_image"` alias to `agentos_wheel_<sha256>` while MCP tools retain `mcp_<uid>`). Workers resolve `0–4` caller-authorized PNG/JPEG `source_images` from `{attachments_root}/` or producer-owned `{generated_root}/` (`main` and `main-<agent_id>`) in short transactions, release database connections before calling Gemini `:generateContent` (`x-goog-api-key` header, `responseModalities: ["TEXT", "IMAGE"]`), meter tokens and `image_gen`-scoped quota cooldowns under the pinned `stage="image_gen"` revision, and store lossless PNG/JPEG outputs up to `15 MiB` with zero base64 in chat context. Package and publish [`examples/image-gen/SKILL.md`](examples/image-gen/SKILL.md) to guide code-vs-`generate_image` selection, honest `read_file` visual verification, and `export_file` delivery.

## Deploy to Kubernetes

Follow the [operator guide](docs/KUBERNETES.md) to build a local image and Helm bundle, reserve an isolated minikube slot and verify API and Worker readiness. The guide also covers release compatibility, retained PostgreSQL data and cleanup.

## Run locally

Install Python 3.12+, PostgreSQL 16+, and uv. Provision the three isolated databases (`createdb agentos_test`, `createdb agentos_dev`, and `createdb agentos_uat` — see [docs/DATABASE.md](docs/DATABASE.md) for the full database architecture, partitioning, concurrency fencing, and deadlock-prevention specification). From the project root:

```sh
uv sync --locked
export AGENTOS_DB="postgresql:///agentos_dev"
export AGENTOS_USER=owner
read -rs 'AGENTOS_PASSWORD?Choose the initial workspace password: '  # zsh
export AGENTOS_PASSWORD
uv run agentos init
uv run agentos serve --port 5184
```

Open [the workspace](http://127.0.0.1:5184/). Initializing again preserves the account, agent versions, and history. The initial password is only used when the database is empty. `AGENTOS_DB` must be a PostgreSQL connection DSN (`postgresql://...` or `postgres://...`, defaulting to `postgresql:///agentos_dev`; legacy `.sqlite3` file paths fail fast at startup). By default, AgentOS provisions and operates inside dedicated PostgreSQL schema `agentos` (configurable via `AGENTOS_DB_SCHEMA` or DSN `-csearch_path=<schema>`, while hard-rejecting PostgreSQL's `public` schema). Set the same `AGENTOS_DB` (and `AGENTOS_DB_SCHEMA` if customized) across the API and all Worker processes. On a reverse proxy, use HTTPS with `AGENTOS_HTTPS=1` and preserve the request host and scheme.

In a second terminal from the same directory, start one or more stateless Workers (multiple Workers claim distinct runs and Channels concurrently via PostgreSQL `FOR UPDATE SKIP LOCKED`):

```sh
uv run agentos worker
```

The Worker uses the OpenAI-compatible Z.AI Coding endpoint `https://api.z.ai/api/coding/paas/v4` and model `glm-5.4`. Store the API key as a single line in `.secrets/zai-key` or set `AGENTOS_MODEL_KEY_FILE` to a private file. `AGENTOS_MODEL_KEY` or `ZAI_API_KEY` can also supply the key. Set `AGENTOS_MODEL_URL` and `AGENTOS_MODEL` to override the endpoint and workspace default. Keep the same default model in the API and Worker environments. New workspaces start with General Agent granting all five `capability_groups` (22 built-in `system_tools`) and an empty external `tools` selection (`[]`). Agent versions grant only the `system_tools` and external `tools` selected in their definition (`POST /api/agents` with `capability_groups` omitted defaults to all five capability groups, whereas `"capability_groups": []` disables all system tools and omits `"tools"`/`"tool_choice"` when external `tools` is also empty).

### Five capability groups, 22-tool system catalog, thread files, and structured patches

Agent creation, editing and details present five capability groups (`files_read`, `files_write`, `web`, `collaboration`, `conversation`) from `GET /api/tools`. All five start checked on create; external MCP and plugin tools start unchecked. Selecting at least one capability group automatically enables the four core planning and discovery operations (`write_todos`, `tool_search`, `context_info`, `compact_conversation`); clearing all five (`"capability_groups": []`) disables all 22 system tools.

For `POST /api/agents` and `PUT /api/agents/{id}`, send `capability_groups` (`files_write` requires `files_read`, returning HTTP 422 `files_read_required` when violated). Omitting `capability_groups` on create selects all five groups, and omitting it on edit preserves the current version's grants. Repeating or sending unknown group IDs, combining `capability_groups` and `system_tools`, or sending retired `visible_system_tools`, `read_todos`, or `watchdog_mode` fields returns HTTP 422 without creating a version. Existing threads retain their pinned version. An older version without `task` cannot use `mention_agent` even in a multi-Agent thread. To restore peer coordination, enable `collaboration` and start a new thread with the updated version. For legacy clients, an explicit `system_tools` list must match a valid expansion including core tools. Existing partial grants appear in `capability_groups_partial`. Editing other settings preserves them, and changing groups asks for confirmation before replacing them.

Every Agent version snapshots an ordered `system_tools` array (separate from external MCP/plugin `tools` IDs; pre-upgrade `versions.system_tools IS NULL` rows retain the legacy 10-tool baseline plus any migrated `web_search` grant):

| System tool | Source | Read-only | Scope & limits |
| --- | --- | --- | --- |
| `ls`, `read_file`, `glob`, `grep` | Deep Agents | Yes | `files_read` group. Inspect virtual working files, `/skills/main/`, `/mcp-tools/main/`, `{attachments_root}/` and `{generated_root}/<scope>/` (skill, attachment, generated-media and lazy MCP mounts require `read_file`). |
| `write_file`, `edit_file`, `delete` | Deep Agents | No | `files_write` group (requires `files_read`). Mutate virtual working files up to 5 MiB (`write_file` overwrite also requires `edit_file`; reserved read-only mounts are write-denied). |
| `apply_patch` | AgentOS | No | `files_write` group. Atomic 1–20 operation structured batch (`<= 64 KiB` args) supporting `add`, `update` (`hunks: [{old_text, new_text}]` with 1 exact match per hunk), `move` (with optional `hunks`) and `delete`; enforces per-operation `write_file`/`edit_file`/`delete` grants and rejects overlapping sibling file mutations (`batch_conflict`). |
| `export_file` | AgentOS | No | `files_write` group, main Agent only (requires `read_file`). Snapshots a validated working `.txt`/`.md`/`.csv`/`.json` file (`<= 5 MiB`) or caller-produced `{generated_root}/<scope>/<id>.<ext>` PNG/JPEG image (`<= 15 MiB`) into an immutable `thread_files` (`role = 'export'`) thread deliverable (with authenticated `?disposition=inline` preview strictly on `role = 'export'` PNG/JPEG). |
| `task` | Deep Agents | No | `collaboration` group, main Agent only (also governs multi-Agent `mention_agent` exposure). Runs the built-in `general-purpose` helper with inherited non-main tools and skills inside the same Run budget. |
| `write_todos` | LangChain | No | Automatic core runtime tool. Updates `state["todos"]` and returns the complete current checklist on every update. |
| `ask_user` | AgentOS | No | Pauses execution on a required clarification question until an authorized member replies. |
| `web_search` | AgentOS | Yes | Public Exa MCP search excerpts (`mcp.ClientSession` over Streamable HTTP) or Open-Meteo weather (`15s` deadline, `512 KiB` limit, IP-pinned direct traffic or optional `AGENTOS_WEB_SEARCH_PROXY`; clock lookups use `current_time`). |
| `web_fetch` | AgentOS | Yes | Direct public HTTP/HTTPS reader for pages and UTF-8 `application/json` documents (`10s` deadline capped by run budget, `<= 3` revalidated redirects without HTTPS→HTTP downgrade, IP-pinned public DNS resolution blocking private/loopback/link-local addresses, `<= 1 MiB` wire and decoded stream cap, `<= 24,000` text characters with a truncation flag, JSON validated before clipping and returned as untrusted text, never inheriting cookies or `AGENTOS_WEB_SEARCH_PROXY`). |
| `current_time` | AgentOS | Yes | Offline IANA time lookup (`{"zone": "UTC"}` or e.g. `"Asia/Shanghai"`) with zero network calls. |
| `tool_search` | AgentOS | Yes | Paginated (`<= 20`/page) search or empty-query listing over the calling scope's enabled system, MCP, MCP resource, plugin, skill (when `read_file` is on) and delegate (when `task` is on) capabilities. |
| `context_info` | AgentOS | Yes | Reports active Agent scope, bound model & `input_media`, virtual roots, reachable delegates and estimated remaining `RunBudget` without model calls. |
| `compact_conversation` | Deep Agents / AgentOS | No | Manual summarization gated at 50% of the model's `context_window` auto-trigger, sharing `_summarization_event` with automatic compaction while preserving the visible thread transcript. |
| `search_history` | AgentOS | Yes | Main Agent only. Literal case-insensitive search (`<= 20` 240-char excerpts/page, newest first) strictly over published user/assistant messages (including `progress` updates) in the current thread. |
| `send_update` | AgentOS | No | Main Agent only. Publishes a nonblocking `messages.kind = 'progress'` status note (`1–1,000` chars) without ending the run or consuming open questions. |
| `sleep` | AgentOS | No | Interruptible `1–5` whole-second wait (`<= 15s` durable cumulative cap per run across main and delegates), waking early on new member messages, lease loss or run deadline. |
| `rename_thread` | AgentOS | No | Main Agent only, ordinary creator-initiated threads only (`1–120` chars). Emits a typed `kind = 'rename_thread'` proposal confirmed or declined by the thread creator via `POST /api/threads/{thread}/rename-confirmation`. |

#### Thread uploads, exports, and message merging

New connections block image and PDF uploads until an administrator enables them in **Platform → Model connections**. Enable PNG and JPEG with the image checkbox. Choose **PDF disabled**, **Extract PDF text only** or **Send original PDF** independently. The API accepts `image` with at most one of `pdf_text` and `pdf`. An omitted update preserves earlier choices. An empty list disables both.

The composer checks prospective `media` and staged `attachment_ids` at `POST /api/uploads/check`. Staging accepts an optional `agent_id` or `thread_id` and an existing `attachment_id`. The server checks validated file types again on submission. Unsupported media return HTTP 422 with a stable `error` code, zero-based `file_indices` in the submitted order and the affected `model` and `media` when known. Remove the rejected file or choose a compatible Agent. The Router filters by the complete selection, the assigned version's `read_file` permission and its effective primary connection. It never substitutes a different Agent for an explicit target.

Only an authorized `read_file` triggers delivery. Text mode reads the embedded text layer locally with `pypdf`. It labels pages, skips visual content and reports unreadable pages. Use zero-based `offset`, `limit` and the returned `next_offset` to continue. Lines longer than 1,000 characters are split and each window is limited to 12,000 characters. Image-only pages need a searchable copy or transcription. No OCR is installed. Original mode sends the entire file. An explicit provider format rejection is reported and allows one text-only recovery. An HTTP success alone does not establish that a provider read the file.

- **Staging & binding**: `POST /api/uploads?name=<filename>` validates and stages PNG/JPEG (`<= 16 MP`), nonencrypted PDF (`<= 50` pages), or UTF-8 `.txt`/`.md`/`.csv`/`.json` files (`<= 5 MiB` each, `<= 20 MiB` unbound staging quota per member, 1-hour unbound expiry pruned in `FOR UPDATE SKIP LOCKED` batches; `DELETE /api/uploads/{id}` discards an unbound upload). `POST /api/tasks` and `POST /api/threads/{thread}/messages` accept up to two ordered `attachment_ids`, binding them atomically to the user message (`{attachments_root}/<id>/source.<ext>`). `GET /api/threads/{thread}/files/{id}` re-verifies live thread visibility (including active Channel mapping) and serves `upload` and `export` rows as sandboxed `attachment` downloads.
- **Unified FIFO supplement prefix**: Both active-run `ConversationMiddleware` polling and interrupt-resumption enqueues (`ask_user`/Watchdog answers, MCP consent resume, and `rename_thread` confirmation) absorb only the contiguous leading FIFO prefix of queued non-question supplements matching `(author, run_model_bindings, reasoning_effort)`, preserving cross-member personal MCP isolation and model revision boundaries.

Use the Agent editor (workspace administrator) to create, edit, or rename Agents. All workspace members can inspect Agents, Models, MCP Servers, Skills, and published Plugins read-only and start conversations, while configuration edits require workspace `admin` authority (the provisioned `owner` and any account named in `AGENTOS_PLUGIN_ADMIN`; executable Python wheel uploads remain gated on `AGENTOS_PLUGIN_ADMIN`). A name-only save sends `PATCH /api/agents/{id}` with `{"name": "..."}` and keeps the current execution version. Clients can also send a full definition with `PUT /api/agents/{id}`. Changing instructions, model, enabled tools or skills publishes a new execution version. Existing tasks keep their bound ID and version and show the current name. Published messages and routing events keep their original text.

### HTTP MCP and inbound GitHub Channels

In **Platform → MCP Servers** (`#connections`), a workspace administrator registers, edits, soft-deletes, and refreshes Streamable HTTP endpoints across **system-level** (`anonymous`, `workspace_bearer` with a Fernet-encrypted workspace-shared bearer token) and **personal-level** (`bearer`, `oauth`) modes. Each member manages their own personal-level MCP credentials and interface language under **Personal → Personal Settings** (`#settings`). Outbound MCP discovery, live sessions, and OAuth metadata/token requests pin connections to verified public IPs (`PinnedPublicNetworkBackend`), blocking RFC 1918 private, link-local, metadata, and DNS-rebinding destinations. Remote services must use HTTPS; loopback (`127.0.0.1`, `[::1]`, `localhost`) is permitted for local development outside deployed mode or when the operator explicitly lists approved `host[:port]` entries in `AGENTOS_MCP_ALLOWED_HOSTS`. System-level `workspace_bearer` servers let all members invoke enabled tools with zero personal setup, while personal-level servers use the initiating member's personal Execution credential.

When an MCP server advertises `capabilities.resources` during **Discover tools**, Agent configuration also offers an endpoint-identity-bound resource grant (`builtin:mcp_resources:<server_id>:<identity_gen>`, unchecked by default). Selecting that grant binds three eager read-only tools (`list_mcp_resources`, `list_mcp_resource_templates`, `read_mcp_resource`, excluded from `LAZY_MCP_THRESHOLD`, paginated at `<= 20` items, validating RFC 6570 scalar template variables, mapping JSON-RPC `-32601` to recoverable `mcp_method_not_supported`, and capping text reads at `64 KiB`) using the server's live session and personal/system credential rules without authorizing `tools/call`. Changing `url`, `auth`, or OAuth client settings or deleting the server retires the resource grant and increments `resource_identity_gen`, while display-name edits and `workspace_bearer` token rotations keep it active. Selected MCP tools returning up to two valid PNG/JPEG `ImageContent` blocks (`<= 5 MiB`, `<= 16 MP`) mount them read-only at `{generated_root}/<scope>/<id>.<ext>` and strip binary data from tool results and traces; malformed or excessive image outputs on non-read-only calls record a definitive `mcp_invalid_image_output` write outcome so checkpoint recovery does not repeat the remote provider action.

Generate a Fernet key once with `uv run python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'` in a private terminal. Supply that value through `AGENTOS_CREDENTIAL_KEY` to the API and all Workers and retain it across restarts. Persisted provider tokens, Channel PATs, and OAuth client secrets are encrypted with this key. For OAuth, register the API's public origin plus `/api/mcp/callback` as the callback URL and enter the client ID and secret in the registration form. For a separate authorization service enter the registered issuer; OAuth discovery validates RFC 9728 protected-resource and RFC 8414 authorization-server metadata, checks any pinned `issuer` before contacting an advertised authorization server, supports both `client_secret_basic` and `client_secret_post` token exchanges (as well as public PKCE clients), and rejects malformed discovery payloads with `mcp_oauth_discovery_invalid`. Provide the scopes configured for this client and repository in the scopes field. For the hosted GitHub service use `https://api.githubcopilot.com/mcp/`. Store personal bearer tokens through **Personal Settings**.

In **Platform → Channels** (`#channels`), a workspace administrator configures read-only inbound GitHub polling Channels with a Fernet-encrypted PAT, workspace-unique `owner/repo` bindings, trigger handle (e.g. `agent`), mention triggers (`pr_mention`, `issue_mention`), default Agent for new threads, and poll interval. The Worker polls repository-level GitHub REST feeds (`GET` only; never posting assistant replies back to GitHub), automatically opens one canonical thread per new Pull Request or Issue without running a model, and dispatches inbound runs when a mapped user posts `@trigger`.

Task cards, the task list, conversation tree, trace explorer and conversation show GitHub state (Open, Closed or Merged) independently of the Agent status. Closing, merging or reopening a linked item adds an external update on the next successful observation. Status updates alone never start an Agent. After upgrading, enabled channels look up previously linked PRs and issues in watched repositories in batches of up to five per poll. Unresolved details remain eligible for retry. The channel needs read access to pull requests. Polling sees the latest state and can miss intermediate transitions between polls.

Configure workspace-to-GitHub identity and repository role visibility in a local YAML file pointed to by `AGENTOS_CHANNEL_MAP` (defaulting to `./channel-map.yaml`). Both the API and Workers reload edits automatically on file change without restarting:

```yaml
users:
  owner: alice
  gb1: gh-gb1
  gb2: gh-gb2
repositories:
  demo/billing:
    developers: [gb1]
    testers: [gb2]
    reviewers: []
```

If `AGENTOS_CHANNEL_MAP` is missing, unreadable, or maps duplicate GitHub logins, non-admin repository visibility and external `@mention` triggers fail closed and administrators see the diagnostic status on **Platform → Channels**.

For an isolated local test, run `uv run python tests/mcp_fixture.py --port 5190` and open `http://127.0.0.1:5190/` for the fixture identities and addresses. Choose a fixture endpoint ending in `/anonymous`, `/bearer` or `/oauth`. Enable the GitHub checkbox to exercise its thread entry experience. This provider sends no traffic to GitHub. `tests/test_mcp_connections.py` and `tests/test_channels.py` exercise discovery, protected calls, OAuth, Worker handoff, and repository-wide Channel polling against the fixture. For deterministic Channel polling acceptance, set `AGENTOS_GITHUB_TEST_API=http://127.0.0.1:5190` and `AGENTOS_GITHUB_TEST_CLOCK=/tmp/super-agent-channel-clock` on the disposable API and Workers.

Run `uv run python tests/acceptance_mcp_skills.py` for a self-contained browser acceptance with a local provider, fixture model, fresh API and two successive Worker processes. It checks the selected skill and reference, browser consent, the original thread and the single authenticated MCP read.

### Workspace skills

In **Skills**, a workspace administrator can drop a ZIP, choose **Preview skill**, inspect the instructions and references, then select **Publish skill**. A ZIP supports one `SKILL.md` with YAML `name` and `description` fields, plus UTF-8 Markdown or plain-text references. Non-executable UTF-8 `.py`, `.js`, `.mjs` and `.cjs` sources belong under `scripts/`, including nested directories. Use `requirements.txt` or root `package.json` and `package-lock.json` objects for dependencies. Keep the archive to 64 entries and both uploaded and expanded data to 2 MiB each. Scripts are reviewable source. Preview and publication never install packages or run code. See [the PPTX example](examples/pptx/SKILL.md). Package the files at the root or in a single enclosing folder. Select the desired skill and release on the Agent creation or editing form. Publishing a new release leaves existing selections intact. At runtime, when `files_read` is enabled, each Agent mounts its bound skills read-only under `/skills/main/` (shared read-only with the built-in `general-purpose` helper), enforced by `FilesystemPermission` rules, and reads files progressively on demand with `read_file`. Agents selecting 8 or more MCP tools similarly disclose MCP schemas on demand from `/mcp-tools/main/`.

### Worker checkpoints, verification, rerun, and upgrades

The Worker runs configured Agents on the native Deep Agents 0.7.46 and LangGraph 1.2.25 harness with shared PostgreSQL `AsyncPostgresSaver` checkpoint persistence (`langgraph-checkpoint-postgres`). Install the locked dependency set with `uv sync --locked`. Each thread owns a virtual filesystem, `write_todos` planning, context-window-aware `SummarizationMiddleware`, and an atomic run-level budget (`RunBudget`) with tail budget and context-window reminders. The built-in `general-purpose` subagent runs concurrently in process via `task` with inherited non-main permissions and sequential multi-interrupt recovery across `ask_user` and MCP OAuth pauses. Including a standalone `/verify <criteria>` line in a task prompt activates stock `RubricMiddleware` (`max_iterations=2`) with read-only virtual filesystem access to `/final_answer.md`, `/tool_receipts/`, and saved thread files. If a run fails after producing a candidate report or checkpoint (and no external write had an uncertain outcome), the thread preserves the report labeled **Unverified** and offers **Rerun from checkpoint** (`POST /api/tasks/{task}/rerun`) to resume in place without repeating completed tool calls.

Set the same `AGENTOS_DB` PostgreSQL DSN for the API and every Worker. Each claimed Run persists checkpoints through `FencedAsyncPostgresSaver` directly onto a stable per-Agent stream (`{thread_id}:{agent_id}`) in PostgreSQL (`checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, plus pre-image undo entries in `checkpoint_write_journal`), transactionally verifying active Run lease ownership on every write without copying prior checkpoint history across leases. See [docs/DATABASE.md](docs/DATABASE.md) for concurrency fencing, partitioning, and lock-hierarchy details.

### Observability, live traces, and metrics

Every Run receives a stable 32-hex W3C `trace_id` and records an OpenTelemetry-aligned GenAI trace tree across `trace_spans` and `trace_payloads` (`invoke_agent` root Run span, Router `chat` span, main/fallback/SubAgent/Rubric-grader `chat` turn spans with TTFT, reasoning latency, token/cache counts, incremental `input_delta`, and redacted `reasoning_content`, plus `execute_tool` spans including virtual-filesystem `empty_result` detection). Inside any conversation (`#thread/<id>`), expand the **Turn Trace Inspector** to watch live throttled (`150ms`), schema-encrypted (`pg_notify` → `/api/events?live_trace=1`) model reasoning and active tool execution in real time without per-chunk database writes, or inspect completed waterfall spans, retries, fallbacks, and superseded lease-takeover attempts.

In **Platform → Observability** (`#observability`), all signed-in workspace members can inspect live queue depth (`queued`, `running`, `awaiting_children`, active `waiting` tasks, `oldest_queued_seconds`, and `uncertain` pending external writes), registered standalone and managed Worker heartbeats (`idle`, `busy`, `draining` on `SIGTERM`, `stale` after `45s`, pruned after `24h`), active workspace `model_cooldowns`, authorized `event_channels` sync lag, and 24-hour trace volume. Active Run links on busy Workers are disclosed only to workspace administrators who also hold current access to that thread.

To investigate a run, open **Platform → Observability → Traces**. Search by title, Agent, model, task ID, thread ID, exact run ID or trace ID. Filter by current task status and run time. Each page shows up to ten distinct tasks, ordered by newest matching run. Expand a task title to see all its runs from first to last. Searching by trace ID opens the task and marks the match. Click a run to open it in the conversation's Turn trace inspector or copy its full trace ID with the adjacent button. Only conversations you can currently access are included, even for administrators.

Select **1–20 tasks → Compare runs** for one row per execution across the selection. Each row shows the model, recorded reasoning effort, status, elapsed time, requests and receipts, tools and failures, subtask count, tokens, cache usage and estimated cost. Select the task name in a row to open its exact trace. The **Model steps** table above the waterfall shows each model call and its linked tools, timing, usage and status. For older single-attempt runs without spans the table uses available model receipts and matching events, labeled as historical. Receipt data cannot establish the full attempt history.

Use the checkboxes to select 2–20 distinct tasks across pages or searches and click **Compare tasks**. Each task has one checkbox. Its row and comparison column cover all its own conversation runs, including nested model work in the same run. If a run asks for clarification and the next run completes the task, the task shows **Completed**. The earlier run records **Waited for reply**. Separately stored child tasks have their own rows. Filters only narrow the list.

- Model turns count recorded chat spans in the current or committed attempt. Execution time adds the root span durations, excluding queue time and gaps between runs.
- Approximate values (≈) use model receipts and recorded start and end times when spans are unavailable. A dash indicates missing data. Partial token or price totals include only reported values.
- Tokens, cache usage and estimated USD use the billing ledger. Tool counts and failures use recorded tool calls. Background channel ingestion is excluded. These are recorded charges and calls across the task, independent of the trace attempt shown.

The authenticated endpoints are `GET /api/observability/traces` (optional `q`, `state`, `days` and `before` cursor) and read-only `POST /api/observability/traces/runs` and `POST /api/observability/traces/compare` with a JSON `tasks` array of task IDs and `X-Workspace-Request: 1`. They return metadata and summary values without conversation bodies or trace payloads.

Configure trace retention, Prometheus/OpenMetrics scraping (ready for external Prometheus or Kubernetes KEDA autoscalers), and optional rolling OTLP JSONL file export via environment variables:

- `AGENTOS_TRACE_SPAN_RETENTION_DAYS` (default `90`) and `AGENTOS_TRACE_PAYLOAD_RETENTION_DAYS` (default `30`): whole-UTC-month retention windows enforced online via `DETACH PARTITION ... CONCURRENTLY` (skipping months referenced by active tasks or runs).
- `AGENTOS_METRICS_TOKEN`: enables constant-time Bearer token scraping on `GET /metrics` (workspace administrators can also inspect `/metrics` via session cookie). `GET /metrics` defaults to Prometheus `0.0.4` (`text/plain; version=0.0.4; charset=utf-8`) and negotiates OpenMetrics `1.0.0` (`application/openmetrics-text; version=1.0.0; charset=utf-8` with `# EOF`) when `Accept: application/openmetrics-text` is supplied.
- `AGENTOS_OTEL_LOG_DIR`: when set, API and Worker processes emit dual size-rotated standard OTLP JSON files (`traces.jsonl` with `{"resourceSpans": [...]}` and `logs.jsonl` with `{"resourceLogs": [...]}`, bounded by `AGENTOS_OTEL_LOG_MAX_BYTES`, default `52428800`, and `AGENTOS_OTEL_LOG_BACKUPS`, default `5`) ready for zero-code Fluent Bit / OpenTelemetry Collector shipping to OpenSearch or ClickHouse. All persisted spans, live WebSocket chunks, and OTLP JSONL lines pass through stateful secret redaction (`src/agentos/redaction.py`).

### Active Watchdog supervision

Stateless Workers evaluate deterministic per-invocation Watchdog supervision (`policy_version="v1"`) over settled tool calls, virtual filesystem path availability, and model turn budgets without issuing extra LLM judge requests:

- **Active default (`AGENTOS_WATCHDOG_MODE`)**: Workers run active Watchdog supervision (`enforce`) by default when `AGENTOS_WATCHDOG_MODE` is unset. Operators may set `AGENTOS_WATCHDOG_MODE=enforce` or `AGENTOS_WATCHDOG_MODE=observe` (passive diagnostic logging escape hatch); any other value (including retired `"nudge"`) rejects Worker startup before claiming runs. Agent definitions do not carry per-Agent `watchdog_mode` overrides.
  - `enforce` (default): rewrites first-miss unmounted virtual filesystem lookups (`path_correction`) into recoverable explanations pointing to mounted virtual handles or authorized read tools, appends at most one temporary tail hint (`nudge`) per episode, escalates persistent confirmed strong repetition (`repeat_error`, `repeat_read`, `repeat_delegation`, `cycle`) after guidance to one temporary `wrap_up` tail request, and then either returns a bounded partial result locally from a child `task` invocation (`child_returned`) or pauses the main Agent (`pause`) into `waiting` with localized recovery choices (`Continue`, `Finish with available evidence`, or custom instructions). Weak signals (`no_progress`, `high_input`, `slow_call`), polling states, and transient rate limits/5xx responses never force `wrap_up` or `pause`.
  - `observe` (operator diagnostic override): records in-flight slow-call (`>= 180s`) and stagnation/repetition observations (`runs.watchdog_summary` and `watchdog` trace spans) without changing tool outputs, model prompts, or run lifecycle. Setting `AGENTOS_WATCHDOG_MODE=observe` and restarting Workers immediately downgrades active and checkpoint-resumed runs without database migrations or losing active threads.
- **Observability and trace filtering**: **Platform → Observability** (`#observability`) displays live Worker `watchdog_mode` badges (`enforce` or `observe`), `watchdog_waiting_tasks` (`agentos_watchdog_waiting_tasks`), and mutually exclusive 24-hour Watchdog run counters (`agentos_watchdog_runs_24h{disposition="observed"|"intervened"|"paused"}`, keyed by `runs.watchdog_summary.last_event_at`). In **Platform → Observability → Traces** (`GET /api/observability/traces?watchdog=intervened|paused|observed`), filter accessible tasks by Watchdog history (`intervened` matches runs with `action_count > 0`, a superset of `paused`; `observed` matches tasks with Watchdog observations and zero interventions across all runs) and jump directly to recorded `watchdog` decision spans in the conversation's **Turn Trace Inspector**. For isolated local acceptance, run `uv run python tests/acceptance_watchdog.py --serve --mode enforce` against `AGENTOS_TEST_DB_URL`.

## Built-in web search and web fetch

New Agents grant `web` (`web_search` and `web_fetch`) by default under **Capability groups**; administrators can clear or re-enable `web` per Agent version. Existing threads retain their pinned version's `system_tools` permissions. No plugin, MCP connection, search key or proxy setup is required. The model must support tool calls.

| Example request | Tool arguments |
| --- | --- |
| Find the official Python zoneinfo documentation and cite it. | `web_search`: `{"query":"zoneinfo","domain":"docs.python.org"}` |
| What is the current weather in Shanghai? | `web_search`: `{"kind":"weather","query":"Shanghai"}` |
| What time is it now in Singapore? | `current_time`: `{"zone":"Asia/Singapore"}` |

The Worker executes public queries via `mcp.ClientSession` over Streamable HTTP against [Exa's keyless search endpoint](https://exa.ai/mcp). The service has free usage limits. Searches return up to five source URLs with bounded excerpts. Only structured search records supply citation URLs. Text from a page cannot create extra source records. A domain filter includes subdomains. Search snippets can be incomplete or untrusted. Never send confidential text. Agents should cite relevant sources and report gaps.

City names go to [Open-Meteo geocoding](https://open-meteo.com/en/docs/geocoding-api) using GeoNames data. Check the matched location for ambiguous names. Coordinates go to [Open-Meteo](https://open-meteo.com/en/docs) for current modeled conditions, Celsius temperature, WMO weather code and local timestamp. Attribute Open-Meteo when using the data. Its [free service terms](https://open-meteo.com/en/terms) restrict use to non-commercial purposes. Local clock queries are served exclusively by the offline `current_time` tool with an IANA time zone (passing `kind="time"` to `web_search` sends zero network requests and returns a recoverable validation error directing the caller to `current_time`).

Traffic is direct by default through `PinnedPublicNetworkBackend` (blocking private, loopback, link-local, `.svc`, `.cluster.local`, and DNS-rebinding addresses), including when the host defines HTTP proxy environment variables. Workers resolve direct web hostnames with system DNS by default (`AGENTOS_WEB_DNS_MODE=system` or unset). On networks where system DNS returns synthetic non-public addresses (such as `198.18.0.0/15` or IPv4-mapped equivalents), an operator may explicitly opt in per Worker with `AGENTOS_WEB_DNS_MODE=google_doh` to resolve A and AAAA records concurrently via Google Public DNS over HTTPS (`https://dns.google/resolve`, bootstrapped to `8.8.8.8`/`8.8.4.4`, TLS-verified for `dns.google`, `edns_client_subnet=0.0.0.0/0`, 5-second pair cap, 64 KiB cap) while retaining full public-address dialing validation and zero fallback between resolvers. Opting in discloses eligible public target hostnames and the Worker's egress IP to Google Public DNS; literals, single labels, and `.svc`/`.cluster.local`/`.local` names are always rejected before external lookup. For an optional search-only HTTP or HTTPS proxy, set `AGENTOS_WEB_SEARCH_PROXY` on each Worker and restart those Workers (`AGENTOS_WEB_SEARCH_PROXY` continues to govern `web_search` and weather independently, with no direct fallback, while `web_fetch` uses its direct validated path). Check the thread receipt for safe error codes and optional DNS reasons: `dns_non_public` means DNS returned a prohibited non-public address before dialing (paired with `search_unavailable` or `fetch_destination_denied`); `dns_lookup_failed` means resolution failed validation or timed out (paired with `search_unavailable`, `search_timeout`, `fetch_network_error`, or `fetch_timeout`). Model errors, HTTP 5xx origins, port restrictions, and legacy receipts without `reason` remain distinct. Search requests have a 15-second deadline and each response is limited to 512 KiB.

Upgrade the API and Workers together before granting search. The platform reserves `web_search` for new installations. If a PostgreSQL workspace already has a plugin registered under that ID, the existing wheel retains the name and its old grants. Only its registered digest can reload it. The built-in tool uses `builtin:web_search` in that workspace and needs a separate grant. An unpublished plugin stays hidden until its normal rollout completes.

## Distribute a Python tool to Workers

The first release supports Workers running as ordinary service accounts on a VM or local machine. Set up a managed Worker pool before the first upload. All processes share the same PostgreSQL workspace database (`AGENTOS_DB`). Wheel delivery uses the API over HTTP and each Worker needs its own writable plugin directory. Use HTTPS when the service connection leaves the host.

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

3. Build the [example timezone wheel](examples/timezone_tool/pyproject.toml) with `uv build --wheel --out-dir dist examples/timezone_tool`. Sign in as the configured administrator, open the plugin management page, select the resulting `.whl` and upload it (`POST /api/plugins` enforces a streaming 25 MiB upload cap, returning HTTP 413 `wheel_too_large` before buffering or persisting oversized packages). The page shows each target Worker, errors and a retry button for failed installations. Upload only trusted, self-contained wheels. Workers install offline with `pip install --no-deps --no-index --no-cache-dir` and run `pip check` before loading entry points. Installation commands share a 60-second deadline. Calls have up to 30 seconds including queue time, capped by the remaining run budget. Subprocesses have a scrubbed environment, bounded concurrency, and CPU and memory limits. Linux plugin Workers disable process dumps to restrict same-user access to the parent environment. Plugins still run under the Worker account and can access files and services available to it. Treat wheel publication as permission to execute code with that account’s privileges on every platform.

4. Keep an Agent creation or edit form open in another account. Once all target Workers load the wheel, **Time zone converter** appears unchecked. Select it and save. Start a new thread and ask it to convert `2026-01-12 09:00 Asia/Shanghai` to `America/New_York`. The tool receipt should read `2026-01-11 20:00`. Earlier threads keep the tool list of their original Agent version.

Subsequent new wheels load while the API and Workers are running. Each release is identified by its SHA-256 digest. Reuploading identical bytes reuses the release. Uploading selects the Workers that can claim tasks at that moment. A selected Worker that disconnects stays in the target list until it returns or explicitly drains. A Worker already offline at upload catches up when it returns, before it can claim tasks. Each manual retry starts a new installation attempt for that Worker. The first release supports new packages. In-place tool package upgrades remain deferred. For application rollouts, follow the [Kubernetes release procedure](docs/KUBERNETES.md#operations-and-recovery).

When updating an existing installation to the attempt-aware protocol, update the API first and then restart its Workers with the same stable IDs and plugin directories. The API migrates existing installation records at startup.

### Tool package contract

Publish a standard Python wheel with one or more entries in `[project.entry-points."agentos.tools"]`. Each entry name is a unique model tool ID. The entry points to a dictionary with `label`, `description`, `parameters` (an object JSON Schema), and `call` (an async function accepting one argument dictionary and returning a JSON-serializable result). The Worker verifies and loads the complete package before reporting readiness. See the [example implementation](examples/timezone_tool/src/agentos_timezone/__init__.py).

## Share a thread and Multi-Agent War Room

1. From the same project and database, run `uv run agentos add-member teammate`. Enter a password for the new account at the prompt.
2. Sign in as the task creator and open a thread. Find its member list above **Task threads**, or at the top of the thread on a narrow screen. The list identifies the creator and includes invited members as soon as they join. Use **Invite a teammate** there and enter `teammate`. The invitation gives this member access to the full conversation and lets them reply. Other tasks stay private. Click a section heading to expand or collapse its members, tasks or conversation tree.
3. In a separate browser profile or private window, sign in as `teammate`. Open the shared task from Router and send a reply. Both accounts see the author, reply and subsequent Agent response.
4. To try two windows of the same account, open two regular windows in one browser profile. Published messages sync automatically. Unsent drafts stay in the window where they were typed.
5. **Multi-Agent Shared Threads ("War Room")**: Select multiple Agents on **+ New Task** (`agent_ids`), type multiple `@mentions` (with offset-bound keyboard autocomplete), or invite and remove Agents in-thread via the **Thread Agents** roster panel (`GET/POST /api/threads/{thread}/agents`, `DELETE /api/threads/{thread}/agents/{agent_id}`).
   - Each enrolled Agent keeps its own pinned version, immutable `@handle`, isolated LangGraph checkpoint, private `/` virtual filesystem, tool/skill grants, personal OAuth waits, and per-Agent **Rerun** controls.
   - Multi-`@mention` turns run a durable `mode = 'stage_plan'` Router anchor Run (shown as **Router** in Trace Explorer and Execution log) using function-calling structured output with bounded recent public thread context (`<= 5` turns) and per-target `can_mention_peers` metadata: independent peers share a parallel stage across stateless Workers, one-way or non-collaborative relays run in ordered stages gated until every earlier-stage peer finishes, peer-mention-capable lead Agents asked to consult mentioned peers and synthesize emit a subset lead stage (marking omitted planning items `cancelled` with `delegated_to_lead` so `mention_agent(..., wait=true)` runs each peer once), and planner errors or invalid outputs fall back to a single parallel stage.
   - Every thread mounts a collision-free, single-transaction lease-fenced `/shared/` workspace backed by PostgreSQL (`<= 5 MiB` per file, `<= 20 MiB` per thread, tombstone-safe revision CAS, `tool_effects` crash-takeover deduplication, all-or-nothing mixed `apply_patch`, and `export_file`), requiring zero shared host or Kubernetes `ReadWriteMany` disks.
   - In multi-Agent threads, Agents with the `collaboration` capability group (`task` in `system_tools`) receive `mention_agent(handles, prompt, mode="sequential", wait=false)` bounded by `AGENTOS_TEAM_MAX_HOPS` (default `3`), inheriting `initiating_user` personal MCP credentials and preempting queued/pending autonomous handoffs atomically when a human posts a new message.
   - Pass one to ten active peer handles or IDs and a nonblank prompt of up to 4,000 characters. Repeated targets run once. With `wait` omitted or `false`, peers start after a successful handoff. With `wait=true`, a Worker can serve the peers while the caller pauses. The original tool call receives ordered results with public answers or safe failure reasons. Use `mode="parallel"` for independent reviews. Sequential mode stops at the first unsuccessful peer. The flag must be a JSON boolean.

If you deploy behind a reverse proxy, forward WebSocket upgrades on `/api/events` to the API.

## Try the General Agent

1. Sign in, open Router and send a message to General Agent. An ordinary conversation works with an empty business-tool selection.
2. To use a remote service, discover the MCP server in Connections, then select individual tools in the Agent editor. Published wheel tools and selected skill releases are also available.
3. Enable the `collaboration` capability group to use the built-in `general-purpose` helper inside the calling Run (`task`) and `mention_agent` in multi-Agent threads. The `general-purpose` helper cannot add itself to the roster, start other helpers or call `mention_agent`. Use **Invite Agent** and `mention_agent` to collaborate with other workspace Agents; `task` executes only `general-purpose`. The Agent API omits `delegate_ids` (omit the field or send `[]`; a nonempty list returns 422 `specialist_configuration_removed`).

## Verification

Use the [manual end-to-end test cases](testcases/README.md) to exercise a change in an isolated workspace. Automated tests run inside disposable per-test schemas in `agentos_test` (`AGENTOS_TEST_DB_URL`, defaulting to `postgresql:///agentos_test`) and are classified across eight product domains (`workspace`, `models`, `tools`, `multi_agent`, `mcp_channels`, `sandbox`, `observability`, `k8s`) and four execution tiers (`unit`, `integration`, `e2e`, `live`).

Use `scripts/qa.py` for fast post-change regression, 8-domain full-stack browser E2E smoke runs, and visual HTML dashboards (`dist/test-reports/latest/index.html`, including inline Chrome screenshots and copyable `uv run playwright show-trace` commands):

```sh
uv run python scripts/qa.py matrix
uv run python scripts/qa.py affected
uv run python scripts/qa.py smoke --trace
uv run python scripts/qa.py domain models
uv run python scripts/qa.py full
```

Standard static, type, coverage, and package checks:

```sh
uv run pytest tests/ --cov=src/agentos --cov-report=term-missing
uv run mypy --strict src/
uv run ruff check src/ tests/ scripts/
uv build
```

With Chrome installed, run the isolated browser, general-tools, and 3-Worker multi-Agent acceptance suites:

```sh
uv run pytest tests/acceptance_ui.py
uv run python tests/acceptance_retry.py
uv run python tests/acceptance_general_tools.py
AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python tests/acceptance_multi_agent.py
```

For interactive manual acceptance against the controlled fixture and local panel (strictly on `agentos_test`), run `uv run python tests/acceptance_general_tools.py serve`, `AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python tests/acceptance_multi_agent.py serve`, or start the deterministic multi-protocol loopback fixture `uv run python -m tests.protocol_stub --host 127.0.0.1 --port 18980`.

They check partial token counts, live task cards, translated errors, failed routing, late tool receipts, and retrying a submission after its response is lost.

With the API, Worker, valid model key and Chrome available, point the browser acceptance script at a **fresh test workspace**. It creates real tasks and uses the admin password from the environment:

```sh
uv run python tests/acceptance.py http://127.0.0.1:5184
```

The browser check logs in, inspects the initial Agent and tool catalog, and checks a conversation against its model receipt. The earlier weather and public README adapters are historical test fixtures.

### Workspace branding

Login, navigation and the favicon use the original Super Agent mark from `src/agentos/static/images/super-agent.svg`. The workspace serves its own assets and uses the system sans-serif stack. The [workspace branding specification](openspec/specs/workspace-branding/spec.md) defines the colour roles, gradients and responsive type sizes implemented in `src/agentos/static/workspace.css`.

### Optional sandbox projects

An administrator opens **Agents → Sandbox permission** to enable a General policy revision (with optional `approved_https` proxy policy) or pause/resume/revoke existing revisions. In the **Agent editor**, sandbox execution is controlled by a single **Allow sandbox execution** switch (showing the policy revision and network label, plus a link to manage policies). Both file read and file write capability groups are required to enable the switch; removing either group requires turning off sandbox execution first. When only one usable revision exists, no extra dropdown is needed; when multiple usable revisions exist, a new grant asks the administrator to pick a revision. Leaving the switch untouched preserves an existing pin (even while paused) without creating a new version; editing an Agent leaves earlier threads on their bound versions.

In a **New thread**, selecting eligible Agents explicitly previews automatic **Dedicated sandbox · Starts on first use** access with no Apply button. Click **Settings** only to opt an Agent out (**Off**) or put trusted collaborators with identical profiles, Skill releases, and input access into a **Shared** group (which names affected Agents and requires explicit confirmation because shared participants can see and modify each other's files, inputs, and running services). Automatic routing, invitations, and Channel conversations keep their default behavior.

In the thread's **Sandbox projects** panel, each eligible or assigned participant has one current status row (`Off for this thread`, `Waiting for first use`, `Starting`, `Stopping`, `Running · Sleeps at ...`, `Sleeping · Project files kept`, or blocked states for paused/revoked policies, incidents, missing storage, or pending cleanup). **View files** opens the authorized **Published thread files** list (with publishing Agent and `From sandbox` vs `Thread file` origin badges, or an empty-state explanation) without starting compute. Re-enabling a dedicated participant reuses its single compatible used project (or earliest compatible empty record), or asks the owner to pick among multiple or blocked retained records in **History** without silently creating an empty replacement. Only the current thread owner can assign, recycle (only when live and quiescent, stopping services while keeping project files), inspect uncertain operations, capture/import/seed under **More**, or permanently delete a project (only after compute stops; published downloads remain). Deployment, isolation, credentials, and migration are described in [Kubernetes operations](docs/KUBERNETES.md).

### Diagnosing model, web, and sandbox activity

The live thread progress indicator aggregates every active Run and reconciles starts and completions by Run, attempt, request, tool call, and sandbox operation identity (ordered by durable event sequence `seq`):

- **Model activity**: `model_attempt_failed` records an explicit `will_retry` flag. The UI shows retrying only when another attempt is scheduled (or observed for legacy runs without the flag), and preserves terminal errors such as HTTP 503 separately from earlier timeouts.
- **Direct web tools (`web_search`, `web_fetch`)**: Failed receipts stay visible with their tool name and bounded `reason` even when the overall Run completes. `dns_non_public` explains that DNS returned a non-public address and directs the operator to check Worker DNS; `dns_lookup_failed` reports a DNS resolution failure or timeout. Legacy receipts with only an error code (such as `search_unavailable` without `reason`) show the generic service error and never guess a DNS cause. A web tool failure never alters sandbox state.
- **Sandbox execution**: Lease-fenced `sandbox_phase` events emit `starting` on compute creation and `installing` (only for unambiguous literal `npm install`/`npm ci`/`pip install`/`pip3 install`/`uv pip install`/`uv sync`/`apt install`/`apt-get install` commands) or `running` (all other commands, scripts, pipelines, or wrappers) on command dispatch—never on staging-only calls or replays. On reconnect or refresh, active phase display reconciles strictly against the project's live `active_operation` tuple `(id, run, attempt, generation)`, and WebSocket session revisions refresh authorized thread and profile views automatically on reassignment, reaping, pause/resume, or deletion.

`context_info` reports the project's virtual root and its shell path. The usual root is `/workspace`. A collision with existing private files yields another virtual root. Always use the advertised root with file tools. Inside the sandbox the project remains at `/workspace`. Authorized main Agents and their general-purpose helpers can discover `execute` with `tool_search`. No project is mounted in the grader.

`execute` accepts only `command` (nonempty string), `cwd` (project directory or pinned Skill root), `timeout_seconds` (integer 1–600, default 120, capped by remaining budget), `background` (boolean, default false) and `inputs` (one to 64 source and destination pairs). Omit command options for staging alone. Commands run as root in the sandbox, with a 32 KiB limit per output stream. Check the exit status even if the tool itself succeeded. These are separate example calls.

```json
{"command":"python -m pip install -r requirements.txt","cwd":"/skills/main/pptx","timeout_seconds":180}
```

```json
{"inputs":[{"source":"/shared/report.csv","destination":"a/report.csv"}]}
```

```json
{"command":"wc -l inputs/b/report.csv","inputs":[{"source":"/shared/report.csv","destination":"b/report.csv"}]}
```

First read each source with `read_file`. Use the exact authorized path under the resolved shared, attachment or generated root. Staging accepts relative destinations under the project inputs directory, refuses collisions and returns ordered logical and shell paths and digests. It never writes back to the source. Resolve shared conflicts by rereading and explicitly merging changes. Use `read_file` for text and supported PNG, JPEG or PDF previews according to the current model connection. A binary PPTX requires rendering for inspection. Only the main Agent publishes a download with `export_file({"path":"/workspace/report.pptx"})`. The 5 MiB output limit applies to text, PNG, JPEG, PDF and validated PPTX presentations. This does not add PPTX as a model input or attachment type.

To share a frozen selection, the thread owner chooses **Save selection** in the project panel. Use relative paths under `/workspace`. Capture stops the running instance and keeps only the listed regular files. Copy the resulting selection ID into **Review read-only** on an unused reviewer project for an immutable `/baseline` mount, or **Copy files** on a fresh project in another thread for an independent writable copy. The caller must still have access to the source. Each file can be up to 5 MiB, up to 20 MiB in total. A selection contains neither a process snapshot nor the installed environment.
