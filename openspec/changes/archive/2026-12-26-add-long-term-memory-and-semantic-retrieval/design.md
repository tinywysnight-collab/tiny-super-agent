# Design

## Context

See `proposal.md` for motivation. AgentOS runs stateless FastAPI and `512Mi`-capped Worker Pods backed by PostgreSQL 16 (where runtime DB roles lack superuser `CREATE EXTENSION` privileges and Kubernetes trials use `postgres:16-alpine` without `pgvector` pre-installed). At the same time, locked `uv.lock` already includes `deepagents.middleware.MemoryMiddleware`, `StoreBackend`, `google-genai` (`Client.aio.models.embed_content`), `httpx`, and `PinnedAsyncTransport` (`google_doh`), while `SYSTEM_TOOL_NAMES` enforces a strict 22-tool baseline contract.

## Goals / Non-Goals

**Goals:**
- Support explicit `kind="embedding"` connections (`gemini` and `openai`) in `#models` while automatically reusing configured `gemini` or official `openai` connections when no explicit embedding default is set.
- Reuse native `deepagents` `MemoryMiddleware` (`create_deep_agent(..., memory=...)`) over `StoreBackend` for always-on `AGENTS.md` memory without breaking Anthropic 4-breakpoint caching or OpenAI `prompt_cache_key`.
- Provide hybrid `768d` dense-vector + English/CJK `GIN` full-text `RRF (k=60)` retrieval over PostgreSQL 16 with zero superuser extension dependencies, keeping `/memory/**` virtual files and `memory_entries` 1:1 synchronized and keeping `SYSTEM_TOOL_NAMES` at 22 tools.
- Enforce multi-tenant and shared-thread privacy boundaries, `redact_text` credential scrubbing, `Plan`-mode read-only barriers, non-blocking `DM-9` compaction consolidation, and bilingual `#memory` governance.

**Non-Goals:**
- Baking local CPU PyTorch/ONNX embedding models into `512Mi` Worker Pods.
- Requiring external vector databases (Qdrant, Milvus, Elasticsearch) that introduce dual-write ACL drift.
- Injecting a user's private `/memory/user/` files into multi-member shared threads or public Channel threads.

## Decisions

1. **Unified `/memory/` Virtual Filesystem + Synchronized `memory_entries` Index (Zero Split-Brain, Zero Tool Bloat)**
   - *Decision*: Keep `/memory/` (`StoreBackend` over `AgentOSPostgresBaseStore`) as the authoritative Markdown file tree (`/memory/user/AGENTS.md` + `*.md`, `/memory/agent/AGENTS.md` + `*.md`, `/memory/workspace/*.md`) passed directly to `create_deep_agent(..., memory=memory_sources)`. Wrap the `/memory/` route in `MemoryMountBackend` so every virtual file write, edit, `apply_patch`, delete, `DM-9` update, or `/api/memory` edit atomically scrubs secrets via `redact_text()`, enforces quotas (`16 KiB` per `AGENTS.md`, `64 KiB` per topic `.md`, `512 KiB` per scope), and chunks/upserts Markdown sections into `memory_entries` (`search_tsv` + `768d` `embedding`). Extend existing `search_history` with `scope: "thread" | "memories" | "my_threads" | "all"` (default `"thread"`).
   - *Alternatives considered*: Adding three new top-level wire tools (`memory_save`, `memory_search`, `memory_delete`). Rejected because `MemoryMiddleware`'s prompt already instructs models to maintain `/memory/` via `edit_file`/`write_file`; separate save tools create split-brain state between files and DB rows and alter the 22-tool baseline.

2. **Explicit `kind="embedding"` Connection + Zero-Config Auto-Reuse (`EMBEDDING_DIM = 768`)**
   - *Decision*: Add `kind="embedding"` (`protocol` in `gemini` or `openai`, `input_media=[]`) and `workspace_embedding_defaults`. Resolution order in `resolve_embedding(db, ws)`:
     1. Explicit `workspace_embedding_defaults` connection (`kind="embedding"`).
     2. Auto-reuse an active configured (`secret IS NOT NULL`) `protocol="gemini"` connection on `generativelanguage.googleapis.com` using `gemini-embedding-001` (`output_dimensionality=768`, `task_type="RETRIEVAL_DOCUMENT" | "RETRIEVAL_QUERY"`).
     3. Auto-reuse an active configured `protocol="openai"` connection on `api.openai.com` using `text-embedding-3-small` (`dimensions=768`).
     4. `None` -> non-fatal lexical `GIN` fallback.
     All returned vectors are truncated/projected if `> 768`, zero-padded only if `< 768`, validated for finite floats, and L2-normalized so cosine similarity equals inner dot product. Run-scoped calls check `model_cooldowns`, reserve/settle `RunBudget`, record `model_calls(output=0)`, and emit `stage="embedding"` `trace_spans` under a `4.0s` timeout.

3. **Portable PostgreSQL 16 Hybrid `RRF (k=60)` Without Superuser Extensions**
   - *Decision*: Build `search_tsv TSVECTOR` in Python using ASCII/word tokens plus overlapping CJK 2-grams (`"容器出网"` -> `"容器 器出 出网"`) passed to `to_tsvector('simple', %s)` with a `GIN (search_tsv)` index on `memory_entries` and `message_search_index`. Store normalized `embedding REAL[]` (`768` `FLOAT4` elements, `~3 KiB`/row) filtered first by indexed `(ws, scope, scope_id)` or authorized `tasks` (`<= 2,000` memory chunks/scope, bounded recent/candidate window on cross-thread messages) and compute cosine dot product + `ts_rank_cd` fused via `1.0 / (60 + dense_rank) + 1.0 / (60 + lex_rank) + recency_bonus`.
   - *Alternatives considered*: Requiring `CREATE EXTENSION vector` (`pgvector`). Rejected as a hard dependency because neither host `agentos_dev_runtime` nor `postgres:16-alpine` ships `vector.so` or superuser privileges.

4. **Shared-Thread Privacy Barrier & Cross-Thread Message Indexing**
   - *Decision*: Determine `allow_user_memory` at Run setup under database read: `True` iff the task has zero `channel_threads` bindings, `tasks.owner == eff_user`, and `NOT EXISTS (SELECT 1 FROM task_members WHERE task = t.id AND member != eff_user)`. When `False`, `/memory/user/` is omitted from `CompositeBackend` routes, `create_deep_agent(..., memory=...)`, and `search_history(scope="memories"|"all")`. For `search_history(scope="my_threads"|"all")`, index public verified messages into `message_search_index` on `Store.finish` / message creation and lazily backfill up to `64` unindexed accessible messages on search without holding transactions open across embedding HTTP calls.

5. **`DM-9` Non-Blocking Compaction Consolidation**
   - *Decision*: At the end of `_AgentOSSummarizationMiddleware._acreate_summary` in private single-user threads (`allow_user_memory=True` and `execution_mode == "act"`), inspect compacted human messages; if a workspace `kind="decision"` connection is active, evaluate candidate user preference lines (`noul >= 0.70`) and classify `ADD | UPDATE | NOOP` against top matching `/memory/user/notes.md` bullets, persisting redacted updates non-fatally.

## Risks / Trade-offs

- **[Risk] Holding DB transactions open while awaiting embedding HTTP calls** → *Mitigation*: Resolve connection metadata in a short read transaction, release the connection before awaiting `embed_texts(...)`, and upsert `memory_entries` / `message_search_index` in a short write transaction afterward.
- **[Risk] Embedding provider model changes invalidating vector space** → *Mitigation*: Stamp `embedding_model` (`<protocol>:<model>:768`) on each indexed row and restrict dense cosine scoring to rows matching the active `embedding_model` tag while lexical `GIN` continues matching all rows; re-embed stale rows lazily on touch or search backfill.
- **[Risk] Prompt injection via shared Agent/Workspace memory** → *Mitigation*: Retain `MemoryMiddleware`'s `<memory_guidelines>` untrusted-data framing, strip HTML comments outside code fences, restrict `agent`/`workspace` writes to workspace/Agent owners in `act` mode, and scrub secrets on write.

## Migration Plan

1. Add idempotent `CREATE TABLE IF NOT EXISTS` statements and `model_connection_revisions` `kind` check constraint expansion (`'chat'`, `'image'`, `'decision'`, `'embedding'`) in `src/agentos/schema.sql`, bumping `agentos_schema_migrations` digest automatically on `agentos init` / startup.
2. Existing workspaces without an explicit `kind="embedding"` connection immediately gain `768d` semantic retrieval if a Gemini or official OpenAI connection is configured, or lexical `GIN` retrieval otherwise, with zero manual migration steps.
