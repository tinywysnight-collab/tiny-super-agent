# long-term-memory Specification

## Purpose

Persist cross-thread personal, Agent, and workspace memories as readable virtual Markdown files synchronized with a hybrid semantic and lexical retrieval index and workspace governance controls.

## Requirements

### Requirement: Mount scoped long-term memory files with shared-thread privacy isolation

Runs SHALL mount `/memory/agent/` and `/memory/workspace/` across threads (read-only unless the initiating user is the workspace or Agent owner in `act` mode) and auto-inject `/memory/agent/AGENTS.md` with `<memory_guidelines>` trust and prompt-cache boundaries. `/memory/user/` and `/memory/user/AGENTS.md` SHALL mount and auto-inject only in single-member non-channel private threads. All `/memory/` writes MUST scrub credentials and enforce byte quotas and `plan`-mode read-only barriers.

#### Scenario: Retain user preferences across private threads without leaking into shared threads

- **WHEN** member `alice` tells an Agent in a private thread to save a durable preference into `/memory/user/AGENTS.md`, starts a second private thread with any Agent, and later participates alongside `bob` in a shared multi-member thread (or a Channel-bound thread)
- **THEN** the second private thread automatically loads `alice`'s `/memory/user/AGENTS.md` into `<agent_memory>` without re-prompting, whereas the shared thread with `bob` and the Channel thread neither inject `/memory/user/AGENTS.md` nor expose `/memory/user/` to `ls`, `read_file`, `grep`, or `search_history`.

#### Scenario: Enforce secret redaction, byte quotas, and plan-mode or role write barriers

- **WHEN** a private Run in `act` mode writes text containing an API bearer token or provider key to `/memory/user/notes.md`, an oversized payload exceeding the `16 KiB` `AGENTS.md` or `64 KiB` topic-file limit is submitted, a `plan`-mode Run attempts any `/memory/` mutation, or non-owner member `bob` attempts to write `/memory/agent/AGENTS.md` or `/memory/workspace/conventions.md`
- **THEN** the private `act`-mode write persists only redacted text with zero plaintext secrets, oversized writes and non-owner `agent`/`workspace` mutations fail cleanly with actionable errors without partial persistence, and `plan`-mode Runs withhold and block all `/memory/` write operations.

### Requirement: Index memory files for hybrid dense-vector and lexical RRF retrieval

Every create, edit, patch, or delete under `/memory/` (through virtual filesystem operations, compaction consolidation, or `/api/memory`) SHALL synchronize `memory_entries` in PostgreSQL with an English-and-CJK full-text `tsvector` (`GIN`-indexed) and, whenever an embedding source is active, an L2-normalized `768`-dimensional vector, ranking queries via Reciprocal Rank Fusion (`RRF`) without requiring superuser PostgreSQL extensions.

#### Scenario: Recall cross-lingual and conceptual memories when zero literal keywords overlap

- **WHEN** `/memory/agent/concurrency.md` records an English technical note about `CAS revision`, `ABA conflict`, and `tombstone` fencing while an unrelated `/memory/agent/ui.md` note mentions UI styling, and an Agent or user queries in Simplified Chinese for how to prevent multiple bots from overwriting the same file simultaneously
- **THEN** hybrid `768d` vector + `GIN` `RRF` retrieval ranks the `concurrency.md` memory entry first with a positive relevance score despite zero shared literal keywords, and deleting or editing `concurrency.md` immediately removes or updates its indexed entries.

#### Scenario: Degrade gracefully to English and CJK lexical retrieval without embeddings

- **WHEN** a workspace has neither an explicit `kind="embedding"` connection nor an auto-reusable Gemini or OpenAI connection (or the embedding endpoint fails transiently), and `/memory/user/troubleshooting.md` contains both English error codes (`198.18.0.107`) and Simplified Chinese phrases (`容器出网代理排障`)
- **THEN** memory writes still commit cleanly with `embedding IS NULL` and `GIN`-indexed English and CJK bigram tokens, and queries for either `198.18.0.107` or `出网代理` return the matching memory entry without failing the Run.

### Requirement: Consolidate durable private preferences on compaction and expose governance endpoints

During conversation compaction in a single-member private thread when a workspace `kind="decision"` model is active, the Worker SHALL non-fatally score candidate user preferences (`noul >= 0.70`) and apply `ADD`, `UPDATE`, or `NOOP` updates into `/memory/user/` without blocking compaction. Authenticated `/api/memory` endpoints SHALL let members inspect, hybrid-search, edit, and clear their own `user` memory while restricting `agent` and `workspace` writes to authorized owners.

#### Scenario: Consolidate high-value preferences on compaction and manage memories via API

- **WHEN** a long private conversation containing a durable preference (`noul >= 0.70`) and transient small talk (`noul < 0.70`) undergoes context compaction, and the member subsequently inspects `GET /api/memory`, searches via `POST /api/memory/search`, edits `/memory/user/AGENTS.md` via `PUT /api/memory/file`, and clears personal memory via `DELETE /api/memory/clear` (while a non-admin member attempts `PUT /api/memory/file` on `scope="workspace"`)
- **THEN** compaction persists only the redacted durable preference (updating rather than duplicating matching facts) without failing if the decision service errors, `/api/memory` reflects the active embedding mode, file edits and one-click clear synchronize both `/memory/user/` and `memory_entries` immediately, and the non-admin `workspace` mutation returns HTTP 403 (`access_denied`).
