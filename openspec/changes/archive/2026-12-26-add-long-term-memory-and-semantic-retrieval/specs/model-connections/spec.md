# Spec Delta

## MODIFIED Requirements

### Requirement: Classify model connections by chat or image generation purpose

Each connection revision SHALL persist `kind` (`chat`, `image`, `decision`, or `embedding`, default `chat`). `chat` serves chat roles; `image` requires `gemini`, `default=false`, and `input_media` in `[]` or `["image"]`; `decision` requires `gemini` and `input_media=[]` (`workspace_decision_defaults`); `embedding` requires `gemini` or `openai` and `input_media=[]` (`workspace_embedding_defaults`). Saves and `resolve`/`bind` MUST block role mismatches.

#### Scenario: Create a Gemini image connection and keep it separate from chat defaults

- **WHEN** an administrator creates `Nano Banana Studio` with `kind="image"`, `protocol="gemini"`, `model="gemini-2.5-flash-image"`, `input_media=[]`, pricing rates, and a Fernet-encrypted API key, and later renames it without resending `kind`
- **THEN** `GET /api/models` reports `kind: "image"` and `input_media: []` on both revisions (read-only to ordinary members with zero exposed secrets, while ordinary member mutations fail with HTTP 403), the connection appears only in `image_model_connection` pickers, and conversational primary, fallback, and workspace-default pickers exclude it.

#### Scenario: Reject unsupported image connection protocols or chat-role misbindings

- **WHEN** an administrator submits a `kind="image"` connection with `default=true`, a non-`gemini` protocol, `pdf`/`pdf_text` in `input_media`, or an unknown `kind`, attempts to flip a `chat` connection referenced by workspace defaults or any current or historical Agent version's primary/fallback binding to `image`, `decision`, or `embedding` (or flip an `image` connection referenced by any Agent version's `image_model_connection` to `chat`, `decision`, or `embedding`), or binds a non-`chat` connection as conversational `model_connection` or `fallback_model_connection`
- **THEN** the API rejects every conflicting request atomically with HTTP 422 without publishing a mismatched revision or Agent version, and runtime `resolve`/`bind` (including legacy threads and post-Router bindings) refuses mismatched connection kinds.

#### Scenario: Configure a workspace-default Gemini decision connection independently of chat defaults

- **WHEN** an administrator creates or updates `Gemini Decision` with `kind="decision"`, `protocol="gemini"`, `model="gemini-decision-2"`, `input_media=[]`, and `default=true` while a `kind="chat"` connection is already set as the workspace chat default
- **THEN** `GET /api/models` marks `is_decision_default: true` on the decision connection and preserves `is_default: true` on the chat connection, conversational and image Agent pickers exclude `kind="decision"`, and non-`gemini` protocols or non-empty `input_media` on `kind="decision"` are rejected with HTTP 422.

#### Scenario: Configure an explicit default embedding connection independently of chat and decision defaults

- **WHEN** an administrator creates or updates `Workspace Embeddings` with `kind="embedding"`, `protocol="gemini"` or `protocol="openai"`, `input_media=[]`, and `default=true` alongside active workspace `chat` and `decision` defaults, or submits `kind="embedding"` with `protocol="anthropic"` or non-empty `input_media`
- **THEN** `GET /api/models` marks `is_embedding_default: true` on the embedding connection while preserving `is_default: true` and `is_decision_default: true` on the chat and decision connections, Agent conversational and image pickers exclude `kind="embedding"`, and `protocol="anthropic"` or non-empty `input_media` on `kind="embedding"` fails with HTTP 422.

## ADDED Requirements

### Requirement: Resolve normalized 768-dimensional embeddings with metered non-fatal fallback

Workers SHALL resolve embeddings from the default `kind="embedding"` connection, or auto-reuse an active configured `gemini` (`gemini-embedding-001`) or official `openai` (`text-embedding-3-small`) connection when none is set, producing L2-normalized `768`-float vectors over the pinned transport within `RunBudget` and quota cooldowns, recording `output=0` `model_calls` and `stage="embedding"` spans on Runs, and falling back non-fatally to lexical retrieval.

#### Scenario: Meter explicit and auto-reused embedding calls and survive upstream embedding errors

- **WHEN** a workspace first has only a configured `gemini` chat or decision connection (no explicit `kind="embedding"` connection), then adds a default `kind="embedding"` connection, and later encounters an HTTP 503, quota `429`, or timeout on the embedding endpoint during a Run's memory or history search
- **THEN** the first search automatically reuses the configured `gemini` credential to produce a normalized `768`-float query vector, the second search switches to the explicit default `kind="embedding"` revision and records `model_calls` (`output = 0`) plus a `stage="embedding"` trace span without exposing secrets, and the failing attempt falls back cleanly to lexical `GIN` retrieval without failing the Run.
