# Proposal: Built-in Gemini Image Generation and Multi-Turn Editing

## Why

Agents can inspect uploaded images and deliver exported files, and code-execution sandboxes handle icons, SVG graphics, and data charts well, but Agents cannot synthesize photographic or illustrative visual assets or perform semantic image-to-image editing on thread files. External HTTP MCP wrappers cannot read private `/attachments/` or `/generated/` virtual files without forcing multi-megabyte base64 strings through chat-model token context, and existing `thread_files` and `export_file` checks enforce a uniform `5 MiB` byte cap with attachment-only downloads that block lossless `2K` PNG delivery and inline thread previews.

## What Changes

- **Reuse workspace Model Connections for Gemini Nano Banana image models with atomic kind protection**:
  - Build on `add-native-model-protocols` by adding connection `kind` (`chat` or `image`, defaulting to `chat`) on `model_connection_revisions`, restricting `kind="image"` to `protocol="gemini"` and `input_media` to `[]` or `["image"]` in v1.
  - Prevent switching a connection's `kind` across `chat` and `image` whenever it is the workspace default or referenced by any current or historical Agent version in the opposite role (under `model_connections` row locking paired with `FOR SHARE` checks during Agent saves and role verification at `resolve`/`bind`).
  - Allow administrators to bind an optional `image_model_connection` and `max_image_calls` (`1..32`, default `8`) on an Agent version (requiring `files_read` and `files_write`), pinning an immutable `stage="image_gen"` revision in `run_model_bindings` for each bound Run while keeping `SYSTEM_TOOL_NAMES` at 22 operations and reserving `generate_image` in `RESERVED_MODEL_NAMES`.
- **Provide one built-in `generate_image` system tool for text-to-image and multi-turn editing**:
  - Expose `generate_image(prompt, source_images=None, aspect_ratio=None, size=None)` dynamically to image-enabled main Agents and their `general-purpose` helpers.
  - Resolve the task's actual `attachments_root` and `generated_root` plus the Run's effective `main_gen_scope` (`main` in single-Agent runs or `main-<agent_id>` in multi-Agent runs, with producer ownership checked via `runs.agent_id` across roster transitions). Require `"image"` in the pinned `stage="image_gen"` revision's `input_media` before forwarding any `source_images` bytes outbound, release DB sessions before awaiting Gemini `generateContent`, renew the Run lease while awaiting completion, validate returned PNG/JPEG bytes up to `15 MiB` with Pillow, and persist outputs into `thread_files(role='generated')` with zero base64 in LLM history.
- **Unify token metering, durable logical call caps, quota classification, and atomic failover commits**:
  - Normalize Gemini `usageMetadata` through `model_stream.extract_usage(..., "gemini")` (including `thoughtsTokenCount`, `cachedContentTokenCount`, `NULL` vs `0` semantics, and billed refusal receipts), separate durable logical `runs.image_calls_reserved` (`max_image_calls`) from per-attempt `run_model_requests` and `RunBudget` reservations, distinguish confirmed quota exhaustion (`model_cooldowns` on the `image_gen` revision only) from per-minute rate limits via `model_recovery.classify`, and commit `thread_files`, `model_calls`, `tool_effects`, `tool_calls`, and `runs.active_checkpoint_ref` atomically with pre-commit wall-clock lease re-verification.
- **Raise generated/export image limits to `15 MiB`, add export-only inline previews, and ship an `image-gen` Skill**:
  - Raise validated image limits to `15 MiB` across `thread_files` `CHECK` constraints, `validate_file_bytes(..., max_bytes=...)`, and the generated-image branch of `export_file` in `src/agentos/apply_patch_tool.py`, while keeping user uploads, text exports, and MCP limits at `5 MiB`.
  - Serve `?disposition=inline` with `Content-Disposition: inline`, strict `Content-Security-Policy`, `nosniff`, and `private, no-store` exclusively when `role = 'export'` and `mime_type IN ('image/png', 'image/jpeg')` (forcing `attachment` on raw `upload` rows and non-image exports), paired with localized preview/zoom/download cards and a publishable `examples/image-gen/SKILL.md`.

## Capabilities

### New Capabilities

- `image-generation`: Built-in `generate_image` text-to-image and multi-turn `source_images` editing workflow, outbound `input_media` enforcement, producer-scoped `/generated/` ownership, durable `max_image_calls` vs `run_model_requests` accounting, `extract_usage` / `model_recovery` parity, atomic checkpointed `tool_effects` commits, and the standard `image-gen` Workspace Skill.

### Modified Capabilities

- `model-connections`: Distinguish `kind` (`chat` vs `image`, defaulting to `chat`), restrict `kind="image"` to `protocol="gemini"` and `input_media` subset of `["image"]`, atomically block `kind` flips across current or historical Agent version references, and validate role `kind` at `resolve` and `bind`.
- `agent-configuration`: Add optional `image_model_connection` and `max_image_calls` on immutable Agent versions (requiring `files_read` and `files_write`), keep the 22-tool `SYSTEM_TOOL_NAMES` catalog intact (`18` grouped + `4` automatic core), and reserve `generate_image` in `RESERVED_MODEL_NAMES` while preserving `external_wire_name` aliases for external extensions.
- `agent-context`: Report dynamic `generate_image` availability in `tool_search` and report the bound image model, resolved `{generated_root}/{main_gen_scope}/` root, `visual_check_available`, and remaining image-call budget in `context_info`.
- `thread-files`: Allow validated `generated` and `export` PNG/JPEG images up to `15 MiB` (keeping `upload` and text exports at `5 MiB`) and serve authenticated inline previews strictly for `role='export'` PNG and JPEG files.
- `postgresql-storage`: Enforce role-aware `thread_files` byte limits, persist `runs.image_calls_reserved` and `run_model_bindings(stage='image_gen')`, commit generated image artifacts with `runs.active_checkpoint_ref` under pre-commit lease fencing, and keep DB sessions idle during external Gemini HTTP calls.
- `interface-localization`: Localize image connection controls, Agent image-model selectors, export-only inline image previews, zoom/download controls, and image generation error notices in English and Simplified Chinese.

## Impact

- **Database & Configuration**: Additive `kind` on `model_connection_revisions`, `image_connection` and `max_image_calls` on `version_reasoning_policy`, `image_calls_reserved` on `runs`, role-aware `thread_files` size `CHECK` migration in `src/agentos/schema.sql` and `src/agentos/store_bootstrap.py`, and locked role validation in `src/agentos/model_connections.py`, `src/agentos/api.py`, and `src/agentos/store_auth_agents.py`.
- **Worker Runtime & Files**: New `src/agentos/image_generation.py` integrated with `src/agentos/general_tools.py`, `src/agentos/context_tools.py`, `src/agentos/deep_execution.py`, `src/agentos/deep_graph.py`, `src/agentos/deep_model.py`, `src/agentos/apply_patch_tool.py`, and `src/agentos/thread_files.py`.
- **Web UI, Skill Bundle & Tests**: `src/agentos/static/models.js`, `src/agentos/static/workspace.js`, `src/agentos/static/workspace.css`, `src/agentos/static/strings.js`, `examples/image-gen/SKILL.md`, `tests/protocol_stub.py`, `docs/DATABASE.md`, `README.md`, and automated plus manual acceptance suites.
