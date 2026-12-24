# Spec Delta

## ADDED Requirements

### Requirement: Classify model connections by chat or image generation purpose

Each model connection revision SHALL persist `kind` (`chat` or `image`, defaulting to `chat`). `kind="chat"` serves conversational roles; `kind="image"` requires `protocol="gemini"`, `default=false`, and `input_media` limited to `[]` or `["image"]`, serving exclusively as `image_model_connection`. Saves and `resolve`/`bind` MUST block role mismatches across all current and historical Agent versions.

#### Scenario: Create a Gemini image connection and keep it separate from chat defaults

- **WHEN** an administrator creates `Nano Banana Studio` with `kind="image"`, `protocol="gemini"`, `model="gemini-2.5-flash-image"`, `input_media=[]`, pricing rates, and a Fernet-encrypted API key, and later renames it without resending `kind`
- **THEN** `GET /api/models` reports `kind: "image"` and `input_media: []` on both revisions (read-only to ordinary members with zero exposed secrets, while ordinary member mutations fail with HTTP 403), the connection appears only in `image_model_connection` pickers, and conversational primary, fallback, and workspace-default pickers exclude it.

#### Scenario: Reject unsupported image connection protocols or chat-role misbindings

- **WHEN** an administrator submits a `kind="image"` connection with `default=true`, a non-`gemini` protocol, `pdf`/`pdf_text` in `input_media`, or an unknown `kind`, attempts to flip a `chat` connection referenced by workspace defaults or any current or historical Agent version's primary/fallback binding to `image` (or flip an `image` connection referenced by any Agent version's `image_model_connection` to `chat`, including concurrent Agent/connection saves), or binds a `kind="image"` connection as conversational `model_connection` or `fallback_model_connection`
- **THEN** the API rejects every conflicting request atomically with HTTP 422 without publishing a mismatched revision or Agent version, and runtime `resolve`/`bind` (including legacy threads and post-Router bindings) refuses mismatched connection kinds rather than routing chat turns to an image model or image calls to a chat model.
