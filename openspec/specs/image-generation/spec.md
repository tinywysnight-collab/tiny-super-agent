# image-generation Specification

## Purpose

Let authorized Agents synthesize raster images from text prompts and iteratively edit thread attachments or caller-owned generated images through a built-in Gemini image model connection without passing raw image bytes through chat-model text context.

## Requirements

### Requirement: Generate and iteratively edit thread images with Gemini

An Agent version with `image_model_connection` SHALL expose `generate_image(prompt, source_images=None, aspect_ratio=None, size=None)` (`aspect_ratio` in `1:1`, `16:9`, `9:16`, `4:3`, `3:4`, `3:2`, `2:3`; `size` in `1K`, `2K`) to the main Agent and `general-purpose` helper, sending ordered `inlineData` parts before `prompt` with `responseModalities=["TEXT","IMAGE"]`, enforcing pinned `image_gen` `"image"` `input_media`, and isolating producer ownership (`runs.agent_id`).

#### Scenario: Generate a new image from a text prompt and inspect or export it

- **WHEN** a member asks an image-enabled Agent (whose primary chat model enables `image` input) to create a `16:9` cover illustration, and the Agent calls `generate_image(prompt="Clean architectural skyline at dawn", aspect_ratio="16:9", size="2K")`, reads `{generated_root}/main/<id>.png` via `read_file`, and calls `export_file("{generated_root}/main/<id>.png")`
- **THEN** the Worker sends `POST .../v1beta/models/<model>:generateContent` with `x-goog-api-key` header, `responseModalities: ["TEXT", "IMAGE"]`, and `imageConfig: {"aspectRatio": "16:9", "imageSize": "2K"}` (stripping only `imageSize` on an explicit `imageSize` HTTP 400 while preserving `responseModalities`, `aspectRatio`, and `contents`), stores `{generated_root}/main/<id>.png`, returns `visual_check_available: true` without base64, hydrates native pixels on `read_file`, and exports an immutable snapshot.

#### Scenario: Edit an uploaded attachment and refine the generated image across turns

- **WHEN** a member attaches `product.png` (`{attachments_root}/<att_id>/source.png`) to an Agent whose primary chat connection and pinned `image_gen` revision both include `"image"` in `input_media`, and the Agent calls `generate_image` first with `source_images=["{attachments_root}/<att_id>/source.png"]` (producing `{generated_root}/main/<gen_1>.png`) and next with two ordered references `source_images=["{attachments_root}/<att_id>/source.png", "{generated_root}/main/<gen_1>.png"]` (producing `{generated_root}/main/<gen_2>.png`)
- **THEN** each `generate_image` call reads the exact authorized source bytes from PostgreSQL and forwards their `inlineData` parts in exact caller list order followed by the `prompt` text part without modifying earlier files, and all generated files remain independently readable by that Agent across turns and Worker restarts.

#### Scenario: Reject unauthorized, non-image, or malformed source_images before upstream dispatch

- **WHEN** a model call passes an empty or `>4000`-character `prompt`, more than four `source_images`, an `aspect_ratio` outside the seven permitted ratios or `size` outside `1K`/`2K`, a path traversal or foreign-thread file ID, an exported snapshot ID, an unattributed `run IS NULL` generated row, or a PDF/text attachment path in `source_images`
- **THEN** `generate_image` rejects the call with a safe recoverable validation error, sends zero upstream HTTP requests to Gemini, consumes zero `max_image_calls` slots or `run_model_requests`, and writes no `thread_files` row.

#### Scenario: Enforce outbound media permission on the pinned image connection and isolate multi-Agent generated files

- **WHEN** an Agent's pinned `stage="image_gen"` revision has `input_media = []` (even if edited mid-run) and attempts `generate_image` with `source_images` versus text-only, or two participating Agents (and `general-purpose`) generate images across single-to-multi-Agent additions and post-removal return to single-Agent mode
- **THEN** `source_images` on `input_media = []` fails pre-dispatch with `image_input_not_enabled` (`0` requests, `0` slot charge) while text-only succeeds; parent and `general-purpose` share `{generated_root}/{main_gen_scope}/` (`export_file` main-only); and each Agent retains read, `source_images`, and export access to both its own historical `main-<own_id>` and `main` files (`runs.agent_id`) even after roster removal returns `main_gen_scope` to `main`, while peer and `run IS NULL` rows fail closed (`0` requests).

#### Scenario: Allow text-only primary models to generate and export images with a disclosed visual-check notice

- **WHEN** an Agent uses a text-only primary chat connection (`input_media = []`) with a valid `image_model_connection`, or a multimodal primary chat connection either encounters an explicit image-modality HTTP 400 (`media_rejected` one-shot text-only recovery) or fails over after `read_file` toward an incompatible text-only `fallback_model_connection`
- **THEN** the text-only primary Agent generates and exports images cleanly with `visual_check_available: false`; one-shot `media_rejected` text-only recovery on the primary chat connection discloses that pixel inspection was unavailable rather than claiming visual review; and failover with trailing hydrated image refs toward a text-only `fallback_model_connection` makes zero fallback requests and fails closed with `media_fallback_incompatible`.

### Requirement: Meter, bound, and deduplicate image generation calls

Each image-enabled Run SHALL pin `run_model_bindings(stage='image_gen')`, reserve `RunBudget` (`settle` matching `dispatched`/`retain_estimate`) before charging durable `runs.image_calls_reserved` (`<= max_image_calls`), normalize usage via `extract_usage({"usage": usage_metadata}, "gemini")`, scope cooldowns via `model_recovery` (`binding_scope`/`blocked`/`open_cooldown`), and commit artifacts with `runs.active_checkpoint_ref` under pre-commit lease fencing.

#### Scenario: Meter Gemini image generation tokens and enforce the per-run image call cap

- **WHEN** an Agent configured with a priced Gemini `image_model_connection` and `max_image_calls=2` executes image calls covering `cachedContentTokenCount`, `thoughtsTokenCount`, omitted output counts, a targeted `imageSize` HTTP 400 retry (rechecking lease, cooldown, and `RunBudget` vs zero retries on generic 400s), an unsent reservation, and concurrent parent/`general-purpose` calls competing for the final slot
- **THEN** `extract_usage({"usage": usage_metadata}, "gemini")` and `metering.py` record exact input, cached, thought-inclusive output, `NULL`-vs-`0` flags, physical `run_model_requests` (`2` requests and `1` logical `image_calls_reserved` slot on `imageSize` retry; `1` request on generic 400; `0` slots/requests when unsent or `RunBudget`-rejected pre-send), and exact USD estimates under the `image_gen` revision, while excess calls return recoverable `image_call_limit_reached` (`0` HTTP requests) so earlier images remain exportable.

#### Scenario: Deduplicate replayed image generation calls across Worker failover and fence expired leases

- **WHEN** Worker A crashes after the atomic commit transaction (`thread_files`, `model_calls`, `tool_effects`, `tool_calls`, `runs.active_checkpoint_ref`) and before LangGraph persists the `ToolMessage`, or Worker A loses its lease while holding DB commit locks or while Gemini is in flight before Worker B claims a new lease and completes generation
- **THEN** Worker B resumes from `runs.active_checkpoint_ref`, re-enters `generate_image` for the uncommitted `ToolMessage`, and returns the committed `tool_effects` receipt with zero duplicate Gemini HTTP calls and zero extra `image_calls_reserved` or `model_calls` charges; mid-lock expiry rolls back completely with zero committed rows; and Worker A's late post-takeover response commits zero additional `thread_files`, `tool_effects`, or `model_calls` rows beyond Worker B's single committed result.

#### Scenario: Respect quota cooldowns and sanitize upstream safety or transport failures

- **WHEN** the bound Gemini `image_model_connection` returns HTTP 200 `IMAGE_SAFETY` with `usageMetadata`, HTTP 200 corrupt/MIME-mismatched image bytes with `usageMetadata`, a per-minute `429` (`RESOURCE_EXHAUSTED` classified as `rate_limit`), or a daily/billing `429` (`RESOURCE_EXHAUSTED` classified as `quota`), followed by a sibling-Worker call during active cooldown
- **THEN** both `IMAGE_SAFETY` and corrupt-image responses record their billed `model_calls` tokens under the `image_gen` revision while writing zero `thread_files` or `tool_effects` rows and returning sanitized recoverable errors (`image_safety_blocked` / `invalid_generated_image`) without raw bytes or secrets; per-minute `429` returns `image_model_rate_limited` with zero `model_cooldowns` rows; quota `429` cools only that `image_gen` scope via `open_cooldown`; and sibling `blocked` checks skip cooled revisions pre-dispatch (`0` requests, `0` slot charge).

### Requirement: Guide visual self-check and sandbox division with a standard image-gen Skill

The repository SHALL include a publishable `examples/image-gen/` Workspace Skill archive (`SKILL.md`) documenting when to use code/sandbox generation (icons, SVG badges, diagrams, data charts) versus `generate_image` (photographic scenes, illustrations, cover art, semantic edits of reference images), how to structure multi-turn `source_images` edits, how to verify `read_file` hydration honestly, and how to deliver final assets with `export_file`.

#### Scenario: Publish and follow the standard image-gen Skill workflow

- **WHEN** a workspace administrator previews and publishes a ZIP built from `examples/image-gen/`, pins it on an image-enabled Agent, and a member asks the Agent to revise an attached banner image and deliver the checked result
- **THEN** the Skill previews and publishes cleanly as an immutable release, the Agent reads `/skills/main/image-gen/SKILL.md` on demand, generates and visually checks the edited image via `read_file` before calling `export_file`, and pinning the Skill alone never grants `generate_image` to an Agent version lacking `image_model_connection`.

### Requirement: Deduplicate subagent image calls across crash takeover and validate model paths

When the built-in helper invokes `generate_image` across a Worker crash takeover before the parent task checkpoint advances, the Worker SHALL anchor replay deduplication to the parent delegation call and sequential helper ordinal, verify the request digest before replaying settled outputs, and reject model identifiers containing path separators, reserved URL characters, or whitespace before constructing upstream request paths.

#### Scenario: Replay a committed helper image generation call after Worker crash takeover

- **WHEN** Worker A commits a helper `generate_image` result to PostgreSQL and loses its lease before the parent delegation tool completes, and Worker B re-runs the uncheckpointed helper with a newly minted child tool call ID and identical image arguments
- **THEN** Worker B matches the parent-anchored helper ordinal, verifies the stored request digest, replays the committed generated image receipt with zero duplicate upstream Gemini requests or extra slot charges, and rejects a conflicting digest at the same ordinal without dispatching an upstream call.

#### Scenario: Reject unsafe model identifiers before constructing Gemini request URLs

- **WHEN** an image generation binding references a model identifier containing `/`, `?`, `#`, `:`, `..`, percent-encoding, or control characters
- **THEN** the Worker refuses the call before sending any HTTP request or charging an image slot and records a sanitized validation error.

### Requirement: Dispatch Gemini image requests through structured SDK payloads

The Worker SHALL invoke Gemini image generation and editing using structured request and response models over the workspace's pinned HTTP transport, preserving ordered reference images, targeted `imageSize` downgrade retry on explicit field rejections, safety-block billing receipts, and per-run slot accounting.

#### Scenario: Generate and retry an image request without hand-assembled wire JSON

- **WHEN** an image-enabled Agent calls `generate_image` with reference images, `aspect_ratio`, and `size="2K"` against an endpoint that rejects `imageSize` on the first attempt and returns an inline PNG with usage metadata on the second attempt
- **THEN** the Worker dispatches the typed request over the pinned transport, strips only `imageSize` for the single retry, records exact usage and `run_model_requests` (`2` physical requests, `1` logical slot), and commits the validated image to the thread virtual filesystem.
