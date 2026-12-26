# Proposal

## Why

A post-Revision-23 4-angle security, concurrency, Decision-model, and UI rescan uncovered critical defects in the newly shipped long-term memory and hybrid retrieval subsystem and adjacent runtime paths—including `DM-9` passing invalid `question`/`choices` keys to `google.genai.Client.aio.decisions.create`, cross-thread and private-to-shared thread privacy leaks, unredacted message indexing, gzip decompression-bomb bypasses on bounded auxiliary model streams, unfenced/non-atomic `/memory/` mutations, and a `tasks -> runs` lock-ordering inversion in `generate_image`. Resolving these defects restores multi-tenant privacy, lease-fenced data integrity, and native SDK delegation.

## What Changes

- **Memory Privacy, Private-to-Shared Transition Hardening, & Canonical Admin ACLs**:
  - Update `is_private_single_user_thread` to check `effective_task_members` and `delegation_links` / `channel_threads`; strip `<agent_memory>` blocks from `trace_payloads.input_delta`; dynamically re-verify thread privacy on live `/memory/user/` reads/writes and scrub retained checkpoint `memory_contents` and `/memory/user/` `ToolMessage`s whenever a private 1-on-1 thread transitions to multi-member (preserving mid-run/waiting `Store.invite` compatibility); neutralize `</agent_memory>` / `<memory_guidelines>` tag breakouts, and strip non-code HTML comments before indexing.
  - Unify Worker `_resolve_memory_context` with `channels.is_workspace_admin`, require both `author` and `initiating_user` authorization inside private single-user threads for Agent-driven `/memory/workspace/` and `/memory/agent/` writes, and restrict `search_history(scope="my_threads" | "all")` in shared threads to threads accessible to every effective thread member (and `current_task_id` only in Channel threads) with SQL-side ACL filtering before `LIMIT 500`.
- **Secret Redaction Before Message Embedding, Gzip Bomb Defense, & Native SDK / Transport Lifecycle**:
  - Redact `tasks.title` and `messages.text` via `redact_text` (and restrict to settled/consumed Runs) before embedding or indexing into `message_search_index`, redact returned excerpts, and add `"input"` to `_ECHOED_DICT_CONTAINER_KEYS` for diagnostic scrubbing.
  - Force `Accept-Encoding: identity` and reject compressed `Content-Encoding` responses in `_DecisionSdkTransport` (protecting Decision `256 KiB` and Embedding `2 MiB` caps), delegate OpenAI `/embeddings` to `openai.AsyncOpenAI`, replace transitive `wcmatch` usage with `deepagents` `_glob_search_files`, share a lifespan `httpx.AsyncClient` on `app.state` for `/api/memory/*`, and close `_ModelRoutingTransport` pools when `http=None`.
- **`DM-9` SDK Schema Fix, Decision Accuracy Guards, Lease-Fenced Atomic `/memory/` Ops, Lock Order, & `#memory` UI Race Fixes**:
  - Fix `DM-9` `google.genai` Decision SDK `instructions`/`criteria` schema, filter authentic user `HumanMessage`s for `DM-4`/`DM-9`, honor `write_file`/`edit_file` grants and `sandbox_and_writes` HITL policy, include `questions` bytes in `decision_model` `est_input`, fix `DM-8` Turn-2+ fallback hint leakage and `DM-1b` Turn-2+ `eager_tools` KV-cache stability, enrich `DM-5`/`DM-6` context, and bound `DM-1a`/`DM-2a`/`DM-7` inputs.
  - Add Run lease fencing (`_lock_and_check_lease`), `pg_advisory_xact_lock` + `ORDER BY key ASC` scope locking, `allow_overwrite` and NUL-byte guards, atomic all-or-nothing `/memory/` + `/shared/` `apply_patch` execution, non-starving metered message backfill & multi-page `search_history` pagination, `AgentOSPostgresBaseStore` `ListNamespacesOp` filtering, `tasks -> runs` lock ordering in `generate_image`, `AGENTOS_PLUGIN_ADMIN` on managed Worker Helm pods, and `#memory` / `#models` frontend race guards.

## Capabilities

### New Capabilities
<!-- None -->

### Modified Capabilities
- `long-term-memory`: Enforce private-to-shared transition isolation (trace scrubbing, `409 task_busy` invite guard, checkpoint rotation, `effective_task_members`), canonical admin/private-thread write ACLs, XML tag/comment sanitization, Run lease fencing, advisory scope locks, atomic `/memory/` `apply_patch`, valid `DM-9` `google.genai` Decision schema & grant guards, shared `/api/memory` HTTP client pooling, and `#memory` UI race protection.
- `agent-context`: Enforce shared-thread member-intersection and Channel isolation on `search_history(scope="my_threads" | "all")`, redact messages before external embedding and `message_search_index` storage, fix lexical backfill starvation / model-switch re-embedding / Run metering, and support deterministic multi-page hybrid pagination.
- `model-connections`: Block compressed decompression-bomb responses on Decision and Embedding transports, include `questions` bytes in Decision `est_input`, preserve Turn-2+ KV cache and skill-hint hygiene across `DM-1b`/`DM-8`, delegate OpenAI embeddings to `openai.AsyncOpenAI`, and enforce `tasks -> runs` lock ordering in `generate_image`.

## Impact

- **Backend (`src/agentos/memory.py`, `src/agentos/decision_model.py`, `src/agentos/context_tools.py`, `src/agentos/apply_patch_tool.py`, `src/agentos/deep_execution.py`, `src/agentos/deep_graph.py`, `src/agentos/deep_model.py`, `src/agentos/store_auth_agents.py`, `src/agentos/shared_store.py`, `src/agentos/image_generation.py`, `src/agentos/runtime.py`, `src/agentos/channels.py`, `src/agentos/redaction.py`, `src/agentos/api.py`)**: Privacy, security, concurrency, Decision SDK, and native OpenAI SDK fixes with zero new dependencies.
- **Frontend & Helm (`src/agentos/static/workspace.js`, `src/agentos/static/index.html`, `deploy/helm/agentos/templates/_helpers.tpl`)**: `#memory` async race & search scope fixes, `#models` prefill cleanup, and `AGENTOS_PLUGIN_ADMIN` parity on managed Workers.
