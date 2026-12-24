# Manual End-to-End Test Cases — `add-observability`

These cases verify OpenTelemetry GenAI (`gen_ai.*`)-aligned hierarchical trace capture, stateful cross-chunk streaming secret redaction, whole-UTC-month `30d` / `90d` partition pruning, schema-encrypted `LISTEN`/`NOTIFY` live WebSocket streaming with immediate revocation queue purge, lease-takeover attempt reconciliation, universal `worker_heartbeats` liveness, accurate live SQL gauges, negotiated Prometheus `0.0.4` / OpenMetrics `1.0.0` scraping, and dual-file OTLP JSONL (`traces.jsonl` + `logs.jsonl`) export.

## Shared Setup

1. Use PostgreSQL 16+ with the same local socket connection as the default test harness (`postgresql:///agentos_test`). Run each command from the repository root. Create an isolated disposable schema in `agentos_test`, a temporary environment file `$OBS_DIR/obs.env` so every terminal shares the exact same DSN, keys, managed Worker token map, and `AGENTOS_CHANNEL_MAP` file, and provision `owner`, `alice`, and `bob` (leaving `agentos_dev` and `agentos_uat` untouched):
   ```sh
   set -e
   uv sync --locked
   export OBS_DIR="$(mktemp -d "${TMPDIR:-/tmp}/agentos-obs.XXXXXX")"
   export OBS_SCHEMA="qa_obs_$(uv run python -c 'from uuid import uuid4; print(uuid4().hex[:12])')"
   psql -X -d postgresql:///agentos_test -v ON_ERROR_STOP=1 -c "CREATE SCHEMA $OBS_SCHEMA;"
   cat > "$OBS_DIR/channel-map.yaml" <<'YAML'
   users:
     owner: gh-owner
     alice: gh-alice
     bob: gh-bob
   repositories:
     demo/billing:
       developers: [alice, bob]
       testers: []
       reviewers: []
     demo/secret-repo:
       developers: [alice]
       testers: []
       reviewers: []
   YAML
   CRED_KEY="$(uv run python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
   cat > "$OBS_DIR/obs.env" <<EOF
   export OBS_DIR="$OBS_DIR"
   export OBS_SCHEMA="$OBS_SCHEMA"
   export AGENTOS_DB="postgresql:///agentos_test?options=-csearch_path%3D${OBS_SCHEMA}"
   export AGENTOS_CREDENTIAL_KEY="$CRED_KEY"
   export AGENTOS_METRICS_TOKEN="obs-metrics-scrape-token-123"
   export AGENTOS_OTEL_LOG_DIR="$OBS_DIR/otel-logs"
   export AGENTOS_CHANNEL_MAP="$OBS_DIR/channel-map.yaml"
   export AGENTOS_PLUGIN_ADMIN="owner"
   export AGENTOS_WORKER_TOKENS='{"vm-a":"qa-worker-token-a"}'
   export AGENTOS_API_URL="http://127.0.0.1:5194"
   export AGENTOS_GITHUB_TEST_API="http://127.0.0.1:5190"
   unset AGENTOS_DB_SCHEMA AGENTOS_WORKER_ID AGENTOS_WORKER_TOKEN
   export AGENTOS_HOST="127.0.0.1" AGENTOS_HTTPS="0"
   export AGENTOS_MODEL_URL="http://127.0.0.1:5190/v1/primary"
   export AGENTOS_MODEL="glm-primary" AGENTOS_MODEL_KEY="fixture-only"
   export AGENTOS_USER="owner"
   export AGENTOS_PASSWORD="qa-owner-password"
   EOF
   mkdir -p "$OBS_DIR/otel-logs"
   printf 'Use this in each new terminal: source "%s/obs.env"\n' "$OBS_DIR"
   source "$OBS_DIR/obs.env"
   uv run agentos init
   AGENTOS_MEMBER_PASSWORD="qa-member-password" uv run agentos add-member alice
   AGENTOS_MEMBER_PASSWORD="qa-member-password" uv run agentos add-member bob
   ```
2. Start the controllable local OpenAI/MCP/GitHub fixture in Terminal A, the API in Terminal B, and a standalone Worker in Terminal C (in every new terminal, run the `source` command printed by Step 1 first):
   ```sh
   # Terminal A
   uv run python tests/mcp_fixture.py --port 5190
   # Terminal B
   uv run agentos serve --port 5194
   # Terminal C (standalone Worker without AGENTOS_WORKER_ID)
   uv run agentos worker
   ```
3. After completing all manual cases, stop Terminals A–D, drop only the disposable schemas created in `agentos_test` (`psql -X -d postgresql:///agentos_test -c "DROP SCHEMA IF EXISTS $OBS_SCHEMA CASCADE;"`), and remove the temporary directory `$OBS_DIR`.

---

## OBS-01 — In-place PostgreSQL schema upgrade and whole-UTC-month `30d` / `90d` online trace partition pruning

- **Spec scenarios**:
  - *Prune expired whole-month trace partitions online while skipping months with active waits* (`observability`)
- **Prerequisites & role**: Operator with `psql` access to `agentos_test`.
- **Actions**:
  1. For the controlled upgrade and pruning sequence run `uv run pytest tests/test_observability.py -k in_place_schema_upgrade`. For the interactive version, create a separate upgrade-test schema `OBS_UPG="qa_upg_$(date +%s)"` in `agentos_test` containing the pre-observability `migrate-to-postgresql` baseline tables (`pending_tool_writes` present, without `trace_spans`, `trace_payloads`, `worker_heartbeats`, `observability_secrets`, `runs.trace_id`, `runs.queued_at`, or `model_cooldowns.ws`), then run `source "$OBS_DIR/obs.env" && AGENTOS_DB="postgresql:///agentos_test?options=-csearch_path%3D${OBS_UPG}" uv run agentos init`.
  2. Query `pg_inherits`, `pg_tables`, and `information_schema.columns` in `$OBS_UPG` to verify upgraded tables/columns, rolling partitions, and `0` tables in `public`.
  3. Using a fixed UTC reference timestamp `REF_NOW` (`2026-12-16T12:00:00Z`), seed four distinct historical UTC monthly partitions in `$OBS_UPG`:
     - **`M-5` (`2026-07`, `bound_end = 2026-08-01`, `137` days before `REF_NOW` — `> 90d`)**: completed Task `T_M5`;
     - **`M-3` (`2026-09`, `bound_end = 2026-10-01`, `76` days before `REF_NOW` — `> 30d` and `< 90d`)**: completed Task `T_M3`;
     - **`M-2` (`2026-10`, `bound_end = 2026-11-01`, `45` days before `REF_NOW` — `> 30d`)**: completed Task `T_M2_DONE` **plus** active waiting Task `T_M2_WAIT` (`tasks.status = 'waiting'`, `thread_checkpoints.interrupt_id IS NOT NULL`);
     - **`M-1` (`2026-11`, `bound_end = 2026-12-01`, `15` days before `REF_NOW` — `< 30d`, straddling the `2026-11-16` 30-day cutoff)**: completed Task `T_M1`.
  4. Run the partition pruner at `now = REF_NOW` (`90d` span retention, `30d` payload retention) via `source "$OBS_DIR/obs.env" && AGENTOS_DB="postgresql:///agentos_test?options=-csearch_path%3D${OBS_UPG}" uv run python -c 'from datetime import UTC, datetime; from agentos.store import Settings, Store; s = Store(Settings.environment()); print(s.run_observability_housekeeping(now=datetime(2026, 12, 16, 12, 0, tzinfo=UTC).timestamp())); s.close()'` while concurrently writing a current-month (`2026-12`) trace span in `$OBS_UPG`. Start a dedicated API on port `5195` connected to `$OBS_UPG` (`source "$OBS_DIR/obs.env" && AGENTOS_DB="postgresql:///agentos_test?options=-csearch_path%3D${OBS_UPG}" uv run agentos serve --port 5195`), open `T_M3` at `http://127.0.0.1:5195/#thread/<T_M3_thread>`, and call `GET http://127.0.0.1:5195/api/threads/<T_M3_thread>/traces`.
  5. Mark `T_M2_WAIT` completed (clearing its `thread_checkpoints.interrupt_id` and `tasks.question_id`), re-run `s.run_observability_housekeeping(now=...)` at `REF_NOW`, verify `M-2` `trace_payloads` now detaches, stop port `5195`, and drop `$OBS_UPG`.
- **Expected results**:
  - Step 1 & 2 upgrade `$OBS_UPG` in place idempotently with zero `DEFAULT` partitions and zero tables in `public`.
  - Step 4 detaches `CONCURRENTLY` and drops `M-5` (`2026-07`) from **both** `trace_spans` and `trace_payloads`; detaches `CONCURRENTLY` and drops `M-3` (`2026-09`) from `trace_payloads` only while retaining `trace_spans_y2026m09` (rendering `T_M3`'s full span waterfall with `payload_pruned: true`); skips `M-2` (`2026-10`) because `T_M2_WAIT` is still active; and retains `M-1` (`2026-11`) because its month upper bound is `< 30` days old.
  - Step 5 detaches `trace_payloads_y2026m10` once `T_M2_WAIT` completes.
- **Evidence to record**: `pg_inherits` partition lists before/after Steps 4 and 5, `T_M3` `/traces` JSON showing `payload_pruned: true`, and `M-1` / `M-2` retention verification.

---

## OBS-02 — Hierarchical OTel GenAI trace tree, split-chunk streaming redaction, virtual-FS `empty_result`, and lease takeover

- **Spec scenarios**:
  - *Inspect a multi-turn run with reasoning, parallel subagents, framework tools, and rubric grading* (`observability`)
  - *Scrub split streaming credentials and isolate superseded Worker lease attempts* (`observability`)
- **Prerequisites & role**: Signed in as `owner` at `http://127.0.0.1:5194/` (`$OBS_SCHEMA`). Configure model connection `Fixture Primary` (`http://127.0.0.1:5190/v1/primary`, model `glm-primary`), `LeadReviewer` with the **Collaboration** capability group (`task` built-in `general-purpose` subagent enabled) and the read-only `read_pr` tool from `http://127.0.0.1:5190/anonymous`. Enable extended reasoning on `LeadReviewer`. Use the registered tool name in the fixture script.
- **Actions**:
  1. Configure `POST http://127.0.0.1:5190/fixture/model/state` with a multi-turn SSE `script` on `primary`:
     - Turn 1 uses the four `reasoning_chunks` and `read_pr` body from `test_hierarchical_genai_spans_parallel_subagents_vfs_empty_result_ask_user_and_cooldowns` in `tests/test_observability.py` with `chunk_delay_ms: 200`. Keep the Chinese prefix and suffix directly adjacent to the split token, split the bearer and cookie values across chunks, and keep ordinary Chinese text after the cookie line break. Request `grep` on the unmounted virtual path `"src/auth.py"` for `401` with no matching files. Call `read_pr` with `repo` set to `demo/billing`, `number` set to `18` and the synthetic provider key between the Chinese markers in `body`.
     - Turn 2: dispatches two parallel `general-purpose` SubAgent tasks (`SpecReview` and `SecReview`) via `task`;
     - Turn 3 + Grader: synthesizes the final report and completes `/verify Check evidence completeness` rubric grading.
  2. Dispatch the task to `LeadReviewer` using a complete two-line prompt (first line task body, second line standalone `/verify` directive, as required by `parse_verify_directive`):
     ```text
     Inspect authentication error handling and summarize repository findings.
     /verify Check evidence completeness
     ```
     Watch live WebSocket frames during Turn 1, then inspect `GET /api/threads/{thread}/traces`, `#thread/<id>`, `trace_spans`, and `trace_payloads`.
  3. Test Worker takeover, buffered slow-client queue purge, & root-span finalization (`uv run pytest tests/test_observability.py -k takeover` or controlled two-Worker run): connect a controlled slow WebSocket client that pauses reading so Worker A's Attempt 1 frames queue up in `WorkspaceEvents`, expire Worker A's lease and let Worker B reclaim the Run (`attempt = 2`), resume the slow client while Worker A also emits a late live notification and late DB span write and Worker B completes Turn 2 and finishes the Run, then inspect both the slow client's received frames and `GET /api/threads/{thread}/traces`.
- **Expected results**:
  - One stable 32-hex `trace_id` covers the Run; root `invoke_agent` Run span has terminal `status = "ok"` (not falsely `superseded` when `Store.finish` clears `runs.lease`), main turns and `/verify` grader attach to the root span, and parallel `SpecReviewer` / `SecReviewer` `chat` and `execute_tool` spans attach strictly to their respective `SubAgent` `invoke_agent` parent spans.
  - Turn 2/3 `input_delta` stores only newly appended messages; `input_tokens`, `cached_input_tokens`, `output_tokens`, `first_data_ms`, `first_reasoning_ms`, `first_content_ms`, and `duration_ms` remain intact integers; virtual-FS `grep` records `path: "src/auth.py"`, `pattern: "401"`, and `empty_result: true` without altering `Store.tool_call` business receipts.
  - Reassembled live WebSocket text, `trace_spans.attributes`, `trace_payloads`, `traces.jsonl`, and `logs.jsonl` contain **zero** occurrences of `ghp_splitsecret123456`, `gho_adjtoken789012`, `tok999`, `sk-livekey987654321`, or `AGENTOS_CREDENTIAL_KEY` (all replaced by `[REDACTED]` even when directly touching CJK characters), while all four ordinary Chinese text fragments from the fixture remain intact and in order.
  - On Worker B takeover, Worker A's already-queued frames in the slow client's buffer are purged before delivery (and rejected at dequeue time), live viewers receive `attempt_reset` and only Attempt 2's frames, Worker A's Turn 1 and late DB write are isolated as `superseded` under `attempt = 1`, and Worker B's `attempt = 2` is displayed as `current_attempt` with terminal root `status = "ok"`.
- **Evidence to record**: Reassembled live frame log proving zero split-secret leak + intact CJK text, `trace_spans` tree query, Turn 2 delta-only `input_delta`, `empty_result: true` on `grep`, and Attempt 1 (`superseded`) vs. Attempt 2 (`current_attempt`, root `ok`) `/traces` output.

---

## OBS-03 — Schema-isolated live WebSocket streaming, mid-run reload reconciliation, and immediate revocation purge

- **Spec scenarios**:
  - *Watch schema-isolated live reasoning and reconcile on completion, reload, or revocation* (`observability`)
  - *Invite a colleague to an existing task* and *Private tasks and invitation permissions* (`workspace-access`)
- **Prerequisites & role**: Browser/WebSocket sessions for `owner`, `alice`, and `bob` on `http://127.0.0.1:5194/` (`$OBS_SCHEMA`), plus a second isolated schema `OBS_OTHER="qa_other_$(date +%s)"` in the **same** `agentos_test` database running its own `Store`/`WorkspaceEvents` listener with a different `observability_secrets` key.
- **Actions**:
  1. As `owner`, create an ordinary thread, invite `alice` (leaving `bob` uninvited), and configure `tests/mcp_fixture.py` on `primary` to stream `25` chunks of UTF-8 CJK + English `reasoning_content` totaling `> 12 KB` over `3` seconds followed by a `1.5`-second tool call.
  2. Dispatch the task while `owner`, `alice`, `bob`, and the second schema `$OBS_OTHER`'s listener are connected; mid-stream, check `SELECT COUNT(*) FROM trace_spans WHERE run = '<run_id>' AND operation = 'chat';` in `psql` and refresh `alice`'s browser tab mid-run and post-run.
  3. On a Channel-created thread in `demo/billing` (where `alice` and `bob` are initially mapped in `$OBS_DIR/channel-map.yaml`), start a slow streaming run so `live_trace` frames are actively arriving/queued for both `alice` and `bob`; mid-stream, edit `$OBS_DIR/channel-map.yaml` to remove `bob` from `demo/billing` (and in a second run, sign out `alice` via `POST /api/logout` while frames are queued in memory). Afterward, restore `bob` under `demo/billing` in `$OBS_DIR/channel-map.yaml` and sign `alice` back in so subsequent cases start from the baseline roster.
  4. Switch `owner`'s interface language between English and Simplified Chinese while the Turn Trace Inspector drawer is open with an unsent draft. Drop `$OBS_OTHER` afterward.
- **Expected results**:
  - `$OBS_OTHER` cannot decrypt or surface `$OBS_SCHEMA`'s `NOTIFY` traffic (zero cross-schema plaintext leakage).
  - `owner` and `alice` see live streaming reasoning (including the `> 12 KB` CJK burst) with zero per-chunk DB writes during streaming and clean single-span reconciliation after completion and browser reload; uninvited `bob` receives `0` frames on the ordinary thread and `404` on `GET /api/threads/{thread}/traces`.
  - In Step 3, the instant `bob` is removed from `channel-map.yaml` (or `alice` signs out), any queued `live_trace` frames for that recipient are purged without delivering another byte of reasoning text, while `owner` continues streaming uninterrupted.
  - Language switching localizes all trace labels and anomaly chips while preserving the thread, drawer expansion, and unsent draft.
- **Evidence to record**: Cross-schema isolation assertion, mid-stream `0` `chat`-span row count, immediate post-revocation / post-logout `0`-frame check, and bilingual UI verification.

---

## OBS-04 — Universal `worker_heartbeats`, graceful `SIGTERM` draining, accurate waiting/queue/cooldown gauges, and `#observability` privacy

- **Spec scenarios**:
  - *Monitor live Worker heartbeats, graceful draining, queue backlog age, cooldowns, and Channels* (`observability`)
  - *Navigate grouped sections as an ordinary member or administrator* (`workspace-branding`)
  - *Ordinary member inspects platform configuration read-only* (`workspace-access`)
- **Prerequisites & role**: `owner` (`admin=true`) and `bob` (`admin=false`, mapped only to `demo/billing` and not `demo/secret-repo`). Configure two GitHub Channels (`demo/billing` and `demo/secret-repo`).
- **Actions**:
  1. Complete one `ask_user` thread (`T_HIST_WAIT`: Agent asked a question, `owner` answered, and the thread finished `completed`, leaving a historical `runs.state = 'waiting'` row), and leave a second thread (`T_LIVE_WAIT`) actively paused on `ask_user` (`tasks.status = 'waiting'`).
  2. Trigger a quota `429` cooldown on `Fixture Primary`, then edit `Fixture Primary`'s display name in **Platform → Models** to create a newer revision (and also verify an environment-default model cooldown and a second workspace's cooldown in `tests/test_observability.py`).
  3. Connect a managed Worker in Terminal D to the API on port `5194`. First run the `source` command printed in Shared Setup, then start the managed Worker.
     ```sh
     AGENTOS_WORKER_ID="vm-a" AGENTOS_WORKER_TOKEN="qa-worker-token-a" AGENTOS_PLUGIN_DIR="$OBS_DIR/plugins/vm-a" uv run agentos worker
     ```
     Configure a `4`-second model delay, and test **`active_run` privacy across ordinary-member private threads (`OBS-R2`)**:
     - First, signed in as **`bob`** (`admin=false`), dispatch an unshared private ordinary task so a Worker enters `busy`; while `busy`, call `GET /api/observability` as **`owner`** (uninvited same-workspace `admin=true`) and as **`bob`** (`admin=false`), and (in `tests/test_observability.py`) verify `owner` (`ws="workspace"`, `admin=true`) calling `GET /api/observability` while a Worker executes a Run belonging to a second workspace `ws_other` (`r.ws == "ws_other"`).
     - Second, have `bob` invite `owner` to that thread (`POST /api/threads/<bob_thread>/members` `{"username": "owner"}` or via the thread **Invite a teammate** UI) and dispatch a second `4`-second turn while inspecting `GET /api/observability` as `owner` (now invited `admin=true`) and as uninvited `alice` (`admin=false`), then send `SIGTERM` (`kill -TERM <busy_worker_pid>`) mid-run.
  4. Seed two dead `worker_heartbeats` rows (`last_seen = now - 60` and `last_seen = now - 90000`), trigger housekeeping (`uv run python -c 'from agentos.store import Settings, Store; s = Store(Settings.environment()); s.run_observability_housekeeping(); s.close()'`), and inspect `#observability` in English and Simplified Chinese as `owner` and `bob`.
- **Expected results**:
  - `GET /api/observability` reports `queue.waiting_tasks` = **`1`** (counting only `T_LIVE_WAIT`, excluding finished `T_HIST_WAIT`'s historical `runs.state = 'waiting'` row!).
  - Active `model_cooldowns` displays the workspace's cooled-down connection/revision name, model, reason, and remaining seconds (excluding secrets and excluding other workspaces' cooldowns).
  - Both the standalone Worker and managed Worker `vm-a` register in `worker_heartbeats`; while `busy` on **`bob`'s uninvited private ordinary task** (or on a Run in another workspace `ws_other`), uninvited `owner` (`admin=true`) and `bob` (`admin=false`) BOTH receive `active_run: null` (seeing only summary Worker `state: "busy"` and `has_active_run: true`)! Once `bob` invites `owner` to that thread, `owner` (`admin=true` + authorized thread member in same workspace) sees `active_run: "<run_id>"`, while uninvited `alice` (`admin=false`) still receives `active_run: null`. On `SIGTERM`, the Worker transitions to `draining`, finishes the `4`-second run, and removes its row on exit.
  - Housekeeping prunes the `25`-hour dead heartbeat row while keeping the `60`-second row as `stale`; `owner` sees both `demo/billing` and `demo/secret-repo` Channel rows on `#observability`, whereas `bob` sees **only** `demo/billing`.
- **Evidence to record**: `queue.waiting_tasks = 1` check alongside historical `waiting` run, `owner` vs. `bob` `workers` JSON (`active_run` hidden for `bob`) and filtered `channels` list, `draining` → clean deletion check, and post-revision-edit cooldown display.

---

## OBS-05 — Authenticated Prometheus `0.0.4` & OpenMetrics `1.0.0` `GET /metrics` scraping (KEDA readiness)

- **Spec scenarios**:
  - *Monitor live Worker heartbeats, graceful draining, queue backlog age, cooldowns, and Channels* (`observability`)
  - *Ordinary member inspects platform configuration read-only* and *Provisioned owner retains workspace admin authority while wheel upload stays gated on plugin_admin* (`workspace-access`)
- **Prerequisites & role**: API running on `http://127.0.0.1:5194` with `AGENTOS_METRICS_TOKEN="obs-metrics-scrape-token-123"`; model connection named `Primary "Quoted" \ Conn` in active cooldown.
- **Actions**:
  1. Verify empty-queue baseline first (`agentos_runs_queued 0` and `agentos_queue_oldest_age_seconds 0`), then **stop Terminal C/D Workers** so queued runs are not consumed, enqueue 1 new task plus 1 new reply on an existing 10-minute-old completed thread, wait `5` seconds, and test authentication:
     - `curl -i http://127.0.0.1:5194/metrics` (no auth) and `-H "Authorization: Bearer wrong-token"`;
     - `GET /metrics` with `bob`'s non-admin session cookie;
     - `GET /metrics` with `owner`'s admin session cookie.
  2. Scrape default Prometheus `0.0.4`: `curl -i -H "Authorization: Bearer obs-metrics-scrape-token-123" http://127.0.0.1:5194/metrics`.
  3. Scrape negotiated OpenMetrics `1.0.0`: `curl -i -H "Authorization: Bearer obs-metrics-scrape-token-123" -H "Accept: application/openmetrics-text; version=1.0.0" http://127.0.0.1:5194/metrics`. Restart Terminal C Worker afterward.
- **Expected results**:
  - Unauthenticated / wrong bearer token returns `401`; `bob`'s non-admin cookie returns `403`; `owner`'s admin cookie and valid `AGENTOS_METRICS_TOKEN` both return `200`.
  - Step 2 returns `Content-Type: text/plain; version=0.0.4; charset=utf-8` (without `# EOF`); Step 3 returns `Content-Type: application/openmetrics-text; version=1.0.0; charset=utf-8` ending with `# EOF\n`.
  - `agentos_runs_queued` is `2`, and `agentos_queue_oldest_age_seconds` reflects the ~`5`-second `runs.queued_at` age (not the 10-minute-old parent thread creation time!); quotes and backslashes in `connection` are escaped (`\"`, `\\`), and zero high-cardinality IDs appear in labels.
- **Evidence to record**: `401`/`403`/`200` responses, empty-queue `0` baseline vs. paused-Worker `queued=2` & `~5s` queue age, and Prometheus `0.0.4` vs. OpenMetrics `1.0.0` (`# EOF`) headers and bodies.

---

## OBS-06 — Standard OTLP JSON dual-file export (`traces.jsonl` + `logs.jsonl`), rotation, and fault isolation

- **Spec scenarios**:
  - *Export standard OTLP traces.jsonl and logs.jsonl with multi-process rotation and fault safety* (`observability`)
- **Prerequisites & role**: Restart Terminal B API and Terminal C Worker with `AGENTOS_OTEL_LOG_MAX_BYTES=12288` (`12 KB` to trigger rapid rollover) and `AGENTOS_OTEL_LOG_BACKUPS=2`.
- **Actions**:
  1. Execute 5 multi-turn tasks (including a retry/fallback turn and tool args containing `ghp_jsonlsecret999` and `Cookie: sid=secretcookie1`) plus 1 GitHub Channel poll returning `401`.
  2. List `$AGENTOS_OTEL_LOG_DIR` and validate every line of `traces.jsonl*` (must decode as OTLP `{"resourceSpans": [...]}` with `scopeSpans[0].spans[0].traceId` / `spanId`) and `logs.jsonl*` (must decode as OTLP `{"resourceLogs": [...]}` with `scopeLogs[0].logRecords[0].traceId` / `spanId` matching the corresponding span on run events, and empty on Channel/Worker daemon logs).
  3. Make `$AGENTOS_OTEL_LOG_DIR` and its `.jsonl` files read-only (`chmod 0400 "$AGENTOS_OTEL_LOG_DIR"/*.jsonl && chmod 0500 "$AGENTOS_OTEL_LOG_DIR"`), run one more task, confirm `completed` status in UI, and restore permissions with `chmod 0700 "$AGENTOS_OTEL_LOG_DIR" && chmod 0600 "$AGENTOS_OTEL_LOG_DIR"/*.jsonl` before cleanup.
- **Expected results**:
  - Strictly separated `traces.jsonl` (`.1`, `.2`) and `logs.jsonl` (`.1`, `.2`), bounded by `AGENTOS_OTEL_LOG_BACKUPS=2`.
  - 100% valid OTLP `resourceSpans` / `resourceLogs` JSON lines with correlated hex `traceId`/`spanId` and zero occurrences of `ghp_jsonlsecret999` or `secretcookie1`.
  - Simulated filesystem write failure never interrupts or fails user task execution.
- **Evidence to record**: Directory listing, decoded OTLP `resourceSpans` and `resourceLogs` sample pair with matching `traceId`/`spanId`, zero-match secret grep, and completed task under read-only log directory.
