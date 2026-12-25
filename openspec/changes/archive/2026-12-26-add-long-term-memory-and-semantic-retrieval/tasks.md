# Tasks

Manual end-to-end acceptance cases are documented in [testcases.md](testcases.md) (`LTM-01` through `LTM-06`).

## 1. Schema, Embedding Connections, and Hybrid Indexing Engine

- [x] 1.1 Update `src/agentos/schema.sql`, `docs/DATABASE.md`, and `src/agentos/model_connections.py` to support `kind="embedding"` (`protocol` in `gemini` or `openai`, `input_media=[]`, `workspace_embedding_defaults`, role-mismatch 422 guards, and zero-config auto-reuse of configured `gemini` or official `openai` connections), plus idempotent `memory_entries` and `message_search_index` tables with `GIN (search_tsv)` and `768d` `REAL[]` vectors; verify schema migration idempotence and connection validation tests in `tests/test_long_term_memory.py` (`LTM-01`).
- [x] 1.2 Implement `src/agentos/memory.py` providing English + CJK bigram `tsvector` tokenization, normalized `768`-dimensional `embed_texts` (`google.genai.Client.aio.models.embed_content` and OpenAI `/embeddings` over `wrap_model_transport` within `RunBudget`, `model_cooldowns`, `output=0` `model_calls`, `stage="embedding"` spans, and non-fatal lexical fallback), and hybrid `RRF (k=60)` search across `memory_entries` and `message_search_index`, plus `AgentOSPostgresBaseStore` `SearchOp` relevance scoring in `src/agentos/shared_store.py`; verify hybrid cross-lingual and lexical-degradation unit/integration tests pass (`LTM-01`, `LTM-03`).

## 2. Scoped `/memory/` Mount, Native `MemoryMiddleware`, and `DM-9` Compaction Consolidation

- [x] 2.1 Implement `MemoryMountBackend` in `src/agentos/memory.py` and mount `/memory/` in `src/agentos/deep_execution.py` and `src/agentos/deep_graph.py` via native `create_deep_agent(..., memory=...)` (`MemoryMiddleware`), enforcing single-member private-thread isolation for `/memory/user/`, owner/admin write guards for `/memory/agent/` and `/memory/workspace/`, `execution_mode="plan"` read-only barriers, `redact_text` credential scrubbing, byte quotas, and 1:1 `memory_entries` synchronization on writes/edits/patches/deletes; verify cross-thread recall and shared-thread privacy tests pass (`LTM-02`).
- [x] 2.2 Add `DM-9` non-blocking Gemini Decision memory consolidation (`noul >= 0.70` value gate and `ADD | UPDATE | NOOP` conflict resolution) inside `_AgentOSSummarizationMiddleware._acreate_summary` (`src/agentos/deep_graph.py`) for private `act`-mode threads; verify compaction consolidation and non-fatal decision fallback tests pass (`LTM-04`).

## 3. Cross-Thread Hybrid `search_history`, Message Indexing, and `context_info`

- [x] 3.1 Index published `public` thread messages into `message_search_index` on Run completion / message submission with bounded lazy backfill, extend `search_history` in `src/agentos/context_tools.py` with `scope` (`"thread"` default, `"memories"`, `"my_threads"`, `"all"`) enforcing `task_members` / `tasks.owner` and channel ACLs, and expose `/memory/` virtual root and memory/embedding mode metadata in `context_info` while keeping `SYSTEM_TOOL_NAMES` at 22 tools; verify cross-thread ACL and hybrid search tests pass (`LTM-03`, `LTM-05`).

## 4. `/api/memory` Governance Endpoints and Localized `#models` / `#memory` UI

- [x] 4.1 Add authenticated `/api/memory`, `/api/memory/file`, `/api/memory/search`, and `/api/memory/clear` routes in `src/agentos/api.py`, add `kind="embedding"` controls and badges in `src/agentos/static/models.js`, and build the localized English / Simplified Chinese `#memory` governance view in `src/agentos/static/workspace.js`, `src/agentos/static/strings.js`, `src/agentos/static/workspace.css`, and `src/agentos/static/index.html` (preserving unsaved drafts and search queries across language switches); verify API authorization and UI/E2E localization tests in `tests/test_long_term_memory.py` and `tests/test_e2e_browser.py` (`LTM-01`, `LTM-04`, `LTM-06`).

## 5. Full-Suite Integration Verification

- [x] 5.1 Register `tests/test_long_term_memory.py` in `tests/qa_catalog.py`, run `ruff check`, `mypy --strict src/`, `uv run python scripts/qa.py full`, `openspec validate --all --strict`, and `uv build --wheel --offline`, and verify zero regressions across all 8 QA domains (`LTM-01`..`LTM-06`).

## Workflow follow-up

- Verify the completed implementation against all planned scenarios, publish `testcases/add-long-term-memory-and-semantic-retrieval.md` in `testcases/README.md`, sync delta specs, archive the change, and deploy to `minikube` `dev`.
