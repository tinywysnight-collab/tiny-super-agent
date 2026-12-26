# Design

## Context

See `proposal.md` for motivation and `specs/` for behavioral requirements. Post-Revision-23 auditing across runtime concurrency, multi-tenant privacy, Decision SDK schemas, and wheel-reinvention identified 5 High security/privacy gaps, 5 High runtime/consistency bugs, and Medium/Low polish items across `memory.py`, `decision_model.py`, `context_tools.py`, `apply_patch_tool.py`, `deep_execution.py`, `deep_graph.py`, `deep_model.py`, `store_auth_agents.py`, `image_generation.py`, `api.py`, `workspace.js`, and `_helpers.tpl`.

## Goals / Non-Goals

**Goals:**
- Close every cross-user and private-to-shared thread memory/history privacy leak (`search_history` shared/Channel intersection, `<agent_memory>` trace scrubbing, dynamic `/memory/user/` revocation + checkpoint masking on `Store.invite`, `effective_task_members` / `delegation_links`, canonical `is_workspace_admin`, and private-only Agent `/memory/workspace/` & `/memory/agent/` writes).
- Scrub secrets before sending thread messages to external embedding endpoints or storing in `message_search_index`, block gzip decompression bombs on `_DecisionSdkTransport`, and share/close `_ModelRoutingTransport` pools properly.
- Fix `DM-9` `google.genai` Decision SDK `instructions`/`criteria` schema (verified end-to-end without outer function mocks), enforce Run lease fencing, `pg_advisory_xact_lock`, and all-or-nothing atomicity on `/memory/` writes and `apply_patch`, fix `generate_image` `tasks -> runs` lock ordering, delegate OpenAI `/embeddings` to `openai.AsyncOpenAI`, and eliminate `#memory` frontend races.

**Non-Goals:**
- Introducing new third-party dependencies in `pyproject.toml` or altering `worker.webDnsMode` Worker-only Helm rendering invariants (`openspec/specs/kubernetes-deployment/spec.md`).
- Building the offline `pass^k` evaluation harness and `agent_rollouts` canary table (tracked as a separate dedicated feature change).

## Decisions

1. **Intersection-Based Cross-Thread Search & Private-to-Shared Transition Barrier**
   - *Decision*:
     - `is_private_single_user_thread(db, ws, task_id, user_id)` queries `effective_task_members` and `channel_threads` (including `delegation_links` parent tasks).
     - In `search_accessible_threads_hybrid`, when `current_task_id` is a Channel thread, cross-thread search returns `[]` (or restricts `scope="all"` to `current_task_id` + non-user memories). When `current_task_id` is a shared multi-member thread (or `author != initiating_user`), candidate tasks are filtered in SQL before `ORDER BY t.created DESC LIMIT 500` to tasks accessible to **every** required principal (`{initiating_user, author} | effective_task_members(current_task_id)`), ensuring private 1-on-1 threads of any single participant are never surfaced in a shared conversation.
     - Every `MemoryMountBackend` `/memory/user/` access and `search_history` call dynamically re-verifies `is_private_single_user_thread` against PostgreSQL (closing mid-run `Store.invite` TOCTOU without breaking active/waiting thread invitations). `_AgentOSMemoryMiddleware.modify_request` filters `memory_contents` strictly to active `self.sources` (even on `Command(resume=...)` or `rerun_from_checkpoint`) and masks any historical checkpoint `ToolMessage`s from prior `/memory/user/` reads whenever `allow_user_memory` is `False`. Simultaneously, `ModelTelemetryMiddleware` strips `<agent_memory>...</agent_memory>` and `<memory_guidelines>...</memory_guidelines>` from `SystemMessage` blocks persisted into `trace_payloads.input_delta`.
   - *Alternatives considered*: Rejecting `Store.invite` with HTTP 409 on active/waiting threads or deleting checkpoints on invite. Rejected because existing collaboration flows invite teammates to active or `ask_user`-waiting threads and resume from the pending checkpoint.

2. **Uncompressed Bounded Auxiliary Transport & Native `openai.AsyncOpenAI` Embeddings**
   - *Decision*: In `_DecisionSdkTransport.handle_async_request`, force `request.headers["accept-encoding"] = "identity"` and immediately `await response.aclose()` + raise `ValueError("compressed_response_not_permitted")` if `Content-Encoding` is present and not `"identity"`. Delegate `protocol == "openai"` embeddings in `memory.py` to `openai.AsyncOpenAI(..., http_client=sdk_http, max_retries=0).embeddings.create(...)` (falling back once without `dimensions` on HTTP 400/422), attach a lifespan-managed `httpx.AsyncClient(trust_env=False)` to `app.state.aux_http` in `api.py`, and ensure `embed_texts` closes `base_transport` whenever `http=None`.
   - *Alternatives considered*: Streaming incremental gzip decompression inside `_DecisionSdkTransport`. Unnecessary overhead for `< 256 KiB` / `< 2 MiB` JSON control responses where `Accept-Encoding: identity` ensures exact 1:1 wire-to-memory byte accounting.

3. **Lease-Fenced, Advisory-Locked, Atomic `/memory/` & `apply_patch` Persistence**
   - *Decision*:
     - Every `/memory/` write/delete/clear transaction follows canonical lock order: if `run is not None`, `store._lock_and_check_lease(db, run)` (`tasks FOR UPDATE` -> `runs FOR UPDATE`) -> `pg_advisory_xact_lock(hashtext('agentos_memory_scope'), hashtext(pref))` -> `SELECT key, value FROM store WHERE prefix = %s ORDER BY key ASC FOR UPDATE` -> `memory_entries` -> pre-commit `time.time() < lease_until` check. Deleted `/memory/` files remove their `store` row directly (`DELETE FROM store WHERE prefix = %s AND key = %s`) and cap active files per scope at `64`.
     - Add `MemoryMountBackend.aapply_batch(writes, deletes)` (validating net post-patch per-scope quotas after subtracting deleted/moved `src` files and updated files' old sizes, embedding new/updated chunks outside DB locks, and committing all `/memory/` writes + deletes in one fenced transaction; in `apply_patch_tool.py`, validate `/shared/` ops before committing or pass a pre-commit hook so mixed `/memory/` + `/shared/` patches roll back together on any failure).

4. **`DM-9` SDK Schema & Decision Hygiene**
   - *Decision*: Use `NoulQuestion` (`{"type": "noul", "instructions": ...}`) and `ChoiceQuestion` (`{"type": "choice", "instructions": ..., "criteria": {"ADD": ..., "UPDATE": ..., "NOOP": ...}}`) in `consolidate_compacted_memories`, require `op_res.confidence >= 0.65` and `best_overlap >= 2` for `UPDATE`, gate `DM-9` on `{"write_file", "edit_file"} & allowed_system_tools` and `approval_policy != "sandbox_and_writes"`, filter authentic user `HumanMessage`s for `DM-4`/`DM-9`, include `questions` JSON byte length in `decision_model` `est_input`, keep Turn-2+ `pre_unlocked_mcp_wires` frozen to Turn 1 when `checkpoint_ref` exists (`DM-1b`), and Scope `run["pre_selected_skills"]` restoration strictly to `is_continuation` (`DM-8`).

## Risks / Trade-offs

- **[Risk] Masking historical `/memory/user/` `ToolMessage`s in retained checkpoints after `Store.invite` hides raw file reads from earlier private turns** → *Mitigation*: Published messages, `/shared/` files, `/attachments/`, `/generated/` exports, and `/memory/agent|workspace/` remain intact, while masking only private `/memory/user/` `ToolMessage` payloads guarantees zero private user-memory residue reaches shared turns.
- **[Risk] Rejecting non-`identity` `Content-Encoding` if an upstream proxy ignores `Accept-Encoding: identity`** → *Mitigation*: RFC 9110 mandates servers honor `Accept-Encoding: identity` (or omit encoding); if a misconfigured proxy still compresses, both Decision and Embedding callers catch the error and degrade non-fatally.
