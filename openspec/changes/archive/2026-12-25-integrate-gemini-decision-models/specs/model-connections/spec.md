# Spec Delta

## MODIFIED Requirements

### Requirement: Classify model connections by chat or image generation purpose

Each model connection revision SHALL persist `kind` (`chat`, `image`, or `decision`, defaulting to `chat`). `kind="chat"` serves conversational roles; `kind="image"` requires `protocol="gemini"`, `default=false`, and `input_media` limited to `[]` or `["image"]`; `kind="decision"` requires `protocol="gemini"` and `input_media=[]`, using `workspace_decision_defaults` when `default=true` without altering `workspace_model_defaults`. Saves and `resolve`/`bind` MUST block role mismatches.

#### Scenario: Create a Gemini image connection and keep it separate from chat defaults

- **WHEN** an administrator creates `Nano Banana Studio` with `kind="image"`, `protocol="gemini"`, `model="gemini-2.5-flash-image"`, `input_media=[]`, pricing rates, and a Fernet-encrypted API key, and later renames it without resending `kind`
- **THEN** `GET /api/models` reports `kind: "image"` and `input_media: []` on both revisions (read-only to ordinary members with zero exposed secrets, while ordinary member mutations fail with HTTP 403), the connection appears only in `image_model_connection` pickers, and conversational primary, fallback, and workspace-default pickers exclude it.

#### Scenario: Reject unsupported image connection protocols or chat-role misbindings

- **WHEN** an administrator submits a `kind="image"` connection with `default=true`, a non-`gemini` protocol, `pdf`/`pdf_text` in `input_media`, or an unknown `kind`, attempts to flip a `chat` connection referenced by workspace defaults or any current or historical Agent version's primary/fallback binding to `image` or `decision` (or flip an `image` connection referenced by any Agent version's `image_model_connection` to `chat` or `decision`), or binds a non-`chat` connection as conversational `model_connection` or `fallback_model_connection`
- **THEN** the API rejects every conflicting request atomically with HTTP 422 without publishing a mismatched revision or Agent version, and runtime `resolve`/`bind` (including legacy threads and post-Router bindings) refuses mismatched connection kinds.

#### Scenario: Configure a workspace-default Gemini decision connection independently of chat defaults

- **WHEN** an administrator creates or updates `Gemini Decision` with `kind="decision"`, `protocol="gemini"`, `model="gemini-decision-2"`, `input_media=[]`, and `default=true` while a `kind="chat"` connection is already set as the workspace chat default
- **THEN** `GET /api/models` marks `is_decision_default: true` on the decision connection and preserves `is_default: true` on the chat connection, conversational and image Agent pickers exclude `kind="decision"`, and non-`gemini` protocols or non-empty `input_media` on `kind="decision"` are rejected with HTTP 422.

## ADDED Requirements

### Requirement: Meter zero-output decision calls with non-fatal fallback

When a workspace has an active default `kind="decision"` connection, Workers SHALL evaluate structured `noul`, `choice`, and `score` questions over the SSRF-pinned model transport, record `stage="decision"` usage with `output=0` tokens and trace spans, and fall back non-fatally to baseline behavior if unconfigured, cooled down, or unreachable.

#### Scenario: Record zero-output decision metering and survive upstream decision outages

- **WHEN** a Run invokes the workspace default `kind="decision"` connection during routing or Turn-0 pre-flight, and on a subsequent Run the decision endpoint returns HTTP 503 or times out
- **THEN** the first Run records `model_calls` (`output = 0`, `price_revision` pinned to the decision revision) and a `stage="decision"` trace span without leaking credentials, and the second Run falls back cleanly to standard generative routing and execution without failing the user's task.
