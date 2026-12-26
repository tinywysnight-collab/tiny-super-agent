# agent-context Specification

## Purpose

An Agent can check its capabilities, working plan, time and remaining context, then recover relevant information without expanding its authority.

## Requirements

### Requirement: Discover authorized tools and procedures

An Agent with any enabled capability group (`tool_search`) SHALL list or filter its enabled tools, plugins, pinned skills, `general-purpose` helper, and multi-Agent `mention_agent` without widening access. Mid-run deferred MCP unlocking SHALL omit mutating tools in `plan` mode, retain Anthropic inline `tool_addition` schemas alongside hydrated media blocks (with HTTP 400/422 fallback), and append by first-read order elsewhere.

#### Scenario: Discover a deferred operation and a skill

- **WHEN** an Agent with `files_read`, eight MCP operations (including mutating operations), a wheel and a skill searches for a matching operation and procedure, unlocks deferred MCP operations across separate turns (including a turn that also reads an image attachment on Anthropic and a turn running in `execution_mode="plan"`)
- **THEN** it receives the correct `/mcp-tools/main/...` and `/skills/main/...` paths with deferred MCP operations reporting `callable_now: false` until their `/mcp-tools/main/.../SKILL.md` file is read, `execution_mode="plan"` withholds mutating deferred MCP schemas from disclosure, Anthropic requests keep top-level `tools` unchanged and retain anchored inline `tool_addition` blocks and beta headers alongside hydrated user media blocks (or fall back automatically if rejected by a proxy), non-inline protocols append newly unlocked tools strictly in first-read order without shifting earlier tools, and reading a skill does not change grants.

#### Scenario: Separate the built-in helper catalog from its parent

- **WHEN** a main Agent with `collaboration` runs inside a multi-Agent thread alongside another enrolled workspace peer and delegates to its built-in `general-purpose` helper, and each invokes `tool_search`
- **THEN** the main Agent discovers `task` (`general-purpose`) and `mention_agent`, the `general-purpose` child discovers only inherited non-main tools without `task`, `export_file`, or `mention_agent`, neither scope discovers workspace specialists under `task`, and no scope receives another thread peer's private tools, secrets or mounts.

#### Scenario: Discover mention_agent only in multi-Agent threads with system tools enabled

- **WHEN** a main Agent with `collaboration` runs first in a single-Agent thread and then in a multi-Agent thread alongside an invited peer (and delegates to its `general-purpose` child), versus an Agent whose `collaboration` group or all `capability_groups` (`[]`) is disabled
- **THEN** `mention_agent` is absent in the single-Agent thread, inside the `general-purpose` subagent, and on any Agent lacking `collaboration`, and appears as an active AgentOS thread-coordination tool only for a `collaboration`-enabled main Agent in a multi-Agent thread.

#### Scenario: Discover generate_image only when an image connection is bound

- **WHEN** a standard Agent without `image_model_connection` and an image-enabled Agent bound to `Nano Banana Studio` (plus its `general-purpose` subagent) each invoke `tool_search`
- **THEN** `generate_image` is absent on the unbound Agent and on unrelated thread peers, and appears as an immediately callable AgentOS image-generation operation on both the image-enabled main Agent and its `general-purpose` subagent without exposing credentials.

### Requirement: Inspect working context and the local clock

Automatic `context_info` (when any capability group is active) and `conversation`-grouped `current_time` SHALL return a bounded scope view and a UTC or IANA timestamp. `context_info` reports the active Agent, visible virtual roots (`/shared/`, `/memory/` when file reads are permitted, and `{generated_root}/` scopes), memory scope/embedding status, chat and image models, helper availability, active peer `@handle`s, and remaining limits without secrets.

#### Scenario: Check context before delegating

- **WHEN** the Agent checks its context after one model turn and before `general-purpose` delegation
- **THEN** it sees the current model, built-in helper availability, remaining calls, time and token estimates labeled as estimates. The `general-purpose` child sees its child scope without `task` or `mention_agent`. Inspection changes no model or grant.

#### Scenario: Check time without a network connection

- **WHEN** an Agent with `conversation` enabled and `web` disabled requests UTC, `Asia/Shanghai` and `Invalid/Zone` via `current_time`
- **THEN** the first two results contain the zone and offset at the current instant, the third reports an invalid zone, and no HTTP lookup occurs.

#### Scenario: Inspect thread Agent roster, /shared/ root, and remaining hop allowance

- **WHEN** `@architect` executes at `hop_index = 1` (`max_hops = 3`) in a thread shared with active `@security-reviewer` and removed `@perf-reviewer` and invokes `context_info`
- **THEN** the result lists `/shared/` among visible virtual roots, discloses active peer `@security-reviewer` (excluding removed `@perf-reviewer` from active handoff targets and omitting peer private tools or secrets), and reports `hop_index = 1`, `max_hops = 3`, and `remaining_hops = 2`.

#### Scenario: Inspect bound image model, generated root, and remaining image call budget

- **WHEN** an image-enabled Agent configured with `max_image_calls=6` completes one `generate_image` call first in a single-Agent thread (including a legacy collision-prefixed task) and then as `@visual-designer` in a multi-Agent thread (delegating to `general-purpose`) and invokes `context_info`
- **THEN** `context_info` reports the bound image model name, `visual_check_available` reflecting the primary chat connection's `"image"` setting, the resolved `{generated_root}/main/` active write root in single-Agent runs or `{generated_root}/main-<agent_id>/` in multi-Agent runs (shared by parent and `general-purpose`), and `remaining_image_calls = 5` without exposing base URLs or API keys.

#### Scenario: Report mounted memory virtual root and active embedding mode without secrets

- **WHEN** an Agent with `files_read` enabled invokes `context_info` first in a single-member private thread and then in a multi-member shared thread
- **THEN** `context_info` lists `/memory/` in `virtual_roots`, reports `user` memory active in the private thread and withheld in the shared thread alongside `agent` and `workspace` scopes and the active semantic/lexical retrieval mode, and exposes zero provider URLs or API keys.

### Requirement: Recover the plan and published history

`write_todos` SHALL echo the updated checklist without `read_todos`, and `search_history` SHALL accept `scope` (`"thread"` default, `"memories"`, `"my_threads"`, or `"all"`). `"thread"` searches the current thread within `snapshot_msg_seq`; cross-thread scopes redact message secrets before embedding or indexing, meter Run backfills without lexical starvation, paginate deterministically, and restrict shared threads to common member threads (and Channel threads to the current thread).

#### Scenario: Find an earlier decision after a pause

- **WHEN** the Agent updates a two-item plan via `write_todos`, asks a question, resumes after a restart, updates one item via `write_todos`, and searches history for `violet-92`
- **THEN** `write_todos` returns the preserved checklist items with their latest statuses, `read_todos` is absent from the tool catalog, and `search_history` returns the matching published message with a stable reference while tokens present only in another thread, a draft or a trace yield no hit.

#### Scenario: Search speaker-attributed public messages across participating thread Agents

- **WHEN** member `alice` posts one note containing `amber-41`, `@architect` and `@security-reviewer` each assemble and publish `amber-41` in their replies (without literal `amber-41` in their trigger prompts) while `@architect` writes `amber-41` in private `/scratch.md`, and a parallel peer later publishes `late-peer-88` after a slow peer's `snapshot_msg_seq`
- **THEN** a post-stage `search_history` for `amber-41` returns exactly three `public` excerpts attributed to `alice`, `Architect`, and `Security Reviewer` (omitting `/scratch.md`), while the slow peer's in-stage `search_history` (including paginated cursors) returns zero hits for `late-peer-88` until a subsequent stage or turn.

#### Scenario: Search memories and authorized past threads with hybrid semantic RRF and strict ACL

- **WHEN** `alice` has private threads (including messages containing raw API tokens and >64 historical messages across lexical and switched-embedding modes) plus a shared thread with `bob` and a GitHub Channel thread, `bob` has a private thread `bob-secret-77` and also resumes `alice`'s paused Run in their shared thread, and `search_history` runs across `"thread"`, `"my_threads"`, `"memories"`, and `"all"` (including multi-page cursors beyond page 2)
- **THEN** message indexing scrubs secrets before calling external embedding providers or storing `message_search_index` rows (skipping queued/unconsumed-cancelled Runs), lexical and switched-model backfills index older messages within `RunBudget` without starvation, multi-page cursors paginate deterministically past 40 hits, `alice`'s private Run recalls `alice`'s redacted threads and memories while excluding `bob-secret-77`, and the shared thread with `bob` (even when `bob` resumes `alice`'s paused Run) and the Channel thread never return `alice`'s 1-on-1 private threads or `/memory/user/`.

### Requirement: Request context compaction within the current budget

An Agent granted `compact_conversation` (or reaching automatic thresholds) SHALL compact older context while preserving recent exchanges, tool pairs, virtual files, permissions, and history. Pre-summarization truncation and offloading SHALL spare protected-tail outputs and raw-coordinate post-summary messages, and summaries SHALL prepend a working-state anchor with touched paths, checklist items, mutating lineage receipts, and user constraints.

#### Scenario: Compact eligible context and keep working

- **WHEN** an Agent with an unlocked MCP operation, active `write_todos` items, read-only and mutating business tool receipts, touched virtual or `/shared/` files, and user constraints requests compaction or crosses the automatic Stage-1 (`60%`) and Stage-2 (`85%`) thresholds across multiple compaction cycles
- **THEN** current-turn and protected-tail large `ToolMessage` results remain intact when all messages fit inside the retained tail, subsequent Stage-1 offloading after an earlier compaction preserves all post-summary messages without coordinate-space truncation, full compaction charges one summary to that run and prepends a `[Preserved Working State]` anchor block listing touched paths, pending checklist items, only mutating business tool receipts from the active Run lineage, and key user constraints, the original transcript remains visible, and subsequent turns continue without repeating completed calls.

#### Scenario: Refuse premature or over-budget compaction

- **WHEN** the history is too short or a summary would exceed a hard run limit
- **THEN** a premature request reports no change and consumes no summary call. A hard limit retains its existing terminal reason and prevents dispatch. Neither outcome discards the original context.

### Requirement: Distinguish peer consultation from internal delegation

Discovery, context inspection and instructions SHALL agree with actual tool exposure. A `collaboration`-enabled main Agent in a multi-Agent thread can discover `mention_agent`, its optional `wait` behavior, active peer handles and remaining hop allowance, while `task` exposes only `general-purpose`. Workspace peers MUST NOT appear as `task` choices. Discovery MUST NOT expand grants or expose private peer context.

#### Scenario: Discover the correct collaboration options for the current scope

- **WHEN** Architect has `collaboration` enabled in a new single-Agent thread, then Security is invited and later removed
- **THEN** only while the peer is active can Architect discover `mention_agent`. Its schema describes the handoff default and the result of waiting. The context lists active handles and remaining hops without peer tools, hidden prompts or credentials. The `task` helper remains `general-purpose` throughout. Delivering an already accepted result after removal does not expose the tool or grant permission to submit another call.

#### Scenario: Exclude coordination from child and zero-tool scopes

- **WHEN** a built-in `general-purpose` helper or a main Agent with `collaboration` disabled (or `capability_groups: []`) attempts to discover or invoke `mention_agent` in a multi-Agent thread
- **THEN** none receives or can invoke `mention_agent`, and no scope discovers workspace Agents under `task`.

### Requirement: Preserve public member inputs across peer waits

Authorized thread Agents SHALL retain access to accepted public member messages and their attachment references within their own snapshot across suspension, continuation and cancellation after consumption. Fresh context, checkpoint updates and `search_history` MUST agree on eligible member messages. No unexecuted queued input, future answer, private tool record or unpublished synthesis may become visible through this rule.

#### Scenario: Read a consultation prompt while the caller waits and after it continues

- **WHEN** an attached member prompt starts a waiting consultation with a new peer and a peer with an existing checkpoint, and another Agent joins after synthesis
- **THEN** each sees the original message once with its authorized attachment manifest in context. Searching for its marker returns the same author and message reference. An answer added above the reader's snapshot stays outside the result. The caller's own tool results retain their original call order without exposing them to peers.

#### Scenario: Distinguish consumed input from cancelled queued work

- **WHEN** a member redirects a parked caller after its first input was consumed, and a later Agent inspects history that also contains an unexecuted cancelled request
- **THEN** the later Agent can find the consumed message and its attachment reference in context and history search. The unexecuted request, its files and any unpublished synthesis are absent.

### Requirement: Disclose only effective project capabilities

Tool discovery SHALL expose `execute` exactly when the same scope's model can call it. Context inspection SHALL describe the effective assignment, logical file root, physical shell root and reset state without allocating an instance or disclosing provider identifiers, credentials or other Agents' projects.

#### Scenario: Compare discovery with the callable tool list
- **WHEN** a caller has no assignment or has lost authorization
- **THEN** it has no project route. The callable list and search omit execute. Where discovery is still permitted, context gives no project path.
- **WHEN** an authorized Agent or helper starts a new turn with a retained assignment while deployment or profile access is temporarily disabled, the project is quarantined or its volume is missing
- **THEN** the turn can use discovery and otherwise permitted non-project tools. The callable list and search omit execute. Context reports only the caller's own logical project prefix, assignment mode and safe reason. It withholds shell access, storage and provider identifiers and other projects. A queued Run awaiting a capable Worker has no model turn until claimed.
- **WHEN** a permitted Agent or its eligible built-in helper inspects an assigned project before first use and after rebuild
- **THEN** both surfaces agree on availability. Context reports shared or dedicated mode, the actual logical root including any alternate prefix, physical /workspace, generation or unallocated state, and whether temporary state was reset. Inspection alone never starts compute.

### Requirement: Grade sandbox work from bounded evidence

The read-only rubric grader SHALL see appropriately scoped redacted command and project export receipts for the evaluated Run even if they are framework tools. The grader MUST NOT receive execution authority, live sandbox mounts, raw project bytes or management credentials.

#### Scenario: Evaluate a sandbox result without executing it again
- **WHEN** a verified turn runs a command and exports an artifact before the rubric grader inspects the result
- **THEN** the grader can read bounded status, exit and artifact evidence under /tool_receipts/ without disclosure of private output, commands or foreign records. Missing evidence cannot be inferred from an answer or an additional sandbox call.
