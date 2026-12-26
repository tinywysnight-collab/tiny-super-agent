# long-term-memory Specification

## Purpose

Persist cross-thread personal, Agent, and workspace memories as readable virtual Markdown files synchronized with a hybrid semantic and lexical retrieval index and workspace governance controls.

## Requirements

### Requirement: Mount scoped long-term memory files with shared-thread privacy isolation

Runs SHALL mount `/memory/agent/` and `/memory/workspace/` across threads (writable only by authorized owners in private `act`-mode threads under lease fencing and atomic quotas) and auto-inject `/memory/agent/AGENTS.md` with neutralized XML tags. `/memory/user/` SHALL mount only in single-member non-channel threads (including delegated children), omitting `<agent_memory>` from trace payloads and masking retained checkpoint user-memory state when a thread adds members.

#### Scenario: Retain user preferences across private threads without leaking into shared threads

- **WHEN** member `alice` tells an Agent in a private thread to save a durable preference into `/memory/user/AGENTS.md`, starts a second private thread with any Agent, and later participates alongside `bob` in a shared multi-member thread, a delegated child of a shared thread, or a Channel-bound thread (including inviting `bob` mid-run, during an `ask_user` wait, or after a private Run on `alice`'s thread)
- **THEN** the second private thread loads `alice`'s `/memory/user/AGENTS.md` into `<agent_memory>`, inviting `bob` immediately revokes live `/memory/user/` access and masks retained checkpoint `memory_contents` and prior `/memory/user/` tool outputs while `GET /api/threads/{thread}/traces` payloads omit `<agent_memory>`, and shared, delegated-shared, and Channel threads neither inject `/memory/user/AGENTS.md` nor expose `/memory/user/` to `ls`, `read_file`, `grep`, or `search_history`.

#### Scenario: Enforce secret redaction, byte quotas, and plan-mode or role write barriers

- **WHEN** a private Run in `act` mode writes text containing credentials, `</agent_memory>` breakout tags, or non-code HTML comments to `/memory/`, a concurrent or multi-file `apply_patch` / `write_file` call exceeds the `16 KiB` `AGENTS.md`, `64 KiB` topic-file, or `512 KiB` scope limit (or attempts to overwrite an existing file while `edit_file` is disabled, or executes after losing its Run lease), a `plan`-mode or shared-thread Run attempts any `/memory/` mutation, or non-owner `bob` resumes an admin's paused shared-thread Run
- **THEN** valid private `act`-mode writes scrub secrets, neutralize boundary tags, strip non-code HTML comments, and commit atomically under Run lease fencing and serialized scope locks, while oversized, `edit_file`-disabled overwrite, expired-lease, `plan`-mode, shared-thread, and non-owner `agent`/`workspace` mutations fail cleanly with zero partial persistence.

### Requirement: Index memory files for hybrid dense-vector and lexical RRF retrieval

Every create, edit, patch, or delete under `/memory/` (through virtual filesystem operations, compaction consolidation, or `/api/memory`) SHALL synchronize `memory_entries` in PostgreSQL with an English-and-CJK full-text `tsvector` (`GIN`-indexed) and, whenever an embedding source is active, an L2-normalized `768`-dimensional vector, ranking queries via Reciprocal Rank Fusion (`RRF`) without requiring superuser PostgreSQL extensions.

#### Scenario: Recall cross-lingual and conceptual memories when zero literal keywords overlap

- **WHEN** `/memory/agent/concurrency.md` records an English technical note about `CAS revision`, `ABA conflict`, and `tombstone` fencing while an unrelated `/memory/agent/ui.md` note mentions UI styling, and an Agent or user queries in Simplified Chinese for how to prevent multiple bots from overwriting the same file simultaneously
- **THEN** hybrid `768d` vector + `GIN` `RRF` retrieval ranks the `concurrency.md` memory entry first with a positive relevance score despite zero shared literal keywords, and deleting or editing `concurrency.md` immediately removes or updates its indexed entries.

#### Scenario: Degrade gracefully to English and CJK lexical retrieval without embeddings

- **WHEN** a workspace has neither an explicit `kind="embedding"` connection nor an auto-reusable Gemini or OpenAI connection (or the embedding endpoint fails transiently), and `/memory/user/troubleshooting.md` contains both English error codes (`198.18.0.107`) and Simplified Chinese phrases (`容器出网代理排障`)
- **THEN** memory writes still commit cleanly with `embedding IS NULL` and `GIN`-indexed English and CJK bigram tokens, and queries for either `198.18.0.107` or `出网代理` return the matching memory entry without failing the Run.

### Requirement: Consolidate durable private preferences on compaction and expose governance endpoints

During compaction in a private `act`-mode thread whose Agent permits file writes without manual write-approval gates, the Worker SHALL non-fatally evaluate authentic user messages against the Decision schema (`noul >= 0.70`, confident `ADD/UPDATE/NOOP`) under Run lease fencing. Authenticated `/api/memory` endpoints and `#memory` UI SHALL share pooled HTTP transports, serialize scope quotas, and guard async Agent switches without cross-Agent overwrites.

#### Scenario: Consolidate high-value preferences on compaction and manage memories via API

- **WHEN** a long private `act`-mode conversation on a write-enabled Agent (including peer/system synthetic messages alongside authentic user preferences with `noul >= 0.70` and small talk with `noul < 0.70`) undergoes compaction against the `google.genai` Decision endpoint, while compaction also runs on a read-only or `sandbox_and_writes`-gated Agent, and a user rapidly switches Agents and runs hybrid searches in `#memory` or `/api/memory`
- **THEN** the write-enabled private compaction sends valid `instructions`/`criteria` Decision payloads over authentic user turns only and persists redacted durable preferences under lease fencing without failing on Decision errors, read-only and `sandbox_and_writes` Agents skip automatic `/memory/user/` writes, and `/api/memory` + `#memory` reuse pooled transports and discard stale async Agent responses without cross-Agent overwrites.
