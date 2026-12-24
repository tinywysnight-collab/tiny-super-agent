# Design: Built-in Gemini Image Generation and Multi-Turn Editing

## Context

See [the proposal](proposal.md). This change sequences directly after `add-native-model-protocols`, which introduces `model_connection_revisions.protocol` (`openai`, `anthropic`, `gemini`), `model_stream.extract_usage({"usage": ...}, "gemini")`, `model_recovery` (`classify`, `binding_scope`, `blocked`, `open_cooldown`), and `tests/protocol_stub.py`.

AgentOS already mounts per-task attachments and generated media via `resolve_task_mount_prefixes` (`tasks.attachments_mount_prefix`, `tasks.generated_mount_prefix`), isolates multi-Agent generated scopes under `main_gen_scope` (`main` vs `main-<agent_id>`), hydrates authorized images on `read_file` via `MediaHydrationMiddleware`, and exports thread snapshots in `src/agentos/apply_patch_tool.py` (`build_export_file_tool`). Four gaps remain:
1. External HTTP MCP servers cannot read private thread virtual paths (`{attachments_root}/...`, `{generated_root}/...`) without round-tripping multi-megabyte base64 strings through chat-model tool arguments.
2. `thread_files` (`CHECK (size_bytes <= 5242880)`), `validate_file_bytes` (`src/agentos/thread_files.py:121`), and `export_file`'s generated-file branch (`src/agentos/apply_patch_tool.py:771`) enforce a flat `5 MiB` cap that rejects lossless `2K` PNGs (`6–14 MiB`).
3. `GET /api/threads/{thread}/files/{file_id}` always forces `Content-Disposition: attachment` across `role IN ('upload', 'export')`, and `renderThreadExports` in `src/agentos/static/workspace.js` renders plain file rows without inline previews.
4. Model Connections lack a `chat` vs `image` role boundary, outbound reference-image media check on `image_gen` targets, and verifiable producer-ownership continuity when multi-Agent thread rosters grow and shrink across turns.

## Goals / Non-Goals

- Let administrators configure Gemini Nano Banana connections (`kind='image'`) without allowing role mismatches across workspace defaults, new Agent saves, historical Agent versions, or post-Router bindings.
- Expose a dynamic `generate_image` tool for text-to-image synthesis and multi-turn `source_images` editing over authorized thread files with strict outbound `input_media` checks, verifiable producer-scoped `/generated/` isolation across roster transitions, and zero base64 context bloat.
- Support lossless PNG/JPEG generated and exported files up to `15 MiB` while keeping uploads, working text exports, and MCP limits at `5 MiB`.
- Keep logical `max_image_calls` budgets, physical `run_model_requests`, `RunBudget.settle`, `extract_usage` token metering, `model_cooldowns`, and atomic checkpointed `tool_effects` commits accurate across retries and Worker crash takeovers.
- Serve safe inline image previews strictly on `role='export'` PNG/JPEG thread files alongside explicit Downloads in English and Simplified Chinese.
- **Non-Goals**: Non-Gemini image endpoints in v1, streaming raster scanlines, inline preview of `role='upload'` attachments or SVG/PDF/text files, or replacing code-execution sandboxes for icons, diagrams, and charts.

## Decisions

### 1. Connection `kind`, historical version protection, and dynamic tool dispatch

- **`model_connection_revisions.kind` & `input_media` rules**:
  - Add `kind TEXT NOT NULL DEFAULT 'chat' CHECK (kind IN ('chat', 'image'))` to `model_connection_revisions` (registered in `store_bootstrap.py` `required_columns`). Omitting `kind` on `PUT /api/model-connections/{cid}` preserves the prior revision's `kind`.
  - In v1, `kind = 'image'` requires `protocol = 'gemini'`, `default = false`, and `input_media` containing at most `["image"]` (default `[]`; `"pdf"` and `"pdf_text"` return HTTP 422 on `kind = 'image'`).
- **Atomic Bidirectional `kind`-Flip & Concurrent Save Protection**:
  - In `PUT /api/model-connections/{cid}`, after acquiring `SELECT id FROM model_connections WHERE id = %s AND ws = %s FOR UPDATE`:
    - Changing `kind` from `'chat'` to `'image'` MUST check `workspace_model_defaults`, `version_model_connections.connection`, and `version_reasoning_policy.fallback_connection` across **all** current and historical Agent versions in `ws`, rejecting with HTTP 422 (`connection_in_use_for_chat`) if any reference exists.
    - Changing `kind` from `'image'` to `'chat'` MUST check `version_reasoning_policy.image_connection` across **all** current and historical Agent versions in `ws`, rejecting with HTTP 422 (`connection_in_use_for_image`) if any reference exists.
  - In `POST /api/agents` and `PUT /api/agents/{id}`, after locking the target `agents` row (on update), acquire `SELECT id FROM model_connections WHERE id = ANY(%s) AND ws = %s ORDER BY id FOR SHARE` on all referenced connections (`model_connection`, `fallback_model_connection`, `image_model_connection`) inside the same transaction (`agents` → `versions` → `model_connections`) and verify `current_revision.kind` (`'chat'` for primary/fallback; `'image'` with `protocol = 'gemini'` for `image_model_connection`).
- **Agent Version Binding, Exact 22-Tool Catalog, Wheel vs MCP Wire Names, and Unbound Dispatch Prevention**:
  - Add nullable `image_connection TEXT REFERENCES model_connections(id)` and `max_image_calls INTEGER NOT NULL DEFAULT 8 CHECK (max_image_calls >= 1 AND max_image_calls <= 32)` on `version_reasoning_policy` (included in version-equality checks in `store_auth_agents.py`; preserved when omitted on partial updates; cleared via `null` or `""`).
  - Non-null `image_model_connection` requires both `files_read` and `files_write` enabled (`422 image_requires_file_capabilities`).
  - Keep `SYSTEM_TOOL_NAMES` and `SYSTEM_TOOL_DEFINITIONS` strictly at **22** operations (`18` across the five capability groups plus `4` automatic core operations) so `tests/test_general_tools_catalog.py` and `capability_groups` stay untouched.
  - Add `"generate_image"` to `RESERVED_MODEL_NAMES` in `src/agentos/general_tools.py`:
    - A Python **wheel plugin** entry point with logical ID `"generate_image"` hits `tool_id in RESERVED_MODEL_NAMES` in `external_wire_name` and receives deterministic wire alias `agentos_wheel_<sha256[:48]>`.
    - An **MCP tool** whose remote `name` is `"generate_image"` already stores database ID `"mcp_" + uid()` (`src/agentos/mcp_connections.py:701`) and keeps wire name `"mcp_<uid>"` (`external_wire_name("mcp_<uid>") == "mcp_<uid>"`), displaying `remote_name = "generate_image"` only in metadata and receipts. Neither extension type can claim the model wire name `"generate_image"`, and either or both can coexist alongside built-in `generate_image` with distinct wire names and attributable receipts.
    - Because `_check_dispatch` (`src/agentos/deep_graph.py:2086`) permits any tool present in `_allowed_eager` (`cfg.tools`) regardless of `replay_only`, `build_scope_extra_system_tools` MUST **omit** constructing/appending the `generate_image` `BaseTool` to `main_extra_sys` and `gp_extra_sys` whenever the executing version has no bound `image_gen` revision. That keeps `"generate_image"` completely out of `_allowed_eager` in both parent and `general-purpose` child scopes so forged calls fail at `_check_dispatch` (`"Error: generate_image is not a valid tool."`, `0` executions), while `legacy_bare_wires` + `legacy_checkpoint_ai_ids` replay a pre-upgrade wheel `"generate_image"` turn exclusively to that legacy wheel ID.
- **Defense-in-Depth at `resolve()` and `bind()` (`store_submission.py` & `store_execution.py:bind_route`)**:
  - Conversational `model_connections.resolve()` and `bind()` (`agent`, `fallback`, `sub:*`, `sub_fallback:*`, `router`) require `COALESCE(v.kind, 'chat') = 'chat'` (failing closed with `invalid_model_connection_kind` if an explicit binding mismatches).
  - Both initial submission binding (`src/agentos/store_submission.py`) and post-Router route binding (`Store.bind_route` in `src/agentos/store_execution.py`) call `model_connections.bind` to pin `run_model_bindings(run, stage='image_gen', revision, model)` from the executing `(agent_id, version)`'s `image_connection` after verifying `v.kind = 'image' AND v.protocol = 'gemini'`.

### 2. Producer-scoped `/generated/` paths across roster transitions, media gates, and Gemini request contract

- **Tool Signature & Allowed Literals**:
  - `prompt: str` (required, trimmed length `1..4000` characters).
  - `source_images: list[str] | None = None` (optional, `0..4` distinct normalized virtual paths).
  - `aspect_ratio: Literal["1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3"] | None = None` (exact 7-value allowlist).
  - `size: Literal["1K", "2K"] | None = None`.
- **Actual Mount Roots & Verifiable Producer Ownership Across Single <-> Multi-Agent Transitions**:
  - Resolve `attachments_root, generated_root = resolve_task_mount_prefixes(...)` (supporting `/attachments`, `/generated`, and collision-free `/__agentos_attachments_<hash>` / `/__agentos_generated_<hash>` prefixes).
  - Let `effective_agent_id = str(run.get("agent_id") or task["agent_id"])` and `own_agent_scope = f"main-{effective_agent_id}"`. New generated images always write `thread_files(role='generated', run=run['id'], scope=main_gen_scope)` at `{generated_root}/{main_gen_scope}/{file_id}{suffix}` (`main_gen_scope = own_agent_scope` when `len(active_roster) >= 2`, else `"main"`), shared by the main Agent (`execution_scope = "main"`) and its `general-purpose` child (`execution_scope = "sub:general-purpose"`). Only the main Agent receives `export_file`.
  - **Bidirectional historical scope continuity & fail-closed provenance**: Regardless of whether the thread currently has `1` or `>=2` active Agents (for example, after Agent B generated `main-<agent_b>/gen_b1.png` in a 2-Agent thread and Agent A was later removed so `main_gen_scope` returned to `"main"`), the caller's permitted read/reference/export scope directories are **always** `allowed_gen_scopes = {"main", own_agent_scope}` across:
    1. `src/agentos/deep_graph.py` (`configure_agent_scope` `FilesystemPermission` lines 2406–2413 and `_scope_mounts_and_alts` `authorized_mounts` lines 2926–2930);
    2. `src/agentos/apply_patch_tool.py` (`validate_strict_virtual_file_path` line 278 and `build_export_file_tool` line 758);
    3. `src/agentos/thread_files.py` (`ThreadGeneratedBackend` `ls`, `glob`, `read`); and
    4. `src/agentos/image_generation.py` (`source_images` lookup).
  - Every `role = 'generated'` lookup joins `JOIN runs orig_run ON orig_run.id = tf.run JOIN tasks t ON t.id = tf.task` and requires `tf.scope IN ('main', own_agent_scope) AND tf.run IS NOT NULL AND COALESCE(orig_run.agent_id, t.agent_id) = effective_agent_id`. Rows with `tf.run IS NULL` (missing provenance) or produced by any other Agent are **denied by default** (`0` upstream requests).
- **Three Separate Media Gates & Chat Fallback Compatibility**:
  1. **User upload & routing eligibility (`thread_files.check_selection` / Router)**: Governed unchanged by `files_read` and the Agent's effective primary chat connection `input_media`.
  2. **Outbound reference-image authorization on `stage='image_gen'`**: Pure text-to-image (`source_images` omitted or `[]`) sends zero thread bytes and succeeds even when the pinned `image_gen` revision has `input_media = []`. Non-empty `source_images` (`1..4` authorized PNG/JPEG paths) requires `"image" in image_gen_binding["input_media"]`; otherwise `generate_image` fails pre-dispatch with recoverable `image_input_not_enabled` (`0` HTTP requests, `0` consumed image slots). Mid-run admin edits to `input_media` do not alter an active Run's pinned `image_gen` revision.
  3. **Chat `read_file` visual verification vs incompatible fallback vs one-shot `media_rejected` downgrade**:
     - `generate_image` and `context_info` report `visual_check_available = ("read_file" in main_system_tools and "image" in primary_chat_input_media)`.
     - Consistent with `add-native-model-protocols` and `src/agentos/deep_model.py:3229-3234`, if the primary chat connection fails (`503`/timeout/quota) on a post-`read_file` turn carrying hydrated trailing image refs and the configured chat `fallback_model_connection` lacks `"image"` in `input_media`, `MediaHydrationMiddleware` makes **zero** fallback requests and fails closed with `media_fallback_incompatible`.
     - Conversely, if the primary chat connection (`input_media=["image"]`) returns an explicit image-modality HTTP 400/422 rejection (`downgrade == "media"`, `store.trace(..., "media_rejected", ...)`, `turn_state.force_turn_text_only = True` in `src/agentos/deep_model.py:3130-3145`), `MediaHydrationMiddleware` performs its single-shot text-only retry on that primary target with an explicit media-omission notice, and the Agent discloses that pixel verification was unavailable rather than claiming visual inspection.
- **Upstream Gemini `generateContent` Wire Payload**:
  - Send `POST {base_url}/v1beta/models/{model}:generateContent` with header `x-goog-api-key: <decrypted_key>` (or stripped headers when keyless; `follow_redirects=False`; zero URL query secrets).
  - Request JSON body:
    - `"contents": [{"role": "user", "parts": [*inline_image_parts, {"text": trimmed_prompt}]}]`, where `inline_image_parts` preserves the exact caller `source_images` order `[img_0, img_1, ...]` as `{"inlineData": {"mimeType": mime, "data": b64}}` followed last by `{"text": trimmed_prompt}`.
    - `"generationConfig": {"responseModalities": ["TEXT", "IMAGE"], **({"imageConfig": image_cfg} if image_cfg else {})}`, where `image_cfg` sets `"aspectRatio": aspect_ratio` (if provided) and `"imageSize": size` (if provided).

### 3. `RunBudget.settle`, `extract_usage({"usage": ...})`, `model_recovery`, and atomic commit hooks

- **Exact `RunBudget` & `runs.image_calls_reserved` Accounting**:
  - Add `image_calls_reserved INTEGER NOT NULL DEFAULT 0 CHECK (image_calls_reserved >= 0)` on `runs` (stored on `budget_owner = run.get("budget_owner") or run["id"]` and loaded into `RunBudget.from_run`).
  - Construct `image_run_meta = {**run, "model": image_binding["model"], "revision": image_binding["revision"], "connection_id": image_binding["connection_id"], "connection_name": image_binding["connection_name"]}` and `img_scope = model_recovery.binding_scope(image_run_meta, base_url, api_key)` so every trace, request counter, cooldown, and receipt attributes to the `image_gen` connection rather than the chat connection.
  - Pre-dispatch sequence (zero logical slot or request charge on steps 1–4 failure):
    1. Check `tool_effects` across `[run["id"], run["resumed_from_run"], *budget_owner_runs]` for `effect_key = f"generate_image:{execution_scope}:{model_turn}:{call_id}"`; if committed and its `thread_files` row exists, return stored metadata (`0` charges, `0` HTTP requests).
    2. Validate `prompt`, `aspect_ratio` (7 allowed values), `size`, `source_images` (`0..4` caller-authorized PNG/JPEG rows), and `"image" in image_binding["input_media"]` when `source_images` is non-empty.
    3. Check `await asyncio.to_thread(model_recovery.blocked, store, image_run_meta, img_scope, "image_gen")`; if cooled, return recoverable `image_model_cooldown` (`0` logical slot charge, `0` HTTP requests).
    4. Reserve Attempt 1 on `RunBudget`: `reserved_est = budget.reserve(est_tokens)` **before** touching `runs.image_calls_reserved` (so an initial `run_deadline` / `run_turn_limit` / `run_input_budget` failure consumes `0` logical image slots). Next, in one short lease-fenced transaction locking `budget_owner` and `run`, if `image_calls_reserved >= max_image_calls`, call `budget.settle(reserved_est, None, dispatched=False)` and return recoverable `image_call_limit_reached` (`0` HTTP requests); otherwise increment `runs.image_calls_reserved` by `1` and record `Store.trace(image_run_meta, "model_request", {"request_id": req_id_1, "stage": "image_gen", "model": image_run_meta["model"], "estimated_input": reserved_est})` (`run_model_requests` += `1`) immediately as Attempt 1 dispatches (`attempt_dispatched = True`). If cancelled before HTTP dispatch starts, call `budget.settle(reserved_est, None, dispatched=False)` without incrementing `image_calls_reserved` or `run_model_requests`.
  - **`RunBudget.settle` matching `src/agentos/deep_model.py:616`**:
    - Unsent reservation (`attempt_dispatched == False`): `budget.settle(reserved_est, None, dispatched=False, retain_estimate=False)`.
    - Dispatched HTTP failure without usage (HTTP 400/429/500/timeout): record `Store.trace(image_run_meta, "model_attempt_failed", {"request_id": req_id, "stage": "image_gen", "error": code})` and call `budget.settle(reserved_est, None, dispatched=True, retain_estimate=False)`.
    - Dispatched HTTP response with `inp is not None`: `budget.settle(reserved_est, inp, dispatched=True, retain_estimate=False)`.
    - Dispatched HTTP 200 response omitting `promptTokenCount` (`inp is None`): `budget.settle(reserved_est, None, dispatched=True, retain_estimate=True)`.
  - **Targeted `imageSize` HTTP 400 Retry**:
    - Triggered **only** when `size` was non-null and Attempt 1 fails with HTTP 400 explicitly citing `imageSize` / `image_size`. After settling Attempt 1 (`dispatched=True, actual_input=None`), re-verify `store.renew(run)`, `model_recovery.blocked(store, image_run_meta, img_scope, "image_gen")`, and `reserved_est_2 = budget.reserve(est_tokens)` before recording `model_request` (`req_id_2`, `run_model_requests` += `1`) and sending Attempt 2 with `"imageSize"` removed from `imageConfig` while keeping `"responseModalities": ["TEXT", "IMAGE"]`, `"aspectRatio"`, and ordered `contents` unchanged (`1` logical `image_calls_reserved` slot, `2` physical `run_model_requests`, `1` `model_calls` receipt). Generic HTTP 400s perform `0` retries (`1` physical request).
- **Authoritative Usage Envelope & Cooldown Classification**:
  - Extract Gemini usage strictly via `inp, out, cached = model_stream.extract_usage({"usage": usage_metadata}, "gemini")` (wrapping `usage_metadata` in `{"usage": ...}` as required by `src/agentos/model_stream.py:24`), capturing `thoughtsTokenCount + candidatesTokenCount`, `cachedContentTokenCount`, and `NULL`-vs-`0` semantics.
  - On HTTP 200 `IMAGE_SAFETY` / empty-image refusal **or** corrupt/MIME-mismatched returned image bytes: if `usage_metadata` is present, persist the billed `model_calls(id=req_id, price_revision=image_run_meta["revision"], ...)` receipt under `_lock_and_check_lease`, write **zero** `thread_files` or `tool_effects` rows, and return a sanitized recoverable error (`image_safety_blocked` or `invalid_generated_image`) without raw byte dumps or secrets.
  - On HTTP `402`/`429`, call `model_recovery.open_cooldown(store, img_scope, exc, run=image_run_meta)`: confirmed quota exhaustion (`kind == "quota"`) opens a shared `model_cooldowns` row attributed to `image_run_meta` (`image_model_quota_exceeded`), whereas short-window per-minute `429` (`kind == "rate_limit"`) returns `None` from `open_cooldown` (`0` `model_cooldowns` rows) and surfaces recoverable `image_model_rate_limited`.
- **Atomic Commit Transaction & Test-Only Failover Hooks**:
  - Validate PNG/JPEG bytes off-transaction via `validate_file_bytes(..., max_bytes=MAX_GENERATED_IMAGE_BYTES)` (`15,728,640` B) and capture `active_ref = await get_active_checkpoint_ref()`.
  - Inside one synchronous transaction (`Store._lock_and_check_lease(db, run)` → `tool_effects` recheck → insert `thread_files` + `model_calls` + `tool_effects` + `tool_calls` + `run_events('tool_result')` + update `runs.active_checkpoint_ref` → optional test-only `_before_commit_hook` → pre-commit `time.time() >= lease_until` check raising `_ExpiredRunLeaseError`), commit all five records atomically, followed by optional test-only `_after_commit_hook` (before returning `ToolMessage` to LangGraph) and `_pause_renewal_hook` so post-commit pre-`ToolMessage` crash replay, in-flight lease loss, and mid-lock expiry are deterministically testable against the 120-second lease implementation.

### 4. Role-aware `15 MiB` limits across all export paths and `role='export'`-only inline preview

- **All `5 MiB` vs `15 MiB` Intercept Points**:
  - Database `thread_files` named constraint: `CHECK (size_bytes >= 0 AND ((role = 'upload' AND size_bytes <= 5242880) OR (role IN ('generated', 'export') AND size_bytes <= 15728640)))`.
  - `src/agentos/thread_files.py`: Add `max_bytes: int = MAX_UPLOAD_BYTES` to `validate_file_bytes` (`MAX_UPLOAD_BYTES = 5_242_880`, `MAX_GENERATED_IMAGE_BYTES = 15_728_640`), keeping `POST /api/uploads`, `MAX_IMAGE_PIXELS`, and MCP limits unchanged at `5 MiB`.
  - `src/agentos/apply_patch_tool.py` (`build_export_file_tool`): Update the generated-file branch (`lines 752–783`) to enforce verifiable producer ownership (`tf.run IS NOT NULL AND COALESCE(orig_run.agent_id, t.agent_id) = effective_agent_id` across `{"main", f"main-{effective_agent_id}"}`), allow `MAX_GENERATED_IMAGE_BYTES` (`15 MiB`) for validated `image/png` and `image/jpeg`, and keep `MAX_UPLOAD_BYTES` (`5 MiB`) on all text exports (`lines 799, 830`).
- **Strict `role='export'` Inline Preview, UI, & `examples/image-gen/SKILL.md`**:
  - `GET /api/threads/{thread}/files/{file_id}` queries `role, display_name, mime_type, content` and serves `Content-Disposition: inline` (with `Content-Security-Policy: default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox`, `X-Content-Type-Options: nosniff`, `Cache-Control: private, no-store`) **only** when `disposition == "inline" AND role == "export" AND mime_type in ("image/png", "image/jpeg")`. Raw `role == "upload"` images and non-image exports force `attachment`; `role == "generated"` and unauthorized/revoked/foreign-workspace callers return `404`.
  - Render localized preview/zoom/Download cards in `workspace.js` / `models.js` / `strings.js` and ship `examples/image-gen/SKILL.md`.

## Risks / Trade-offs

- **PostgreSQL `BYTEA` volume**: Bounded by `max_image_calls <= 32` (default `8`), `15 MiB` ceiling, `MAX_IMAGE_PIXELS`, and `ON DELETE CASCADE` on task deletion.
- **Historical version references blocking `kind` flips**: Administrators receive `422` (`connection_in_use_for_chat` / `connection_in_use_for_image`) and create a dedicated `image` connection without breaking historical threads.

## Migration Plan

1. Complete `add-native-model-protocols` first.
2. `Store.initialize_schema()` idempotently adds `model_connection_revisions.kind`, `version_reasoning_policy.image_connection`, `version_reasoning_policy.max_image_calls`, `runs.image_calls_reserved`, and replaces the `thread_files` size `CHECK` constraint online.
3. Existing Agents retain `image_connection IS NULL` and the exact 22-tool `SYSTEM_TOOL_NAMES` catalog until an administrator binds a Gemini `kind='image'` connection on a new Agent version.
