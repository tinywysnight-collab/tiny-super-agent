# model-connections Specification

## Purpose

Workspace model connections let several OpenAI-compatible services coexist and give Agent authors a choice of models.

## Requirements

### Requirement: Manage workspace model connections

Administrators SHALL configure named connections (`protocol` in `openai`, `anthropic`, or `gemini` defaulting to `openai`, base URL, model identifier, `context_window`, optional rates, optional server-side credential) and select one workspace default. All members SHALL view the Models page read-only, while mutations require administrator access. Stored credentials MUST remain outside browser responses, logs and usage receipts.

#### Scenario: Configure two services concurrently

- **WHEN** an administrator saves Local Qwen and Hosted GLM with different endpoints and designates Local Qwen as default
- **THEN** both choices are available in the Agent editor and usable without restarting Workers.

#### Scenario: A member opens the configuration

- **WHEN** an ordinary non-administrator member opens the Models page in the web interface or attempts to create or modify a workspace connection through the API
- **THEN** the Models page displays the configured connections read-only (including each connection's `protocol`) without edit forms, add controls, or stored credentials, and direct `POST` or `PUT` mutation requests are rejected with HTTP 403 (`access_denied`).

#### Scenario: Upgrade an environment-configured workspace

- **WHEN** an existing deployment first starts the updated service with its configured endpoint, credential source and model
- **THEN** its inherited default and existing explicit model names remain usable at the original endpoint with `protocol="openai"`, and previously recorded calls retain their identities and usage.

#### Scenario: Configure native OpenAI, Anthropic, and Gemini connections

- **WHEN** an administrator creates `openai`, `anthropic`, and `gemini` connections, renames one omitting `protocol` and `api_key`, edits another connection's `protocol` or `base_url` without a new `api_key` while an existing Run is already bound to its prior revision, and submits an unknown `protocol="bedrock"`
- **THEN** `GET /api/models` reports each connection's `protocol`, omitting `protocol` on rename preserves the prior `protocol` and encrypted key, changing `protocol` or `base_url` without a replacement `api_key` publishes a new revision with `configured=false` (`secret IS NULL`) while the in-flight Run finishes on its pinned prior revision and only subsequent independent turns or reruns bind the new revision, and `"bedrock"` fails with HTTP 422 without publishing a revision.

### Requirement: Encrypt stored model API keys using Fernet

The server MUST encrypt every connection API key with Fernet (AES-128-CBC and HMAC-SHA256) before storing only the Fernet token (`BYTEA`) in PostgreSQL, using a deployment master key shared outside PostgreSQL. Workers MUST decrypt keys only in server-side `provider()` (never in `binding()`), ignore SDK environment keys, disable HTTP redirects, and send keys only in protocol headers (`Authorization: Bearer`, `x-api-key`, or `x-goog-api-key`).

#### Scenario: Use an encrypted credential from a replacement Worker

- **WHEN** an administrator saves provider keys on `openai`, `anthropic`, and `gemini` connections plus a keyless loopback connection while synthetic `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, and `GOOGLE_API_KEY` variables exist in the replacement Worker's process environment (and an upstream endpoint returns a `302` redirect)
- **THEN** `binding()` exposes only non-sensitive metadata (`protocol` without `base_url` or key), the replacement Worker sends only the stored decrypted key in the protocol-specific HTTP header (`Authorization: Bearer`, `x-api-key`, or `x-goog-api-key` with zero URL query secrets), the keyless connection sends zero authentication headers and inherits zero environment keys, HTTP redirects are not followed, and PostgreSQL, logs, and traces exclude plaintext keys and the master key.

#### Scenario: Encryption is unavailable during a save

- **WHEN** an administrator submits a provider key while the API master key is missing or malformed
- **THEN** the save fails without persisting the submitted credential or replacing a previously usable key. The failure response and logs omit both secret values.

### Requirement: Manually price a model connection

Administrators SHALL be able to enter optional nonnegative USD prices per million ordinary input, cached input and output tokens. Saving a connection SHALL require no external pricing lookup. Blank means unknown and zero is a valid price.

#### Scenario: Edit an existing connection

- **WHEN** an administrator edits the connection name without changing rates
- **THEN** the rates remain available when reopening the form, and intentionally clearing a rate removes it from the new revision.

### Requirement: Configure an optional context window on a model connection

Administrators SHALL be able to configure an optional positive integer `context_window` (in tokens) on a workspace model connection, defaulting to 128,000 tokens when omitted. Updating or clearing `context_window` SHALL publish a new connection revision while preserving existing rates and stored credentials, and the Worker SHALL pass the bound revision's effective context window to automatic conversation summarization.

#### Scenario: Save and preserve a connection context window

- **WHEN** an administrator sets `context_window` to `64000` on a connection and later renames that connection without clearing `context_window`
- **THEN** `GET /api/models` reports `context_window: 64000` on both revisions, and active runs bound to that connection configure automatic summarization for a 64,000-token input window.

### Requirement: Share quota-exhaustion cooldowns across Workers and switch to fallback

The Worker SHALL issue exactly one HTTP request per adapter attempt (`max_retries=0`), distinguish account or quota exhaustion (`402` or quota-exhausted `429` across OpenAI, Anthropic, and Gemini) from transient rate-limit, timeout, `5xx`, and Anthropic `529` errors under existing `MAX_ATTEMPTS`, `RETRY_SECONDS`, and `RunBudget` bounds, record shared PostgreSQL quota cooldowns, and fail over to a healthy `fallback_model_connection` across protocols.

#### Scenario: Sibling Workers skip a quota-exhausted connection and use fallback

- **WHEN** Worker 1 receives a confirmed account credit or billing quota exhaustion response (`402`, Anthropic credit-balance `429`, or Gemini billing/daily `RESOURCE_EXHAUSTED` `429`) on primary connection A and records a cooldown, and Worker 2 subsequently executes a turn for an Agent configured with primary A and cross-protocol fallback B
- **THEN** Worker 2 skips calling cooled-down primary A immediately with zero upstream requests to A (logging `model_cooldown`), fails over to fallback B (`model_fallback`) using fallback B's native wire protocol, completes the turn, and prices usage under fallback B's rates.

#### Scenario: Fail fast when quota is exhausted without a fallback connection

- **WHEN** a connection revision is in an active quota cooldown and the executing Agent has no `fallback_model_connection` (or the fallback is also cooled down)
- **THEN** any Worker handling that run fails immediately with the quota reason code without issuing redundant provider retries.

#### Scenario: Retry transient overloads and stream timeouts before cross-protocol fallback

- **WHEN** primary connection A (with SDK internal retries disabled and cross-protocol fallback B configured) encounters fast `503` / Anthropic `529` / short-delay `429` errors, consecutive full 60-second `model_first_data_timeout` timeouts under the 30-second retry window, a short-window `429` carrying `Retry-After: 45`, or post-output stream failures (`model_stream_stalled`, `model_stream_interrupted`), truncations (`length`/`max_tokens`/`MAX_TOKENS`), and safety refusals
- **THEN** fast pre-output errors retry `3` single-request attempts on A, consecutive full 60-second TTFT timeouts stop after `2` attempts on A once the 30-second retry window expires, and `Retry-After: 45` stops after `1` attempt on A—all writing zero `model_cooldowns` rows and failing over cleanly to fallback B—whereas post-output stream failures, `model_output_truncated`, and `model_content_rejected` execute `1` attempt on A and `0` attempts on B.

### Requirement: Declare supported media inputs per model connection revision

Only administrators SHALL set optional `input_media` per connection (`image` for PNG/JPEG, plus exclusive PDF choices Disabled, Extract text only or Send original PDF; both default to disabled). Edits publish revisions, preserve omitted fields, and pin per accepted run. The Worker MUST check the actual target on every attempt—including cross-protocol fallback, summarization and resumed runs—and encode permitted native media blocks in that target's `protocol`.

#### Scenario: Enable image input without enabling PDF

- **WHEN** an administrator enables only `image`, saves an unrelated edit without the field and later adds `pdf` while an image-only run is active
- **THEN** the active run retains image-only support across its remaining turns, the next accepted user message or rerun binds the updated revision, and ordinary members can view but cannot edit the setting.

#### Scenario: Choose upload permissions in Model connections

- **WHEN** an administrator opens Platform, selects Model connections and creates a connection without changing its media settings
- **THEN** image input is unchecked and PDF is Disabled. The two controls are independent. A connection without a media declaration, including an environment-only model, allows neither. Neither model names nor earlier successful requests enable uploads.
- **WHEN** the administrator edits a connection and saves
- **THEN** the list and reopened editor reflect the saved choices. Ordinary members can inspect the choices but cannot change them. Existing `image` and `pdf` flags retain image and original PDF permissions. Missing PDF permission stays Disabled.
- **AND** `pdf_text` authorizes local text only. A request containing both `pdf` and `pdf_text` or an unknown value fails with HTTP 422 without publishing a revision. An empty list disables both inputs.

#### Scenario: Try the original PDF before local extraction

- **WHEN** an administrator selects Send original PDF and the assigned Agent performs an authorized read on a PDF (including a zero-text scanned PDF)
- **THEN** the first eligible request includes the complete original in the bound revision's native wire format (`file` for `openai`, base64 `document` for `anthropic`, or `inline_data` media for `gemini`), even if it has no embedded text, with no extracted duplicate. An accepted request triggers no automatic second request. Transport acceptance alone does not establish that the contents were understood.
- **WHEN** the administrator instead selects Extract text only
- **THEN** only bounded local text or an explicit no-text extraction limitation reaches the model. The original never reaches the provider in this mode. If PDF is Disabled, neither representation may be supplied.

#### Scenario: Avoid incompatible media dispatch

- **WHEN** a text-only connection encounters a media read, a provider rejects its declared format or fallback selects a connection without the required capability
- **THEN** each attempt excludes unsupported binary inputs. Disabled media produce an explicit, file-specific error visible to the member. The platform never infers permission to extract PDF text from a missing flag or silently presents a partial result as complete.
- **AND** an explicit native format rejection shows a delivery error and permits one disclosed text-only recovery for that turn. A PDF permitted for original delivery can supply a local text window or a no-text limitation (for a zero-text scan). A rejected image gets a separate limitation. The rejected binary is never automatically resent on that turn. Ordinary provider errors retain their existing retry and fallback policy.

#### Scenario: Choose the representation for the actual target

- **WHEN** a model reads a PNG and a PDF together and a provider switch changes the target across different protocols (for example, from an `anthropic` primary with `["image", "pdf"]` to a `gemini` fallback with `["image", "pdf_text"]` or an `openai` fallback with `["image", "pdf"]`)
- **THEN** a compatible fallback re-verifies its own `context_window` and `RunBudget` and receives one permitted representation per requested file encoded in the fallback connection's native `protocol`, preserving call order and one receipt per read. A switch can reduce original PDF delivery to text only. It cannot escalate a text-only PDF read to sending the original.
- **AND** a fallback that cannot handle the complete requested set (or whose `context_window` cannot fit the hydrated payload) receives no partial request. The run reports an actionable delivery error if no eligible target remains. A fallback cannot make an unsupported primary eligible for a new upload.

### Requirement: Account for transient PDF text without retaining a copy

The platform SHALL deliver local PDF text only to the model attempt answering the authorized read and account for the actual input representation within the run budget. Diagnostics MUST distinguish reference lookup, native delivery, local text, partial coverage and unavailability without recording the extracted body.

#### Scenario: Protect document content across turns and traces

- **WHEN** a PDF contains a unique marker absent from the question and model output, and the model receives the text and later continues without another read
- **THEN** the marker occurs only in the original file and the intended transient request. It is absent from later unrelated inputs, routing, evaluation, summarization, checkpoints, tool receipts, progress, event exports, traces and logs.
- **AND** diagnostic metadata can establish the actual mode and coverage per attempt. A new explicit read can retrieve another window after a restart.

#### Scenario: Respect the budget for every representation

- **WHEN** a text request includes one or more extracted windows or a fallback changes the representation
- **THEN** the Worker estimates each attempt using its actual text, labels and notices plus any native media cost. It enforces the remaining budget before sending, preserves provider-reported usage against that attempt and avoids counting a PDF twice.
- **AND** insufficient budget cannot trigger an unmetered dispatch, a false success or silent content loss.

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

### Requirement: Rotate master encryption keys and block unapproved internal model endpoints

The platform SHALL accept a comma-separated keyring in `AGENTOS_CREDENTIAL_KEY` across runtime and deployed commands, bind saved model secrets to the `model_connections` encryption context, validate non-allowlisted HTTPS model endpoints against public IPs via cached connection pools honoring the configured Worker DNS backend (`system` or `google_doh`), gate deployed loopback model URLs on `AGENTOS_MODEL_ALLOWED_HOSTS`, and enforce strict Gemini model identifier syntax.

#### Scenario: Decrypt prior credentials after master key rotation and block private HTTPS SSRF

- **WHEN** an operator supplies a comma-separated `NEW_KEY,OLD_KEY` keyring in `AGENTOS_CREDENTIAL_KEY` in deployed mode, saves a new model secret, resolves an external HTTPS model or decision host under `AGENTOS_WEB_DNS_MODE=google_doh` where system DNS returns synthetic `198.18.0.0/15` addresses, or attempts to save or invoke an unallowlisted private `https://` endpoint, an unallowlisted deployed loopback port, or a Gemini model ID containing path traversal characters
- **THEN** deployed `init`, `serve`, and `worker` validation accepts the multi-key ring, historical secrets decrypt under the secondary key while newly saved model secrets encrypt with `model_connections` context binding (rejecting cross-table replay), `google_doh` resolves and pins the real public endpoint IP instead of failing on synthetic host-tunnel addresses, unapproved internal or deployed loopback model URLs and malformed Gemini model IDs are rejected with HTTP 422, and valid requests reuse cached routing transports without leaking sockets.

### Requirement: Guard unsigned thinking continuations, retry malformed tool calls, and count BPE tokens

When extended thinking is requested on a tool-continuation turn whose preceding assistant message lacks a cryptographically signed thinking block, the Worker SHALL automatically omit the thinking parameter for that turn rather than sending an invalid payload, SHALL treat zero-output malformed tool-call finishes as retryable across both streaming and non-streaming modes, and SHALL estimate prompt budgets with byte-pair tokenization rather than raw UTF-8 byte division.

#### Scenario: Continue after an unsigned assistant tool call and retry a zero-output malformed tool call

- **WHEN** an assistant turn invokes a tool while extended thinking is disabled or after cross-protocol failover and the next turn runs with extended thinking enabled, or an upstream Gemini turn terminates with a malformed function call before emitting visible text or valid tool calls
- **THEN** the continuation request omits the thinking block so the provider accepts the tool result without HTTP 400, unsigned thinking blocks are never replayed, zero-output malformed function calls trigger bounded retry or fallback instead of completing with an empty reply, and CJK prompt token estimates stay proportional to actual BPE tokens.

### Requirement: Mark Anthropic prompt-caching breakpoints on stable prefixes

Outgoing Anthropic Messages requests SHALL omit top-level automatic tail cache directives and place ephemeral cache markers only on `tools[-1]`, `system`, and `messages[-2]` (`<= 4` breakpoints), while outgoing OpenAI requests SHALL include a deterministic, PII-free `prompt_cache_key` scoped to the workspace, thread, Agent, and execution stage (stripping it once on explicit HTTP 400/422 parameter rejection).

#### Scenario: Reuse cached tool, system, and conversation prefix tokens across multi-turn tool calls

- **WHEN** an Agent bound to an Anthropic Messages connection executes a multi-turn tool conversation where `deepagents` middleware or message content supplies cache metadata ahead of the current turn's ephemeral tail notice
- **THEN** top-level `payload["cache_control"]` is omitted so mutated `messages[-1]` tail notices are not cache-written every turn, while `{"type": "ephemeral"}` markers remain on `tools[-1]`, `system`, and `messages[-2]` within the four-breakpoint limit.

#### Scenario: Route OpenAI multi-turn requests with a deterministic prompt cache key and strip on gateway rejection

- **WHEN** an Agent bound to an `openai` connection executes multiple turns in the same thread against a standard OpenAI endpoint versus a strict compatible gateway that rejects `prompt_cache_key` with HTTP 400 or 422
- **THEN** every turn in the same thread and scope sends an identical opaque `prompt_cache_key` containing zero user text or credentials, and if the gateway explicitly rejects `prompt_cache_key`, the Worker strips that field once without consuming transient retry attempts and completes the request cleanly.

### Requirement: Meter zero-output decision calls with non-fatal fallback

When a workspace has an active default `kind="decision"` connection, Workers SHALL evaluate structured `noul`, `choice`, and `score` questions over the SSRF-pinned transport within a `256 KiB` body cap and remaining `RunBudget`, clamp non-finite or out-of-range scores and token counts, honor quota cooldowns across Run and polling calls, record `output=0` usage and parented `stage="decision"` spans, and fall back non-fatally without polluting active UI status.

#### Scenario: Record zero-output decision metering and survive upstream decision outages

- **WHEN** a Run invokes the workspace default `kind="decision"` connection during routing or Turn-0 pre-flight, and on subsequent attempts the decision endpoint returns HTTP 503, times out, returns HTTP 429 during Channel polling, or streams an oversized (`> 256 KiB`) or malformed numeric payload
- **THEN** the first Run records `model_calls` (`output = 0`, `price_revision` pinned to the decision revision), settles in-memory `RunBudget`, and writes a parented `stage="decision"` trace span without leaking credentials, while the failing or malformed attempts fall back cleanly to standard generative routing and execution without failing the user's task or sticking the live thread banner on `Model failed`.

#### Scenario: Switch model connection form kinds after clearing hidden context window fields

- **WHEN** an administrator clears `context_window` on `#models` and switches the connection kind to `decision` or `image` before submitting
- **THEN** the hidden `context_window` input is disabled so browser form validation does not block submission, and saving persists the `decision` or `image` connection cleanly.

### Requirement: Resolve normalized 768-dimensional embeddings with metered non-fatal fallback

Workers SHALL resolve embeddings from the default `kind="embedding"` connection, or auto-reuse an active configured `gemini` (`gemini-embedding-001`) or official `openai` (`text-embedding-3-small`) connection when none is set, producing L2-normalized `768`-float vectors over the pinned transport within `RunBudget` and quota cooldowns, recording `output=0` `model_calls` and `stage="embedding"` spans on Runs, and falling back non-fatally to lexical retrieval.

#### Scenario: Meter explicit and auto-reused embedding calls and survive upstream embedding errors

- **WHEN** a workspace first has only a configured `gemini` chat or decision connection (no explicit `kind="embedding"` connection), then adds a default `kind="embedding"` connection, and later encounters an HTTP 503, quota `429`, or timeout on the embedding endpoint during a Run's memory or history search
- **THEN** the first search automatically reuses the configured `gemini` credential to produce a normalized `768`-float query vector, the second search switches to the explicit default `kind="embedding"` revision and records `model_calls` (`output = 0`) plus a `stage="embedding"` trace span without exposing secrets, and the failing attempt falls back cleanly to lexical `GIN` retrieval without failing the Run.
