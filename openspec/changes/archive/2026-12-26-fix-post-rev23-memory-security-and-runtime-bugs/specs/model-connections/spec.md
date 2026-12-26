# Spec Delta

## MODIFIED Requirements

### Requirement: Meter zero-output decision calls with non-fatal fallback

When a workspace has an active default `kind="decision"` connection, Workers SHALL evaluate structured `noul`, `choice`, and `score` questions over the pinned uncompressed transport within a `256 KiB` cap and remaining `RunBudget` (estimating both input and question tokens), preserve Turn-2+ tool prefix caches and skill-hint boundaries, record `output=0` usage and parented `stage="decision"` spans, and fall back non-fatally without polluting UI status.

#### Scenario: Record zero-output decision metering and survive upstream decision outages

- **WHEN** a Run invokes the workspace default `kind="decision"` connection across Turn 1 and Turn 2+ (with MCP tools and bound skills) and later encounters HTTP 503, timeouts, HTTP 429 during Channel polling, oversized (`> 256 KiB`), gzip-compressed, or malformed payloads
- **THEN** valid calls include `questions` payload tokens in `RunBudget` estimates, keep Turn-1 `eager_tools` prefix order stable on Turn 2+, and clear stale Turn-1 skill hints when Turn-2 Decision calls fall back, while compressed, oversized, or failing responses close immediately and fall back cleanly to standard execution without OOM or `Model failed` UI banners.

#### Scenario: Switch model connection form kinds after clearing hidden context window fields

- **WHEN** an administrator clears `context_window` on `#models` or switches a new connection form among `embedding`, `decision`, `image`, and `chat` kinds before submitting
- **THEN** hidden `context_window` inputs are disabled for `decision`, `image`, and `embedding`, stale auto-prefilled non-chat model IDs clear or update appropriately on kind switches, and saving persists the chosen connection cleanly.

### Requirement: Resolve normalized 768-dimensional embeddings with metered non-fatal fallback

Workers and API memory endpoints SHALL resolve embeddings from the default `kind="embedding"` connection or auto-reused official `gemini` (`gemini-embedding-001`) or `openai` (`text-embedding-3-small`) SDK clients, producing L2-normalized `768`-float vectors over the pinned uncompressed transport within a `2 MiB` cap, `RunBudget`, and quota cooldowns, recording `output=0` `model_calls` and `stage="embedding"` spans on Runs without leaking sockets or echoed inputs.

#### Scenario: Meter explicit and auto-reused embedding calls and survive upstream embedding errors

- **WHEN** a workspace uses auto-reused `gemini` or explicit `openai`/`gemini` `kind="embedding"` connections across Worker Runs and `/api/memory` calls, and encounters HTTP 503, echoed-`"input"` 400 errors, or compressed gzip bomb payloads (while `generate_image` also executes concurrently with `sleep` on a `peer_resume` Run)
- **THEN** embedding calls execute via native `google-genai` and `openai.AsyncOpenAI` clients over pooled transports without socket leaks, scrub echoed `"input"` payloads from diagnostics, reject compressed responses before decompression and degrade non-fatally to lexical `GIN` retrieval, and `generate_image` locks `tasks` before `runs` without `40P01` deadlocks.
