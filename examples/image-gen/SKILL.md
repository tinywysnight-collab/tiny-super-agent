---
name: image-gen
description: Generate and iteratively refine raster images with Gemini generate_image, verify visual quality honestly with read_file, and publish final deliverables with export_file.
---

# Image Generation and Multi-Turn Visual Editing

Follow this workflow whenever a conversation asks for visual assets, illustrations, banners, photographic compositions, or edits to attached reference images.

## 1. Check capability availability first

- Pinning this Skill provides workflow guidance only and never grants `generate_image` on an Agent version whose `image_model_connection` is unset.
- If uncertain whether image generation is bound or how many calls remain, inspect `context_info` (`image_generation.enabled`, `image_generation.input_media`, `image_generation.visual_check_available`, `image_generation.generated_root`, `image_generation.remaining_image_calls`) or `tool_search`.

## 2. Choose between code/vector authoring and `generate_image`

- **Use virtual text/SVG/code files (`write_file`, `edit_file`, `apply_patch`)** when the deliverable requires exact geometric precision, crisp readable labels, or deterministic structure:
  - Simple UI icons and monochrome badges (`.svg` or documented code snippets)
  - Architecture diagrams, sequence diagrams, wireframes, and flowcharts
  - Exact numeric charts, tables, and data plots
- **Use `generate_image`** when the deliverable is a raster illustration, photographic scene, cover banner, texture, concept artwork, or semantic transformation of existing PNG/JPEG images.

## 3. Structure `generate_image` prompts and `source_images` edits

- Call `generate_image(prompt, source_images=None, aspect_ratio=None, size=None)` with:
  - `prompt`: Clear, concrete description (`1–4000` characters) covering subject, framing, lighting, palette, materials, and any elements to avoid.
  - `aspect_ratio` (optional): One of `"1:1"`, `"16:9"`, `"9:16"`, `"4:3"`, `"3:4"`, `"3:2"`, `"2:3"`. Match the target placement (for example `"16:9"` for landscape covers/banners, `"1:1"` for avatars/cards, `"9:16"` for mobile stories).
  - `size` (optional): `"1K"` (default fast draft) or `"2K"` (high-resolution final asset).
  - `source_images` (optional): `0–4` distinct authorized PNG or JPEG virtual paths from `{attachments_root}/<id>/source.<ext>` or your own `{generated_root}/<scope>/<id>.<ext>` files.
- **Multi-turn and multi-reference ordering**:
  - Confirm the bound image connection enables `"image"` in `input_media` before passing `source_images` (if `generate_image` returns `image_input_not_enabled`, explain that reference-image input is disabled on the bound Gemini image connection or offer a pure text-to-image alternative).
  - Order `source_images` intentionally (for example `["/attachments/<att_id>/source.png", "/generated/main/<draft_id>.png"]`) and refer to each image by position in `prompt` ("Keep the product geometry from the first image while adopting the warm dawn lighting from the second image").
  - Earlier generated files remain immutable; each call writes a new file under the active `{generated_root}/<scope>/` directory.

## 4. Perform honest visual verification via `read_file`

- Never assume an HTTP 200 synthesis call produced a defect-free composition without checking `visual_check_available`:
  1. **When `visual_check_available` is `true`**: Call `read_file` on the generated `{generated_root}/<scope>/<id>.<ext>` path so the runtime hydrates the actual image pixels for your next turn. Check subject accuracy, framing, lighting, and visual artifacts. If a clear defect remains and `remaining_image_calls` permits, run at most 1–2 targeted refinement passes (passing the prior generated path in `source_images` when `"image"` input is enabled on the image connection).
  2. **When a provider rejects hydrated media (`media_rejected`)**: If the primary chat provider rejects the image block format and retries once text-only with a media-omission notice, do **not** claim to have visually inspected the pixels; state clearly that pixel-level visual verification was unavailable on the chat connection while delivering the generated file. (If the primary chat connection fails over after `read_file` toward a text-only fallback connection that lacks `"image"`, the run fails closed with `media_fallback_incompatible` rather than silently dropping visual evidence.)
  3. **When `visual_check_available` is `false`**: Skip `read_file` on raster images, export the generated file directly, and note that the text-only primary chat model could not perform pixel inspection.

## 5. Deliver final images with `export_file`

- Files under `{generated_root}/...` are internal working artifacts (not directly downloadable by thread members).
- Once satisfied with the final generated PNG or JPEG (`<= 15 MiB`), the **main Agent** (never `general-purpose`) MUST call `export_file("<generated_virtual_path>")` so thread members can preview the image inline, zoom in, and download the immutable snapshot.
