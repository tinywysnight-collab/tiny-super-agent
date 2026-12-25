# Manual End-to-End Test Cases — `surface-model-error-diagnostics-in-traces`

These cases verify structured model failure diagnostics, per-attempt retry/capability-downgrade/fallback timelines, transport/egress and `invalid_tool` / truncation diagnostics, auxiliary Gemini `decision` and `generate_image` error reasons, multi-layer secret/query/echo/gateway-host redaction, 30-day `trace_payloads.error_detail` vs. 90-day `trace_spans.attributes` retention, step-table navigation, and one-click jump from failed conversation turns to `#turn-trace-inspector` across English and Simplified Chinese.

## Shared Setup

1. From the repository root, create an isolated disposable schema in PostgreSQL `agentos_test` (never `public`, leaving `agentos_dev` and `agentos_uat` untouched) and write `$MED_DIR/med.env` so the local protocol stub, API, and Worker share identical credentials and OTLP export settings:
   ```sh
   set -e
   uv sync --locked
   export MED_DIR="$(mktemp -d "${TMPDIR:-/tmp}/agentos-med.XXXXXX")"
   export MED_SCHEMA="qa_med_$(uv run python -c 'from uuid import uuid4; print(uuid4().hex[:12])')"
   psql -X -d postgresql:///agentos_test -v ON_ERROR_STOP=1 -c "CREATE SCHEMA $MED_SCHEMA;"
   CRED_KEY="$(uv run python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
   cat > "$MED_DIR/med.env" <<EOF
   export MED_DIR="$MED_DIR"
   export MED_SCHEMA="$MED_SCHEMA"
   export AGENTOS_DB="postgresql:///agentos_test?options=-csearch_path%3D${MED_SCHEMA}"
   export AGENTOS_CREDENTIAL_KEY="$CRED_KEY"
   export AGENTOS_OTEL_LOG_DIR="$MED_DIR/otel-logs"
   export AGENTOS_HOST="127.0.0.1"
   export AGENTOS_HTTPS="0"
   export AGENTOS_MODEL_URL="http://127.0.0.1:18980/openai/v1"
   export AGENTOS_MODEL="gpt-stub-primary"
   export AGENTOS_MODEL_KEY="sk-med-secret-primary-1234567890"
   export AGENTOS_USER="owner"
   export AGENTOS_PASSWORD="qa-owner-password"
   EOF
   mkdir -p "$MED_DIR/otel-logs"
   source "$MED_DIR/med.env"
   uv run agentos init
   AGENTOS_MEMBER_PASSWORD="qa-member-password" uv run agentos add-member alice
   ```
2. Start the controllable multi-protocol stub (`tests/protocol_stub.py`), the API server, and one Worker in three terminals (sourcing `$MED_DIR/med.env` in each):
   ```sh
   # Terminal A: controllable OpenAI / Anthropic / Gemini stub
   source "$MED_DIR/med.env" && uv run python -m tests.protocol_stub --host 127.0.0.1 --port 18980
   # Terminal B: API server
   source "$MED_DIR/med.env" && uv run agentos serve --port 5194
   # Terminal C: Worker
   source "$MED_DIR/med.env" && uv run agentos worker
   ```
3. Open `http://127.0.0.1:5194/` and sign in as `owner` (and in a separate browser profile as ordinary member `alice`). Under **Models**, create:
   - `Stub OpenAI Primary` (`protocol = openai`, `base_url = http://127.0.0.1:18980/openai/v1`, `model = gpt-stub-primary`, `api_key = sk-med-secret-primary-1234567890`);
   - `Stub Anthropic Fallback` (`protocol = anthropic`, `base_url = http://127.0.0.1:18980/anthropic`, `model = claude-stub-fallback`, `api_key = sk-ant-med-secret-9876543210`);
   - `Stub Gemini Image` (`kind = image`, `protocol = gemini`, `base_url = http://127.0.0.1:18980/gemini`, `model = gemini-2.5-flash-image`, `api_key = AIzaSyMedImageSecretKey1234567890`);
   - `Stub Gemini Decision` (`protocol = gemini`, `base_url = http://127.0.0.1:18980/gemini`, `model = gemini-decision-2`, `api_key = AIzaSyMedDecisionSecretKey1234567`, enabled as workspace Decision model).
   Bind **General Agent** to `Stub OpenAI Primary` with Extended Reasoning enabled (`effort = high`), Fallback `Stub Anthropic Fallback`, and Image Connection `Stub Gemini Image`.
4. After completing all cases, stop Terminals A–C, drop only the disposable `$MED_SCHEMA` schema (`psql -X -d postgresql:///agentos_test -c "DROP SCHEMA IF EXISTS $MED_SCHEMA CASCADE;"`), and remove `$MED_DIR`.

---

## MED-01 — Upstream HTTP 400/422 rejection, automatic capability downgrade timeline, live retry streaming, and failed-message jump

- **Spec scenarios**:
  - *Inspect upstream HTTP rejection, capability downgrade, and failed-turn shortcut* (`observability`)
- **Prerequisites & role**: Signed in as `owner` and `alice` (invited to the thread) at `http://127.0.0.1:5194/`.
- **Actions**:
  1. Enqueue two scripted responses on `http://127.0.0.1:18980` for `Stub OpenAI Primary` (and one 400 response if fallback is disabled on a dedicated test Agent `Strict Primary Agent` without fallback):
     - **Attempt 1**: HTTP `400` with header `x-request-id: req_med_downgrade_01` and body `{"error": {"type": "invalid_request_error", "code": "unsupported_parameter", "message": "Unknown parameter: 'reasoning_effort' is not supported by this model."}}`.
     - **Attempt 2**: HTTP `400` with header `x-request-id: req_med_ctx_02` and body `{"error": {"type": "invalid_request_error", "code": "context_length_exceeded", "message": "Maximum context length is 128000 tokens, but messages requested 134210 tokens.", "param": "messages"}}`.
  2. As `owner` (with `alice` watching the same thread in her browser window with **Turn trace inspector** open), send `@Strict Primary Agent Summarize the architecture constraints.`
  3. Observe `#live-trace-stream` during the retry/downgrade transition and observe the final failed assistant turn in `#messages`.
  4. Click the **View error details in Trace** (`[data-open-failed-trace]`) action on the failed assistant turn.
  5. Inspect the expanded `chat` span in `#turn-trace-inspector`, `GET /api/threads/{thread}/traces`, and `$MED_DIR/otel-logs/traces.jsonl`.
- **Expected results**:
  - `#messages` keeps the failed assistant turn concise without dumping raw JSON into the chat timeline, and clicking **View error details in Trace** opens `#turn-trace-inspector`, scrolls to the failed `chat` span, and expands its diagnostic block.
  - The **Error diagnostic** card displays `HTTP 400`, `content_rejection`, upstream code `invalid_request_error` / `context_length_exceeded`, request ID `req_med_ctx_02`, and `"Maximum context length is 128000 tokens..."`.
  - The **Attempt & recovery timeline** lists Attempt 1 (`HTTP 400`, `reasoning_unsupported`, `"Unknown parameter: 'reasoning_effort'..."`, automatic capability downgrade disabling `reasoning`) followed by Attempt 2 (`HTTP 400`, terminal `context_length_exceeded`).
  - `$MED_DIR/otel-logs/traces.jsonl` includes matching `error.type`, `http.response.status_code: 400`, and `agentos.error` attributes on the OTLP `chat` span.
- **Evidence to record**: Screenshot of the expanded **Error diagnostic** + **Attempt & recovery timeline**, `/api/threads/{thread}/traces` span JSON, and OTLP `traces.jsonl` line.

---

## MED-02 — Outbound transport policy block, mid-stream interruption, `invalid_tool`, and `model_output_truncated` diagnostics

- **Spec scenarios**:
  - *Inspect transport policy block, stream interruption, invalid tool call, and auxiliary model errors* (`observability`)
- **Prerequisites & role**: Signed in as `owner` at `http://127.0.0.1:5194/`.
- **Actions**:
  1. **Transport / egress block (`connect` phase)**: Create a test connection pointing to a disallowed or unreachable loopback/closed port (or trigger `ConnectError("Destination address is not permitted")`), run one turn on an Agent bound to that connection, and open the failed `chat` span in `#turn-trace-inspector`.
  2. **Mid-stream break (`mid_stream` phase)**: Configure `tests/protocol_stub.py` to stream two partial content chunks and close the TCP stream abruptly without `[DONE]` or `finish_reason`, run a turn, and inspect the span.
  3. **`invalid_tool` & `model_output_truncated` (`validation` phase)**:
     - Script Turn A to emit a tool call for `write_file` with malformed non-JSON arguments `"{path: broken"` (triggering `invalid_tool`).
     - Script Turn B to return `finish_reason: "length"` (`MAX_TOKENS`) after partial output (triggering `model_output_truncated`).
     Inspect both failed `chat` spans in `#turn-trace-inspector`.
- **Expected results**:
  - Subcase 1 clearly distinguishes `ConnectError` in phase `connect` with its redacted transport reason instead of an unexplained `model_failed` label alone.
  - Subcase 2 identifies `StreamFailure` / `RemoteProtocolError` in phase `mid_stream` after partial output (`will_retry: false` once output was already emitted).
  - Subcase 3 Turn A displays `invalid_tool` with offending tool `write_file`, issue `invalid_arguments`, and a bounded redacted snippet of the malformed JSON arguments; Turn B displays `model_output_truncated` with raw `finish_reason: "length"` alongside the preserved partial output.
- **Evidence to record**: `/traces` `agentos.error` + `payload.error_detail` JSON for each of the four failure modes.

---

## MED-03 — Auxiliary Gemini `decision` degradation and `generate_image` safety / HTTP rejection reasons

- **Spec scenarios**:
  - *Inspect transport policy block, stream interruption, invalid tool call, and auxiliary model errors* (`observability`)
- **Prerequisites & role**: Signed in as `owner` with `Stub Gemini Decision` and `Stub Gemini Image` active.
- **Actions**:
  1. Script `Stub Gemini Decision` (`:decide` / `decisions.create`) to return HTTP `503` `{"error": {"code": 503, "status": "UNAVAILABLE", "message": "Decision capacity temporarily overloaded."}}`, while `Stub OpenAI Primary` succeeds on the main Agent turn and invokes `generate_image(prompt="Generate architecture diagram")`.
  2. Script `Stub Gemini Image` (`:generateContent`) first to return a safety-blocked candidate (`finishReason: "IMAGE_SAFETY"`), and on a second prompt to return HTTP `400` `{"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": "Unsupported aspect ratio combination."}}`.
  3. Open `#turn-trace-inspector` for the thread and expand both the `decision` span and the two failed `execute_tool` (`generate_image`) spans.
- **Expected results**:
  - The main run remains non-fatally operational when `decision` fails, while the `decision` span (`status = "error"`, `error_code = "decision_http_503"`) displays `HTTP 503`, `UNAVAILABLE`, and `"Decision capacity temporarily overloaded."`.
  - The first `generate_image` span displays `image_safety_blocked` with safety reason `IMAGE_SAFETY`; the second displays `image_request_rejected` with `HTTP 400`, `INVALID_ARGUMENT`, and `"Unsupported aspect ratio combination."`.
- **Evidence to record**: Expanded `decision` and `generate_image` span diagnostics from `GET /api/threads/{thread}/traces`.

---

## MED-04 — Credential, URL query-parameter, echoed-prompt, and gateway-host redaction plus 30-day `error_detail` pruning

- **Spec scenarios**:
  - *Scrub credentials, query parameters, echoed payloads, and gateway hosts across live retries and 30-day pruning* (`observability`)
- **Prerequisites & role**: Signed in as ordinary member `alice` (invited to the thread) and operator with `psql` access to `$MED_SCHEMA`.
- **Actions**:
  1. Script an HTTP `503` retry followed by a terminal HTTP `400` on `Stub OpenAI Primary` (`base_url = http://127.0.0.1:18980/openai/v1`) whose upstream JSON error message intentionally embeds:
     - the internal connection URL with query credentials `http://127.0.0.1:18980/openai/v1/chat/completions?api_key=AIzaSyLeakTest1234567890123456&key=secret123`,
     - `Authorization: Bearer sk-liveleak9876543210987654` adjacent to Chinese text `上游网关鉴权失败sk-liveleak9876543210987654请检查配置`,
     - and an echoed prompt suffix `Request body: {"messages":[{"role":"user","content":"CONFIDENTIAL_PROMPT_ECHO_PAYLOAD"}]}` padded to `> 8 KiB`.
  2. Watch `alice`'s live WebSocket frames during the retry, then inspect `GET /api/threads/{thread}/traces`, PostgreSQL `trace_spans` / `trace_payloads`, and `$MED_DIR/otel-logs/traces.jsonl` + `logs.jsonl`.
  3. Simulate aging the run into a `45`-day-old UTC monthly partition (`> 30d` payload retention, `< 90d` span retention) and execute `Store.run_observability_housekeeping(now=...)` (or run `uv run pytest tests/test_observability.py -k error_detail_pruning`), then reload `#thread/<id>` as `alice` and open `#turn-trace-inspector`.
- **Expected results**:
  - Zero occurrences of `AIzaSyLeakTest1234567890123456`, `secret123`, `sk-liveleak9876543210987654`, `sk-med-secret-primary-1234567890`, `127.0.0.1:18980`, or `CONFIDENTIAL_PROMPT_ECHO_PAYLOAD` appear in live WebSocket frames, `trace_spans.attributes`, `trace_payloads.error_detail`, or OTLP JSONL files (`base_url` authority is replaced with `[endpoint]`, query parameters with `?[REDACTED]`, tokens with `[REDACTED]` while preserving surrounding Chinese text `上游网关鉴权失败` and `请检查配置`, and `error_detail` stays `<= 4 KiB`).
  - After 30-day `trace_payloads` partition detachment, `payload_pruned` becomes `true`, `trace_payloads` holds zero rows for that month, and `#turn-trace-inspector` still renders the 90-day **Error diagnostic** summary and **Attempt & recovery timeline** from `trace_spans.attributes` alongside the localized pruned-payload notice.
- **Evidence to record**: Grep check across DB rows, WebSocket capture, and OTLP JSONL files confirming zero leaked substrings, plus post-pruning screenshot / JSON showing `payload_pruned: true` with intact 90-day `agentos.error` summary.

---

## MED-05 — Execution step-table error/retry badges, click-to-span navigation, and EN / `zh-CN` switching

- **Spec scenarios**:
  - *Inspect retried and failed model steps in a run execution* (`trace-explorer`)
  - *Scrub credentials, query parameters, echoed payloads, and gateway hosts across live retries and 30-day pruning* (`observability`)
- **Prerequisites & role**: Signed in as `owner` at `http://127.0.0.1:5194/` on a multi-turn thread where Turn 1 succeeded after 1 retry (calling `current_time`) and Turn 2 failed with HTTP `422` (`invalid_argument`).
- **Actions**:
  1. Navigate to **Observability → Traces**, locate the failed task, select it, click **Compare runs**, and click the run link to open `#thread/<id>?trace=<trace_id>`.
  2. In `#turn-trace-inspector`, inspect the **Model call steps** table (`stepReport`): verify Step 1's retry indicator and Step 2's error status + concise `HTTP 422` error badge.
  3. Click Step 2's error badge / jump action (`[data-jump-span]`) in the step table.
  4. Type an unsent draft `Follow-up check` into `#composer`, then switch the UI language from `English` to `简体中文` and back to `English`.
- **Expected results**:
  - Step 1 displays its retry badge (`Retried ×1` / `重试 ×1`) and Step 2 displays its error status and `HTTP 422` diagnostic badge.
  - Clicking Step 2 scrolls smoothly to the Turn 2 `chat` span in the waterfall and expands its **Error diagnostic** panel.
  - Switching between `English` and `简体中文` translates the failed-turn shortcut button, step-table badges, **Error diagnostic** labels, and **Attempt & recovery timeline** headings in place while preserving the expanded span state, upstream error text, and unsent draft `Follow-up check`.
- **Evidence to record**: Screenshots of the step table and expanded span diagnostic in both `English` and `简体中文`, confirming intact unsent composer draft.
