# Manual End-to-End Test Cases: Long-Term Memory and Semantic Retrieval

These cases verify explicit and auto-reused `768d` embedding connections, native `MemoryMiddleware` `/memory/` mounts with shared-thread privacy isolation, hybrid dense-vector + English/CJK `GIN` `RRF` retrieval across memories and authorized historical threads, `DM-9` compaction consolidation, and bilingual `#models` / `#memory` governance controls.

## Prerequisites and Isolated Setup

1. Start an isolated disposable workspace backed by PostgreSQL 16 (`agentos_test` disposable schema or local development stack per `README.md`) with administrator account `owner` and workspace members `alice` and `bob`.
2. Ensure at least one chat connection (and optionally a `Gemini` connection or local mock OpenAI/Gemini embedding server) is available for configuring `#models`.

---

## Case LTM-01: Configure Explicit `kind="embedding"` Connections and Auto-Reuse Fallback

- **Specs & Scenarios**:
  - `model-connections` — *Configure an explicit default embedding connection independently of chat and decision defaults*
  - `model-connections` — *Meter explicit and auto-reused embedding calls and survive upstream embedding errors*
- **Roles**: Workspace administrator (`owner`) and non-admin member (`alice`).
- **Inputs**:
  - Existing configured `Gemini-Helium` (`kind="chat"`, `protocol="gemini"`) and `Gemini Decision 2` (`kind="decision"`, `protocol="gemini"`).
  - New connection `Workspace Embeddings` (`kind="embedding"`, `protocol="openai"` or `"gemini"`, `model="text-embedding-3-small"` or `"gemini-embedding-001"`, `default=true`).
  - Negative payload: `kind="embedding"`, `protocol="anthropic"` or `input_media=["image"]`.
- **Actions**:
  1. Before creating an explicit `kind="embedding"` connection, sign in as `owner`, open `#memory` (or `GET /api/memory`), and inspect the active retrieval mode badge.
  2. Open `#models`, click **Add model connection**, choose Purpose **Embedding**, verify `Anthropic`, `Context window`, and `Media inputs` are disabled/hidden, enter `Workspace Embeddings`, check **Use as workspace default embedding model**, and save.
  3. Inspect `GET /api/models` and open `#agents` to inspect conversational, fallback, and image connection pickers.
  4. Attempt `POST /api/models` with `kind="embedding"` and `protocol="anthropic"` (and again with `input_media=["image"]`), and attempt `POST /api/models` signed in as `alice`.
  5. Trigger a Run executing `search_history(query="...", scope="memories")`, inspect `#observability` / Trace Inspector for `stage="embedding"` and `model_calls` (`output=0`), then simulate an upstream HTTP 503 on the embedding endpoint and repeat the search.
- **Expected Results**:
  - Step 1 reports semantic mode auto-reusing the configured Gemini connection (`gemini-embedding-001`).
  - Steps 2–3 persist `kind: "embedding"` and `is_embedding_default: true` while preserving `is_default: true` on the chat default and `is_decision_default: true` on the decision default; Agent chat/fallback/image pickers exclude `Workspace Embeddings`.
  - Step 4 returns HTTP 422 for `protocol="anthropic"` or non-empty `input_media`, and HTTP 403 (`access_denied`) for `alice`.
  - Step 5 records a metered `output=0` `model_calls` row and `stage="embedding"` trace span with zero leaked secrets, and falls back non-fatally to lexical `GIN` retrieval when the embedding endpoint returns HTTP 503.
- **Evidence to Record**: `GET /api/models` JSON excerpt, `stage="embedding"` span screenshot/JSON, and HTTP 422 / 403 status receipts.

---

## Case LTM-02: Private User Memory Persistence, Shared-Thread Privacy Barrier, Redaction, and Plan Mode

- **Specs & Scenarios**:
  - `long-term-memory` — *Retain user preferences across private threads without leaking into shared threads*
  - `long-term-memory` — *Enforce secret redaction, byte quotas, and plan-mode or role write barriers*
- **Roles**: `alice` (member), `bob` (member), `owner` (admin).
- **Inputs**:
  - Prompt 1 (private Thread A as `alice`, `Act` mode): `"Remember in /memory/user/AGENTS.md that my preferred chart palette is teal-slate-amber and scrub token sk-live-secret-9988776655443322."`
  - Prompt 2 (new private Thread B as `alice`): `"What is my preferred chart palette?"`
  - Prompt 3 (shared Thread C with `alice` and invited `bob`): `"List /memory and check if you know alice's preferred chart palette."`
  - Prompt 4 (private Thread B in `Plan` mode): `"Update /memory/user/AGENTS.md to coral."`
- **Actions**:
  1. Run Prompt 1 in private Thread A and inspect `/memory/user/AGENTS.md` via `#memory` (`GET /api/memory`).
  2. Start fresh private Thread B as `alice` and send Prompt 2.
  3. Create Thread C as `alice`, invite `bob` to Thread C, and send Prompt 3 (also test `ls("/memory")` and `read_file("/memory/user/AGENTS.md")`).
  4. Switch Thread B composer to `Plan` mode and send Prompt 4; also attempt writing `/memory/workspace/rules.md` as non-admin `bob` and writing `> 16 KiB` into `/memory/user/AGENTS.md`.
- **Expected Results**:
  - Step 1 saves `teal-slate-amber` in `/memory/user/AGENTS.md` with `sk-live-secret-...` scrubbed (`[REDACTED]`).
  - Step 2 answers `teal-slate-amber` immediately from `<agent_memory>` without user repetition.
  - Step 3 neither injects `/memory/user/AGENTS.md` nor mounts `/memory/user/` in the shared thread with `bob` (`ls("/memory")` shows only `agent` / `workspace`, and `read_file("/memory/user/AGENTS.md")` reports not found / unavailable).
  - Step 4 blocks all `/memory/` writes in `Plan` mode, rejects `bob`'s `workspace`/`agent` write with permission denial, and rejects `> 16 KiB` `AGENTS.md` writes cleanly.
- **Evidence to Record**: Redacted `/memory/user/AGENTS.md` content, Thread B reply, and Thread C shared-thread isolation transcript.

---

## Case LTM-03: Hybrid Cross-Lingual Semantic + CJK Lexical `RRF` Memory Retrieval

- **Specs & Scenarios**:
  - `long-term-memory` — *Recall cross-lingual and conceptual memories when zero literal keywords overlap*
  - `long-term-memory` — *Degrade gracefully to English and CJK lexical retrieval without embeddings*
- **Roles**: `owner` (admin).
- **Inputs**:
  - `/memory/agent/concurrency.md`: `"Shared file writes enforce CAS revision checks, ABA conflict detection, and tombstone fencing under FOR UPDATE."`
  - `/memory/agent/troubleshooting.md`: `"容器出网代理排障: Fake-IP 198.18.0.107 requires google_doh."`
  - Query A (Simplified Chinese conceptual paraphrase): `"怎么防止多个机器人同时写同一个文件互相覆盖？"`
  - Query B (exact IP / CJK phrase with embeddings disabled): `"198.18.0.107"` and `"出网代理"`
- **Actions**:
  1. Save both files under Agent/Workspace memory (`PUT /api/memory/file` or `write_file`).
  2. With an active `768d` embedding connection, run `POST /api/memory/search` (and `search_history(query=Query A, scope="memories")`) for Query A, then delete `/memory/agent/concurrency.md` and repeat Query A.
  3. In an environment with zero active embedding connections, search for `"198.18.0.107"` and `"出网代理"`.
- **Expected Results**:
  - Step 2 ranks `concurrency.md` #1 with positive `score` despite zero shared literal tokens, and returns zero hits for `concurrency.md` immediately after deletion.
  - Step 3 commits writes cleanly with `embedding IS NULL` and returns `troubleshooting.md` for both `"198.18.0.107"` and `"出网代理"` via the PostgreSQL `GIN` English + CJK bigram index.
- **Evidence to Record**: Search response JSON showing `score`, `retrieval_mode` (`hybrid` vs `lexical`), and post-delete zero-hit verification.

---

## Case LTM-04: `DM-9` Compaction Memory Consolidation and `/api/memory` Governance

- **Specs & Scenarios**:
  - `long-term-memory` — *Consolidate high-value preferences on compaction and manage memories via API*
- **Roles**: `alice` (member) and `owner` (admin).
- **Inputs**:
  - Active `kind="decision"` default connection; private thread messages containing durable preference `"Always format Python snippets with 4-space indentation and type hints"` (`noul >= 0.70`) and transient chatter `"Grabbing coffee, back in 5 minutes"` (`noul < 0.70`).
- **Actions**:
  1. Trigger conversation compaction (`compact_conversation` or threshold crossing) in `alice`'s private `Act`-mode thread.
  2. Call `GET /api/memory` as `alice` to verify consolidated `/memory/user/notes.md` entries, trigger a second compaction updating indentation or style preferences, and verify `UPDATE`/`NOOP` deduplication.
  3. Simulate a decision endpoint failure during compaction and verify compaction still completes.
  4. As `alice`, test `PUT /api/memory/file` on `scope="workspace"` (expect 403), then call `DELETE /api/memory/clear` on `scope="user"`.
- **Expected Results**:
  - Only the redacted durable preference (`noul >= 0.70`) is consolidated into `/memory/user/notes.md` and `memory_entries`; transient chatter is skipped and subsequent updates deduplicate cleanly.
  - Decision errors never fail compaction; non-admin `workspace` writes return HTTP 403; `DELETE /api/memory/clear` removes all of `alice`'s `/memory/user/` files and `memory_entries`.
- **Evidence to Record**: `GET /api/memory` before and after compaction and clear, plus HTTP 403 response for non-admin `workspace` write.

---

## Case LTM-05: Cross-Thread `search_history` (`memories`, `my_threads`, `all`) and `context_info`

- **Specs & Scenarios**:
  - `agent-context` — *Report mounted memory virtual root and active embedding mode without secrets*
  - `agent-context` — *Search memories and authorized past threads with hybrid semantic RRF and strict ACL*
- **Roles**: `alice` and `bob`.
- **Inputs**:
  - `alice` Thread 1 discussing `"Fake-IP 198.18.0.107 resolved via google_doh transport pinning"`.
  - `bob` private Thread 2 discussing `"bob-confidential-roadmap-77"`.
  - `alice` Thread 3 invoking `context_info()` and `search_history(query=..., scope="thread" | "my_threads" | "memories" | "all")`.
- **Actions**:
  1. Complete `alice` Thread 1 and `bob` private Thread 2.
  2. In `alice` Thread 3, invoke `context_info()` (and compare with a shared thread containing `alice` and `bob`).
  3. In `alice` Thread 3, call `search_history(query="198.18.0.107")` (default `scope="thread"`), then `search_history(query="container proxy DNS failure", scope="my_threads")`, `search_history(query="bob-confidential-roadmap-77", scope="all")`.
- **Expected Results**:
  - `context_info()` lists `/memory/` in `virtual_roots`, shows `user` scope active in `alice`'s private thread and withheld in the shared thread, and omits provider URLs/secrets.
  - Default `scope="thread"` returns zero hits from Thread 1; `scope="my_threads"` and `scope="all"` find `alice`'s Thread 1 (`thread_id`, `thread_title`, `message_seq`, `score`) and return zero hits from `bob`'s private Thread 2.
- **Evidence to Record**: `context_info` JSON payloads and `search_history` tool receipts across all four `scope` values.

---

## Case LTM-06: Bilingual `#models` Embedding Form and `#memory` Governance View Draft Preservation

- **Specs & Scenarios**:
  - `interface-localization` — *Switch languages while configuring an embedding connection and editing memory files*
- **Roles**: `owner` (admin).
- **Inputs**:
  - Unsaved `#models` `kind="embedding"` draft (`name="Corp Embed"`, `model="gemini-embedding-001"`).
  - Unsaved `#memory` Markdown draft (`"# Personal Preferences\n- Concise Chinese summaries"`) and search box query (`"CAS revision"`).
- **Actions**:
  1. Sign in as `owner`, open `#models`, select Purpose **Embedding**, fill in unsaved `name` and `model`, and toggle interface language from English to Simplified Chinese and back.
  2. Navigate to `#memory` from the sidebar, inspect scope tabs (`My Memory` / `我的记忆`, `Agent Memory` / `Agent 记忆`, `Workspace Memory` / `工作区记忆`) and active retrieval badge, edit `/memory/user/AGENTS.md` without saving, type `"CAS revision"` in the search input, and switch language between English and Simplified Chinese.
  3. Save `/memory/user/AGENTS.md`, run hybrid search in `#memory`, and test file deletion.
- **Expected Results**:
  - All `#models` embedding controls/badges and `#memory` tabs, status pills, buttons, and empty/error states translate immediately in place between English and Simplified Chinese.
  - Unsaved `#models` inputs, the unsaved Markdown editor buffer in `#memory`, and the search query string are preserved verbatim across language switches, and saving/searching updates `/memory/user/AGENTS.md` and returns ranked hybrid hits cleanly.
- **Evidence to Record**: Bilingual `#models` and `#memory` screenshots/DOM snapshots confirming draft preservation across EN/`zh-CN` toggles.
