# Proposal

## Why

AgentOS currently isolates virtual files (`/shared/`) and history search (`search_history`) strictly within a single thread, forcing users to repeat durable personal preferences and Agents to re-learn workspace conventions in every new conversation while relying on unindexed substring matching that fails on cross-lingual or conceptual paraphrases. Adding cross-thread long-term memory with hybrid dense-vector and lexical retrieval lets Agents retain durable context across sessions while preserving multi-tenant privacy, prompt-cache efficiency, and zero mandatory configuration friction.

## What Changes

- **Explicit `kind="embedding"` Model Connections with Zero-Config Auto-Reuse**:
  - Extend workspace model connections with `kind="embedding"` (`protocol` in `gemini` or `openai`, `input_media=[]`, dedicated `workspace_embedding_defaults` table independent of `chat` and `decision` defaults) configurable in `#models` and `POST/PUT /api/models`.
  - When no explicit default `kind="embedding"` connection is configured, automatically reuse an active configured `gemini` connection (`gemini-embedding-001`) or official `openai` connection (`text-embedding-3-small`) to produce L2-normalized `768`-dimensional vectors over `PinnedAsyncTransport`, falling back non-fatally to lexical retrieval if unavailable or cooled down.
- **Tier-1 Always-On Core Memory via Native `deepagents` `MemoryMiddleware`**:
  - Mount `/memory/` in `CompositeBackend` over `AgentOSPostgresBaseStore` (`StoreBackend`) with `agent` (`/memory/agent/AGENTS.md` and topic `.md` files), `workspace` (`/memory/workspace/*.md`), and `user` (`/memory/user/AGENTS.md` and topic `.md` files) scopes, wired directly into `create_deep_agent(..., memory=...)` so Anthropic and OpenAI prompt caches stay warm.
  - Enforce a strict shared-thread privacy barrier: mount and auto-inject `/memory/user/` only in single-member non-channel private threads so private personal memories never leak into shared multi-user or channel conversations; enforce secret redaction (`redact_text`), byte quotas, admin/owner write guards on `agent`/`workspace` scopes, and `execution_mode="plan"` read-only barriers.
- **Tier-2 Hybrid Semantic + Lexical Index & ACL-Enforced Cross-Thread `search_history`**:
  - Add `memory_entries` and `message_search_index` tables in PostgreSQL 16 using native `GIN (search_tsv)` (combining English tokens and CJK bigrams with zero superuser `CREATE EXTENSION` requirement) plus normalized `768`-float dense vectors (`REAL[]`), ranked via Reciprocal Rank Fusion (`RRF, k=60`).
  - Keep the 22-tool `SYSTEM_TOOL_NAMES` catalog unchanged: synchronize `/memory/**` virtual file writes/edits/deletions directly into `memory_entries`, upgrade `AgentOSPostgresBaseStore` `SearchOp` scoring, and extend `search_history` with optional `scope` (`"thread"` default, `"memories"`, `"my_threads"`, `"all"`) strictly filtered by `task_members` / `tasks.owner` and channel visibility.
  - Add `DM-9` non-blocking Gemini Decision memory consolidation during conversation compaction in single-user private threads (`noul >= 0.70` value gate and `ADD | UPDATE | NOOP` conflict resolution).
- **Bilingual `#memory` Governance View & API**:
  - Add `/api/memory` endpoints and a localized English / Simplified Chinese `#memory` workspace view to inspect active embedding status, browse/edit/delete `/memory/` files (preserving unsaved drafts across language switches), test hybrid semantic search, and clear personal memories.

## Capabilities

### New Capabilities
- `long-term-memory`: Cross-thread `/memory/` virtual filesystem (`user`, `agent`, `workspace` scopes) integrated with `deepagents` `MemoryMiddleware`, shared-thread privacy isolation, secret scrubbing, synchronized `768d` + `GIN` `RRF` hybrid indexing, `DM-9` compaction consolidation, and `/api/memory` governance endpoints.

### Modified Capabilities
- `model-connections`: Add `kind="embedding"` (`gemini` and `openai` protocols, `workspace_embedding_defaults`, role separation, zero-config auto-reuse fallback, `output=0` metering, and `stage="embedding"` trace spans).
- `agent-context`: Report `/memory/` availability in `context_info` and extend `search_history` with `scope` (`thread`, `memories`, `my_threads`, `all`) backed by ACL-filtered hybrid semantic and lexical `RRF` retrieval.
- `interface-localization`: Localize `#models` `kind="embedding"` controls/badges and the `#memory` inspection, editor, hybrid search, and deletion UI in English and Simplified Chinese while preserving unsaved drafts across language switches.

## Impact

- **Database (`src/agentos/schema.sql`, `docs/DATABASE.md`)**: Idempotent `workspace_embedding_defaults`, `memory_entries` (`GIN (search_tsv)` + `REAL[]` `768d` vector), `message_search_index` (`GIN (search_tsv)` + `REAL[]` `768d` vector), and `model_connection_revisions.kind` constraint expansion (`'chat'`, `'image'`, `'decision'`, `'embedding'`).
- **Backend (`src/agentos/model_connections.py`, `src/agentos/memory.py`, `src/agentos/shared_store.py`, `src/agentos/context_tools.py`, `src/agentos/deep_graph.py`, `src/agentos/deep_execution.py`, `src/agentos/api.py`)**: Embedding client & auto-discovery, `MemoryMountBackend`, hybrid `RRF` indexer/retriever, `DM-9` consolidation, `search_history` cross-scope search, and `/api/memory` routes. Zero new third-party dependencies in `pyproject.toml`.
- **Frontend (`src/agentos/static/models.js`, `src/agentos/static/workspace.js`, `src/agentos/static/strings.js`, `src/agentos/static/workspace.css`, `src/agentos/static/index.html`)**: `#models` `Embedding` option and `#memory` sidebar page.
