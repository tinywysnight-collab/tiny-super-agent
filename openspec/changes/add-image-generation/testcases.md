# Built-in Gemini image generation acceptance

## Shared setup

Run against the service and Worker built for this change (on top of `add-native-model-protocols`) inside one dedicated disposable PostgreSQL schema in `agentos_test`, leaving `agentos_dev` and `agentos_uat` untouched.

1. **Provision, verify, and initialize a single isolated `agentos_test` schema without `eval` fallthrough**:
   - `Settings.environment()` (`src/agentos/store_types.py:163`) reads `AGENTOS_DB` and `AGENTOS_DB_SCHEMA` (defaulting to `agentos_dev / agentos` when unset). Do **not** use `AGENTOS_DB_URL` or `eval "$(...)"`. With `AGENTOS_TEST_DB_URL` explicitly exported in your shell to the `agentos_test` PostgreSQL URI (for example, `export AGENTOS_TEST_DB_URL="postgresql:///agentos_test"`), run one fail-closed Python bootstrap inside a `set -eu` subshell that validates `$IG_RUN_DIR` resides inside the system temporary root (never `.`, `cwd`, or a symlink), clears inherited `AGENTOS_DB*` / `AGENTOS_WORKER_*` variables, rejects missing/unset `AGENTOS_TEST_DB_URL`, verifies `dbname == "agentos_test"` and `Settings.environment()` target resolution **before** opening any connection or running DDL (printing zero DSNs, `Settings`, or secrets on failure), invokes `agentos init` inside that verified environment, and writes HMAC-sealed `$IG_RUN_DIR/env.json` and then `$IG_RUN_DIR/created_schema` (both `0600`) **only after** target verification and initialization succeed.
     ```sh
     IG_RUN_DIR="$(mktemp -d "${TMPDIR:-/tmp}/ig_run.XXXXXX")"
     chmod 700 "$IG_RUN_DIR"
     (
       set -eu
       unset AGENTOS_DB AGENTOS_DB_SCHEMA AGENTOS_DB_URL AGENTOS_CREDENTIAL_KEY AGENTOS_WORKER_ID AGENTOS_WORKER_TOKEN
       uv run python - "$IG_RUN_DIR" <<'PY'
     import hashlib
     import hmac
     import json
     import os
     import subprocess
     import sys
     import tempfile
     from pathlib import Path
     from uuid import uuid4

     import psycopg
     from cryptography.fernet import Fernet
     from psycopg import sql

     from agentos.db import (
         assert_test_database_dsn,
         extract_primary_schema,
         validate_identifier,
         with_search_path,
     )
     from agentos.store import Settings

     if len(sys.argv) < 2 or not sys.argv[1] or not sys.argv[1].strip():
         raise SystemExit("Refusing setup: run directory argument is required")
     raw_dir = Path(sys.argv[1])
     if raw_dir.is_symlink() or not raw_dir.is_dir():
         raise SystemExit("Refusing setup: run directory must be an existing non-symlink directory")
     run_dir = raw_dir.resolve(strict=True)
     allowed_roots = {
         Path(cand).resolve(strict=True)
         for cand in (tempfile.gettempdir(), "/tmp")
         if Path(cand).is_dir()
     }
     cwd_path = Path.cwd().resolve(strict=True)
     if (
         not any(root in run_dir.parents for root in allowed_roots)
         or run_dir == cwd_path
         or run_dir in cwd_path.parents
     ):
         raise SystemExit("Refusing setup: run directory must reside inside temporary directory")
     if (run_dir / "created_schema").exists() or (run_dir / "env.json").exists():
         raise SystemExit("Refusing setup: run directory already contains session markers")

     for stale in (
         "AGENTOS_DB",
         "AGENTOS_DB_SCHEMA",
         "AGENTOS_DB_URL",
         "AGENTOS_CREDENTIAL_KEY",
         "AGENTOS_WORKER_ID",
         "AGENTOS_WORKER_TOKEN",
     ):
         os.environ.pop(stale, None)

     raw_test_dsn = os.environ.get("AGENTOS_TEST_DB_URL", "").strip()
     if not raw_test_dsn:
         raise SystemExit("Refusing setup: AGENTOS_TEST_DB_URL must be explicitly set")
     try:
         root_info = assert_test_database_dsn(raw_test_dsn)
     except Exception:
         raise SystemExit("Refusing setup: invalid test database configuration") from None
     if root_info.get("dbname") != "agentos_test":
         raise SystemExit("Refusing setup: database name must be exact 'agentos_test'")

     schema = validate_identifier(f"test_ig_{uuid4().hex[:12]}")
     scoped_dsn = with_search_path(raw_test_dsn, schema)
     cred_key = Fernet.generate_key().decode()

     os.environ["AGENTOS_DB"] = scoped_dsn
     os.environ["AGENTOS_DB_SCHEMA"] = schema
     os.environ["AGENTOS_CREDENTIAL_KEY"] = cred_key
     try:
         resolved = Settings.environment()
         resolved_info = assert_test_database_dsn(resolved.database)
     except Exception:
         raise SystemExit("Refusing setup: resolved Settings validation failed") from None
     if (
         resolved_info.get("dbname") != "agentos_test"
         or resolved.schema != schema
         or extract_primary_schema(resolved.database) != schema
     ):
         raise SystemExit("Refusing setup: resolved Settings target mismatch")

     try:
         with psycopg.connect(raw_test_dsn, autocommit=True) as conn:
             row = conn.execute("SELECT current_database()").fetchone()
             if not row or row[0] != "agentos_test":
                 raise SystemExit("Refusing setup: connected database is not 'agentos_test'")
             conn.execute(sql.SQL("CREATE SCHEMA {s}").format(s=sql.Identifier(schema)))
     except SystemExit:
         raise
     except Exception:
         raise SystemExit("Refusing setup: schema provisioning failed") from None

     created_files: list[Path] = []
     try:
         subprocess.run([sys.executable, "-m", "agentos.main", "init"], env=dict(os.environ), check=True)
         seal_payload = json.dumps(
             [str(run_dir), schema, scoped_dsn, raw_test_dsn],
             separators=(",", ":"),
         ).encode("utf-8")
         seal = hmac.new(cred_key.encode("utf-8"), seal_payload, hashlib.sha256).hexdigest()
         metadata = {
             "AGENTOS_DB": scoped_dsn,
             "AGENTOS_DB_SCHEMA": schema,
             "AGENTOS_CREDENTIAL_KEY": cred_key,
             "AGENTOS_ROOT_TEST_DB": raw_test_dsn,
             "IG_CREATED_SCHEMA": schema,
             "IG_RUN_DIR": str(run_dir),
             "IG_INIT_OK": True,
             "IG_SEAL": seal,
         }
         # Write the readiness marker last. Never replace a pre-existing file.
         for name, content in (("env.json", json.dumps(metadata)), ("created_schema", schema)):
             path = run_dir / name
             fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
             created_files.append(path)
             with os.fdopen(fd, "w", encoding="utf-8") as fh:
                 fh.write(content)
     except (Exception, KeyboardInterrupt):
         # Roll back from local state even if a marker is missing or only partly written.
         incomplete = False
         for path in reversed(created_files):
             try:
                 path.unlink(missing_ok=True)
             except OSError:
                 incomplete = True
         try:
             with psycopg.connect(raw_test_dsn, autocommit=True) as cleanup_conn:
                 row = cleanup_conn.execute("SELECT current_database()").fetchone()
                 if not row or row[0] != "agentos_test":
                     raise RuntimeError("Unexpected cleanup target")
                 cleanup_conn.execute(
                     sql.SQL("DROP SCHEMA IF EXISTS {s} CASCADE").format(s=sql.Identifier(schema))
                 )
         except Exception:
             incomplete = True
         if incomplete:
             raise SystemExit(
                 f"Setup failed and cleanup is incomplete. Check agentos_test / {schema} and IG_RUN_DIR."
             ) from None
         raise SystemExit("Setup failed. The session files and test schema were rolled back.") from None
     dbname = resolved_info["dbname"]
     print(f"VERIFIED TARGET: {dbname} / {resolved.schema}")
     PY
     )
     ```
   - If setup fails after creating the schema, stop. Bootstrap removes only the files it created and drops only its own schema using the verified target held in memory. If cleanup is incomplete, record the reported schema name and check that session before retrying in a fresh directory. Never run teardown with partial markers.
   - For the Task 4.1 regression check, use file and database doubles to fail each session file on open, partial write and close. Record the schema used for creation and rollback, the surviving filenames and the launch count. Expect one matching rollback, no residual session files, no deletion of pre-existing files and zero launches. Also simulate a cleanup failure and verify the error identifies incomplete cleanup without exposing credentials.
   - Launch every subsequent API, Worker, and SQL/Python probe through the same verified `$IG_RUN_DIR/env.json` wrapper (refusing to start if `$IG_RUN_DIR` is invalid, `$IG_RUN_DIR/env.json` or `$IG_RUN_DIR/created_schema` is missing, or the HMAC-sealed `agentos_test / <created_schema>` cross-check fails):
     ```sh
     ig_exec() {
       uv run python - "$IG_RUN_DIR" "$@" <<'PY'
     import hashlib
     import hmac
     import json
     import os
     import re
     import sys
     import tempfile
     from pathlib import Path

     from agentos.db import (
         assert_test_database_dsn,
         extract_primary_schema,
         validate_identifier,
     )
     from agentos.store import Settings

     if len(sys.argv) < 3 or not sys.argv[1] or not sys.argv[1].strip():
         raise SystemExit("Refusing command: valid run directory and command are required")
     raw_dir = Path(sys.argv[1])
     cmd = sys.argv[2:]
     if raw_dir.is_symlink() or not raw_dir.is_dir():
         raise SystemExit("Refusing command: run directory must be an existing non-symlink directory")
     run_dir = raw_dir.resolve(strict=True)
     allowed_roots = {
         Path(cand).resolve(strict=True)
         for cand in (tempfile.gettempdir(), "/tmp")
         if Path(cand).is_dir()
     }
     cwd_path = Path.cwd().resolve(strict=True)
     if (
         not any(root in run_dir.parents for root in allowed_roots)
         or run_dir == cwd_path
         or run_dir in cwd_path.parents
     ):
         raise SystemExit("Refusing command: run directory must reside inside temporary directory")

     marker = run_dir / "created_schema"
     env_path = run_dir / "env.json"
     if (
         marker.is_symlink()
         or env_path.is_symlink()
         or not marker.is_file()
         or not env_path.is_file()
     ):
         raise SystemExit("Refusing command: verified agentos_test environment not initialized")

     try:
         expected_schema = validate_identifier(marker.read_text(encoding="utf-8").strip())
         saved = json.loads(env_path.read_text(encoding="utf-8"))
         scoped_dsn = str(saved["AGENTOS_DB"])
         saved_schema = str(saved["AGENTOS_DB_SCHEMA"])
         cred_key = str(saved["AGENTOS_CREDENTIAL_KEY"])
         root_dsn = str(saved["AGENTOS_ROOT_TEST_DB"])
         recorded_schema = str(saved["IG_CREATED_SCHEMA"])
         recorded_dir = str(saved["IG_RUN_DIR"])
         init_ok = saved.get("IG_INIT_OK") is True
         saved_seal = str(saved["IG_SEAL"])
     except Exception:
         raise SystemExit("Refusing command: corrupted verified session metadata") from None

     seal_payload = json.dumps(
         [str(run_dir), expected_schema, scoped_dsn, root_dsn],
         separators=(",", ":"),
     ).encode("utf-8")
     computed_seal = hmac.new(cred_key.encode("utf-8"), seal_payload, hashlib.sha256).hexdigest()
     if (
         not init_ok
         or not re.fullmatch(r"test_ig_[0-9a-f]{12}", expected_schema)
         or recorded_dir != str(run_dir)
         or saved_schema != expected_schema
         or recorded_schema != expected_schema
         or extract_primary_schema(scoped_dsn) != expected_schema
         or not hmac.compare_digest(computed_seal, saved_seal)
     ):
         raise SystemExit("Refusing command: session marker integrity mismatch")

     env = {
         k: v
         for k, v in os.environ.items()
         if k not in {"AGENTOS_DB_URL", "AGENTOS_WORKER_ID", "AGENTOS_WORKER_TOKEN"}
     }
     env["AGENTOS_DB"] = scoped_dsn
     env["AGENTOS_DB_SCHEMA"] = expected_schema
     env["AGENTOS_CREDENTIAL_KEY"] = cred_key
     os.environ.clear()
     os.environ.update(env)
     try:
         s = Settings.environment()
         info = assert_test_database_dsn(s.database)
         root_info = assert_test_database_dsn(root_dsn)
     except Exception:
         raise SystemExit("Refusing command: invalid verified target configuration") from None
     if (
         info.get("dbname") != "agentos_test"
         or root_info.get("dbname") != "agentos_test"
         or s.schema != expected_schema
         or extract_primary_schema(s.database) != expected_schema
     ):
         raise SystemExit("Refusing command: verified agentos_test schema mismatch")
     os.execvpe(cmd[0], cmd, env)
     PY
     }
     ```
   - Using `ig_exec`, seed four users in the isolated schema: primary workspace administrator `owner` (`ws='workspace'`, `admin=true`), invited primary workspace member `alice` (`ws='workspace'`, `admin=false`), uninvited primary workspace member `bob` (`ws='workspace'`, `admin=false`), and second-workspace administrator `foreign_owner` (`ws='ws_other'`, `admin=true`) with foreign `kind="image"` connection `Foreign Nano`.
   - At teardown (refusing unknown/empty directories and missing or mismatched markers before running any `DROP SCHEMA` or `shutil.rmtree`), drop **exclusively** the HMAC-verified schema recorded in `$IG_RUN_DIR/created_schema` and `$IG_RUN_DIR/env.json` on `agentos_test`:
     ```sh
     (
       set -eu
       uv run python - "$IG_RUN_DIR" <<'PY'
     import hashlib
     import hmac
     import json
     import re
     import shutil
     import sys
     import tempfile
     from pathlib import Path

     import psycopg
     from psycopg import sql

     from agentos.db import (
         assert_test_database_dsn,
         extract_primary_schema,
         validate_identifier,
     )

     if len(sys.argv) < 2 or not sys.argv[1] or not sys.argv[1].strip():
         raise SystemExit("Refusing teardown: run directory argument is required")
     raw_dir = Path(sys.argv[1])
     if raw_dir.is_symlink() or not raw_dir.is_dir():
         raise SystemExit("Refusing teardown: run directory must be an existing non-symlink directory")
     run_dir = raw_dir.resolve(strict=True)
     allowed_roots = {
         Path(cand).resolve(strict=True)
         for cand in (tempfile.gettempdir(), "/tmp")
         if Path(cand).is_dir()
     }
     cwd_path = Path.cwd().resolve(strict=True)
     if (
         not any(root in run_dir.parents for root in allowed_roots)
         or run_dir == cwd_path
         or run_dir in cwd_path.parents
     ):
         raise SystemExit("Refusing teardown: run directory must reside inside temporary directory")

     marker = run_dir / "created_schema"
     env_path = run_dir / "env.json"
     if (
         marker.is_symlink()
         or env_path.is_symlink()
         or not marker.is_file()
         or not env_path.is_file()
     ):
         raise SystemExit("Refusing teardown: missing verified session markers")

     try:
         schema = validate_identifier(marker.read_text(encoding="utf-8").strip())
         saved = json.loads(env_path.read_text(encoding="utf-8"))
         scoped_dsn = str(saved["AGENTOS_DB"])
         saved_schema = str(saved["AGENTOS_DB_SCHEMA"])
         cred_key = str(saved["AGENTOS_CREDENTIAL_KEY"])
         root_dsn = str(saved["AGENTOS_ROOT_TEST_DB"])
         recorded_schema = str(saved["IG_CREATED_SCHEMA"])
         recorded_dir = str(saved["IG_RUN_DIR"])
         init_ok = saved.get("IG_INIT_OK") is True
         saved_seal = str(saved["IG_SEAL"])
         root_info = assert_test_database_dsn(root_dsn)
         scoped_info = assert_test_database_dsn(scoped_dsn)
     except Exception:
         raise SystemExit("Refusing teardown: invalid or corrupted session metadata") from None

     seal_payload = json.dumps(
         [str(run_dir), schema, scoped_dsn, root_dsn],
         separators=(",", ":"),
     ).encode("utf-8")
     computed_seal = hmac.new(cred_key.encode("utf-8"), seal_payload, hashlib.sha256).hexdigest()
     if (
         not init_ok
         or not re.fullmatch(r"test_ig_[0-9a-f]{12}", schema)
         or recorded_dir != str(run_dir)
         or saved_schema != schema
         or recorded_schema != schema
         or extract_primary_schema(scoped_dsn) != schema
         or root_info.get("dbname") != "agentos_test"
         or scoped_info.get("dbname") != "agentos_test"
         or not hmac.compare_digest(computed_seal, saved_seal)
     ):
         raise SystemExit("Refusing teardown: session marker integrity mismatch")

     try:
         with psycopg.connect(root_dsn, autocommit=True) as conn:
             row = conn.execute("SELECT current_database()").fetchone()
             if not row or row[0] != "agentos_test":
                 raise SystemExit("Refusing teardown: connected database is not 'agentos_test'")
             conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {s} CASCADE").format(s=sql.Identifier(schema)))
     except SystemExit:
         raise
     except Exception:
         raise SystemExit("Refusing teardown: database schema drop failed") from None

     shutil.rmtree(run_dir)
     PY
     )
     ```
2. **Start controlled multi-protocol stub, API, and unmanaged Workers via `ig_exec`**:
   - Start `tests.protocol_stub`: `uv run python -m tests.protocol_stub --host 127.0.0.1 --port 18980` (serving `/openai/v1/...`, `/openai-backup/v1/...`, `/gemini-img/v1beta/models/...:generateContent`, `POST /__ctl/fault`, `POST /__ctl/release`, `POST /__ctl/reset`, and `GET /__ctl/state`).
   - Start the API (`ig_exec uv run agentos serve --port 5184`, binding `AGENTOS_HOST` default `127.0.0.1`) and one unmanaged Worker `worker-1` (`ig_exec uv run agentos worker`, which clears `AGENTOS_WORKER_ID` and `AGENTOS_WORKER_TOKEN` so `main.py` runs in local unmanaged mode without requiring a managed distribution token). Keep a second unmanaged Worker shell `worker-2` stopped until `IG-05` Step 2 explicitly launches it via `ig_exec uv run agentos worker`.
   - When real Gemini Nano Banana credentials (`gemini-2.5-flash-image` or `gemini-3-pro-image-preview`) are available, run a separate live verification pass in its own fresh `IG_RUN_DIR` (`test_ig_<12hex>`) and record token/digest receipts without secrets or raw base64.

## IG-01 — Configure Gemini image connections, lock historical version roles, and verify idle-DB invariants

Spec scenarios

- `model-connections` / Create a Gemini image connection and keep it separate from chat defaults
- `model-connections` / Reject unsupported image connection protocols or chat-role misbindings
- `postgresql-storage` / Upgrade thread_files size checks idempotently and keep database sessions idle during Gemini image calls

**Setup and roles**  `owner` (`admin`), `alice` (`member`), `foreign_owner` (`ws_other`), and pre-seeded `upload` (`1 MiB`), `generated` (`2 MiB`), and `export` (`2 MiB`) rows in `thread_files` inside the verified `test_ig_<12hex>` schema.

1. Run `Store.initialize_schema()` twice via `ig_exec` and inspect `pg_constraint` on `thread_files` plus `information_schema.columns` on `model_connection_revisions` (`kind`), `version_reasoning_policy` (`image_connection`, `max_image_calls`), and `runs` (`image_calls_reserved`). Also run the automated setup-guard checks verifying that unset `AGENTOS_TEST_DB_URL`, non-`agentos_test` DSNs (including `agentos_dev` and `other_test`), stale `AGENTOS_DB` with simulated creation/verification/`init` failure, tampered `created_schema`/`env.json` markers, empty/unknown/outside-temp teardown directories, and `?connect_timeout=5` query-parameter DSNs obey zero-DDL / zero-init / zero-launch / zero-`rmtree` fail-closed rules with zero leaked DSNs or secrets.
2. As `owner`, create chat default `Local Chat` (`kind="chat"`, `protocol="openai"`, `base_url="http://127.0.0.1:18980/openai/v1"`, `model="gpt-5.4"`, `input_media=["image", "pdf_text"]`, `default=true`), non-default chat connection `Backup Chat` (`kind="chat"`, `protocol="openai"`, `base_url="http://127.0.0.1:18980/openai-backup/v1"`, `model="gpt-5.4-mini"`, `input_media=[]`), and image connection `Nano Banana Studio` (`kind="image"`, `protocol="gemini"`, `base_url="http://127.0.0.1:18980/gemini-img"`, `model="gemini-2.5-flash-image"`, `input_media=[]`, `input_rate=0.30`, `cached_rate=0.075`, `output_rate=30.0`, `api_key="SYNTHETIC_IG_KEY_1"`). Rename `Nano Banana Studio` without resending `kind`, inspect `GET /api/models` as `owner` and `alice`, attempt `PUT /api/model-connections/{id}` as `alice` (expect HTTP 403), and verify Agent editor primary/fallback vs image connection dropdowns.
3. Verify invalid & historical-version `kind` guards:
   - Attempt creating/editing `kind="image"` with `protocol="openai"`, `protocol="anthropic"`, `default=true`, `input_media=["pdf"]`, `input_media=["pdf_text"]`, or `kind="video"`; attempt flipping default `Local Chat` to `kind="image"`; attempt creating an Agent with `Nano Banana Studio` as `model_connection` or `fallback_model_connection` (expect HTTP 422 on each).
   - Create Agent `IG01 Probe` v1 using `Backup Chat` as `fallback_model_connection` and `Nano Banana Studio` as `image_model_connection` (starting `Thread IG01-v1` and one Router-routed task bound via `Store.bind_route`), then update `IG01 Probe` to v2 clearing both `fallback_model_connection` and `image_model_connection`. Attempt flipping `Backup Chat` from `chat` to `image` and flipping `Nano Banana Studio` from `image` to `chat`, plus concurrent `PUT /api/model-connections/{id}` vs `POST /api/agents` requests. Confirm all conflicting flips return HTTP 422 (`connection_in_use_for_chat` / `connection_in_use_for_image`) and both direct and `bind_route` Runs pin `stage='image_gen'` accurately.
4. Queue `POST /__ctl/fault` `{"prefix": "/gemini-img", "kind": "hold", "hold_id": "ig01-idle"}`, send a text-to-image prompt on `Thread IG01-v1` so `worker-1` blocks awaiting `/gemini-img`, query `pg_stat_activity` (`WHERE datname = 'agentos_test' AND state = 'idle in transaction'`), edit `Nano Banana Studio`'s `output_rate` to `45.0` mid-call (and restore `30.0` after the check), then call `POST /__ctl/release` `{"hold_id": "ig01-idle"}` and inspect `run_model_bindings(stage='image_gen')` and `model_calls.price_revision`.

**Expected**  Both `initialize_schema()` runs succeed idempotently (`<= 5,242,880` B upload, `<= 15,728,640` B generated/export), and fail-closed setup checks execute `0` DDL and `0` `init`/process calls on invalid targets. `Nano Banana Studio` preserves `kind="image"` and `input_media=[]` across renames, exposes zero secrets, rejects `alice` mutations with 403, and appears only in `image_model_connection` pickers. Every invalid `protocol`, `default=true`, `pdf*` `input_media`, chat misbinding, or historical/concurrent `kind` flip returns HTTP 422. During `ig01-idle`, zero pooled PostgreSQL sessions stay `idle in transaction`, and the active Run remains pinned to its pre-edit `stage='image_gen'` revision (`output_rate=30.0`).

**Record**  Verified `agentos_test / test_ig_*` banner, `pg_constraint` definition, redacted `GET /api/models`, HTTP 403/422 codes, `pg_stat_activity` counts, and pinned `run_model_bindings` row.

## IG-02 — Grant image generation across Agent versions, verify wheel vs MCP reservations, and inspect context

Spec scenarios

- `agent-configuration` / Identify the tools available to a new Agent
- `agent-configuration` / Enable and preserve an image generation connection on an Agent version
- `agent-configuration` / Reject invalid image connection bindings and reserved tool-name collisions
- `agent-context` / Discover a deferred operation and a skill
- `agent-context` / Separate the built-in helper catalog from its parent
- `agent-context` / Discover mention_agent only in multi-Agent threads with system tools enabled
- `agent-context` / Discover generate_image only when an image connection is bound
- `agent-context` / Check context before delegating
- `agent-context` / Check time without a network connection
- `agent-context` / Inspect thread Agent roster, /shared/ root, and remaining hop allowance
- `agent-context` / Inspect bound image model, generated root, and remaining image call budget

**Setup and roles**  `owner` (`admin`), `alice` (`member`), `Foreign Nano` (`ws_other`), default `General Agent` (no `image_model_connection`), `Local Chat` (`input_media=["image", "pdf_text"]`), `Backup Chat` (`input_media=[]`), `Nano Banana Studio` (`kind="image"`), `@security-reviewer` and `@perf-reviewer` (no `image_model_connection`), an MCP server with 8 deferred operations (including one whose remote `name` is `generate_image`, stored as `mcp_<uid>`), a published wheel plugin declaring entry-point ID `generate_image` (verified with a managed test Worker token in an isolated plugin check), and a published text Skill.

1. On `General Agent` (no external grants), verify `len(SYSTEM_TOOL_NAMES) == 22` (`18` grouped + `4` automatic core), run `tool_search` and `current_time` (`UTC`, `Asia/Shanghai`, `Invalid/Zone` with `web` disabled), and emit forged `generate_image` tool calls in both parent and `general-purpose` child turns.
2. Create `Visual Designer` **v1** (`model_connection = Local Chat`, `fallback_model_connection = Backup Chat`, `image_model_connection = Nano Banana Studio`, `max_image_calls = 6`, the 8 MCP tools, the wheel, and the Skill) and immediately start **`Thread VD-v1`**. Next update only `Visual Designer`'s instructions (omitting `image_model_connection`, `fallback_model_connection`, and `max_image_calls`) to publish **v2**, and immediately start single-Agent **`Thread VD-v2-single`**, collision-prefixed **`Thread VD-v2-legacy`** (pre-seeded state file `/generated/note.txt` forcing `generated_root = /__agentos_generated_<hash>`), and multi-Agent **`Thread VD-v2-team`** (`@visual-designer`, active `@security-reviewer`, and removed `@perf-reviewer` at `hop_index = 1`). Next clear `image_model_connection: null` (keeping the `generate_image` wheel and `mcp_<uid>` MCP tool enabled!) to publish **v3** and start **`Thread VD-v3`**. Test `alice` `PUT /api/agents/{id}` (expect 403).
3. Test invalid saves (`image_model_connection` = `Local Chat`, unknown ID, or `Foreign Nano`; clearing `files_read` or `files_write` while keeping `image_model_connection`; `max_image_calls = 0` and `99`). Compare offered model wire names and receipts on **v2** (built-in `generate_image` + wheel `agentos_wheel_<sha256>` + MCP `mcp_<uid>` all enabled together) versus **v3** (`image_model_connection` cleared while wheel and MCP remain enabled, testing forged `generate_image` calls in both parent and `general-purpose` child scopes).
4. Execute `tool_search` and `context_info` on `Thread VD-v2-single`, `Thread VD-v2-legacy`, and `Thread VD-v2-team` (parent, `general-purpose` child, and `@security-reviewer` peer), verifying `tool_search` keeps deferred MCP tools at `callable_now: false` until after `read_file("/mcp-tools/main/.../SKILL.md")` + a subsequent model turn, generating 1 image on **v2** (`max_image_calls = 6` -> `remaining_image_calls = 5`), and confirming `Thread VD-v1` still executes built-in `generate_image` while `Thread VD-v3` rejects forged `generate_image`. Finally, publish `Visual Designer` **v4** re-binding `image_model_connection = Nano Banana Studio`, `fallback_model_connection = Backup Chat`, and **`max_image_calls = 8`** so subsequent cases (`IG-03`, `IG-04`, `IG-06`, `IG-07`) share a consistent `max_image_calls = 8` version while `Thread VD-v2-*` retains its pinned `v2` (`max_image_calls = 6`).

**Expected**  `SYSTEM_TOOL_NAMES` stays exact 22 (`18 + 4`) and offline `current_time` makes `0` HTTP requests. v2 preserves `image_model_connection` and `max_image_calls = 6` (`remaining_image_calls = 5` after 1 call), and v4 publishes `max_image_calls = 8` for later new threads. On v2, built-in `generate_image`, wheel `agentos_wheel_<sha256>`, and MCP `mcp_<uid>` (`remote_name="generate_image"`) expose three distinct wire names and attributable receipts. On unbound `General Agent` and `Thread VD-v3`, `generate_image` is absent from `_allowed_eager` in both parent and `general-purpose` scopes, so forged `generate_image` calls fail at `_check_dispatch` without invoking either built-in Gemini or external wheel/MCP tools (`0` executions). Deferred MCP operations unlock only on the turn after `read_file`; `context_info` reports `/__agentos_generated_<hash>/main/` on `VD-v2-legacy` and `/generated/main-<visual_designer_id>/` + `/shared/` + `@security-reviewer` (`remaining_hops = 2`) + `remaining_image_calls = 5` on `VD-v2-team` with zero secrets.

**Record**  v1–v4 `GET /api/agents` snapshots (`v1`/`v2` `max_image_calls=6`, `v3` `null`, `v4` `max_image_calls=8`), HTTP 403/422 codes, three-way wire-name/receipt table (`generate_image` vs `agentos_wheel_<sha256>` vs `mcp_<uid>`), parent/child forged-call rejections on v3, and `tool_search`/`context_info` outputs.

## IG-03 — Synthesize images from text across multimodal, `media_rejected` recovery, incompatible fallback, and text-only models

Spec scenarios

- `image-generation` / Generate a new image from a text prompt and inspect or export it
- `image-generation` / Allow text-only primary models to generate and export images with a disclosed visual-check notice

**Setup and roles**  `alice` (`member`), `Visual Designer` **v4** (primary `Local Chat` has `input_media=["image"]`, fallback `Backup Chat` has `input_media=[]`, `image_model_connection = Nano Banana Studio` with `input_media=[]`, `max_image_calls = 8`), and `Text-Only Producer` v1 (primary `Backup Chat` has `input_media=[]`, `image_model_connection = Nano Banana Studio` with `input_media=[]`, `max_image_calls = 8`).

1. In `Thread Synth-1` on `Visual Designer` v4, ask for a `16:9` `2K` architectural skyline cover, visual verification via `read_file`, and final export (also test valid ratios `"4:3"` and `"9:16"` from the 7-ratio allowlist). Inspect `/gemini-img` headers and JSON body (`responseModalities: ["TEXT", "IMAGE"]`, `imageConfig: {"aspectRatio": "16:9", "imageSize": "2K"}`, `contents[0].parts[-1].text`), checkpoint `ToolMessage` size, hydrated `/openai/v1` `read_file` turn, and exported file.
2. Exercise the two distinct post-`read_file` chat degradation paths on `Visual Designer` v4:
   - **(2a) One-shot `media_rejected` text-only recovery on primary `Local Chat`**: Arm `/openai/v1` (`count=1`) on the post-`read_file` chat turn with HTTP 400 `{"error":{"message":"Invalid image content block format"}}` so `MediaHydrationMiddleware` triggers `media_rejected` (`force_turn_text_only = True`), retries once on `/openai/v1` with the explicit text-only media omission notice, and finishes `export_file`.
   - **(2b) Incompatible cross-connection fallback (`media_fallback_incompatible`)**: In a separate turn after `read_file` on a generated PNG, arm `/openai/v1` with `503` (`count=3`) so chat attempts to fail over to text-only `Backup Chat` (`input_media=[]`). Inspect `/openai-backup/v1` request count and Run `error_code`.
3. In `Thread Synth-Text` on `Text-Only Producer`, ask for a `1:1` geometric badge and export. Inspect `visual_check_available` and the final reply.

**Expected**  Text-to-image succeeds with `Nano Banana Studio` `input_media=[]`, sending `x-goog-api-key` in headers, `responseModalities: ["TEXT", "IMAGE"]`, and valid `imageConfig` ratios, storing `/generated/main/<id>.png` with zero base64 in `ToolMessage`, and hydrating pixels on `read_file` in Step 1. In Step (2a), `/openai/v1` receives the one-shot text-only omission retry (`media_rejected` traced) and the reply discloses that pixel verification was unavailable while still exporting the PNG. In Step (2b), `/openai-backup/v1` receives **`0`** requests and the Run fails closed with `media_fallback_incompatible`. In Step 3, `Text-Only Producer` receives `visual_check_available: false`, exports cleanly, and never claims visual inspection.

**Record**  Redacted `/__ctl/state` `generationConfig` and headers, Step (2a) `media_rejected` event + omission notice vs Step (2b) `0` `/openai-backup/v1` requests + `media_fallback_incompatible`, and `Text-Only Producer` receipt.

## IG-04 — Enforce outbound reference-image permissions, ordered multi-image edits, and bidirectional roster producer isolation

Spec scenarios

- `image-generation` / Edit an uploaded attachment and refine the generated image across turns
- `image-generation` / Reject unauthorized, non-image, or malformed source_images before upstream dispatch
- `image-generation` / Enforce outbound media permission on the pinned image connection and isolate multi-Agent generated files

**Setup and roles**  `owner` (`admin`) and `alice` (`member`); `Visual Designer` **v4** (`max_image_calls = 8`) and `Brand Illustrator` v1 (`max_image_calls = 8`), both bound to `Nano Banana Studio` (initially `input_media=[]`); attachments `product.png` (SHA-256 `D_att`) and `notes.pdf`, plus `owner`'s separate thread containing `foreign.png` and one synthetically seeded unattributed row `orphan.png` (`role='generated'`, `scope='main'`, `run=NULL`) in `Thread Edit-1`.

1. **Outbound `input_media` gate & mid-run pinning**:
   - Attach `product.png` and `notes.pdf` in `Thread Edit-1` on `Visual Designer` v4 while `Nano Banana Studio` has `input_media=[]`. Have the Run call `generate_image(prompt="Place on oak desk", source_images=["/attachments/<att_png>/source.png"])`, hold so `owner` updates `Nano Banana Studio` to `input_media=["image"]` mid-run, retry `source_images` inside the same pinned Run, and then call text-only `generate_image(prompt="Oak desk background")`.
2. **Ordered multi-image `source_images` & `general-purpose` edits on `input_media=["image"]`**:
   - Start a new Run in `Thread Edit-1` (binding the `input_media=["image"]` revision):
     - Call 1 edits `source_images=["/attachments/<att_png>/source.png"]` -> `/generated/main/<gen_1>.png` (SHA-256 `D_gen1`, distinct from `D_att`).
     - Call 2 delegates to `general-purpose`, passing **two** ordered references `source_images=["/attachments/<att_png>/source.png", "/generated/main/<gen_1>.png"]` with `aspect_ratio="3:2"` -> `/generated/main/<gen_2>.png` (confirming `general-purpose` lacks `export_file`), after which parent `Visual Designer` reads and exports `/generated/main/<gen_2>.png`. Restart `worker-1` (`ig_exec uv run agentos worker`) and verify `/generated/main/<gen_1>.png` and `<gen_2>.png` remain readable.
3. **Single -> Multi -> Single-Agent roster transition & producer ownership (`main` + `main-<id>` + `run IS NULL`)**:
   - Invite `@brand-illustrator` into `Thread Edit-1` (2 active Agents): `@brand-illustrator` generates `/generated/main-<brand_id>/<gen_b1>.png`, while confirming `@brand-illustrator` is denied (`0` Gemini requests) on `Visual Designer`'s `/generated/main/<gen_1>.png` and unattributed `/generated/main/<orphan>.png`.
   - `@visual-designer` generates `/generated/main-<vd_id>/<gen_vd3>.png`, reads/edits its own `/generated/main/<gen_1>.png`, and is denied on `/generated/main-<brand_id>/<gen_b1>.png`.
   - Remove `@visual-designer` via `DELETE /api/threads/{thread}/agents/{vd_id}` so `@brand-illustrator` is the sole active Agent (`main_gen_scope` returns to `"main"`):
     - **Positive self-history check**: `@brand-illustrator` lists `/generated`, calls `read_file("/generated/main-<brand_id>/<gen_b1>.png")`, refines `source_images=["/generated/main-<brand_id>/<gen_b1>.png"]` -> `/generated/main/<gen_b2>.png`, and calls `export_file("/generated/main-<brand_id>/<gen_b1>.png")` and `export_file("/generated/main/<gen_b2>.png")`.
     - **Negative peer & unattributed check**: `@brand-illustrator` attempts `read_file`, `generate_image(source_images=[...])`, and `export_file` on `Visual Designer`'s `/generated/main/<gen_1>.png`, `/generated/main-<vd_id>/<gen_vd3>.png`, and unattributed `/generated/main/<orphan>.png`.
4. **Malformed & unauthorized `source_images` matrix**:
   - Test empty `prompt`, `4001`-char `prompt`, 5 `source_images`, `aspect_ratio="21:5"`, `size="16K"`, `/attachments/<att_pdf>/source.pdf`, `../secret.png`, exported snapshot ID, and foreign-thread `/attachments/<foreign>/source.png`.

**Expected**  Step 1 rejects both `source_images` attempts in the pinned `input_media=[]` Run with `image_input_not_enabled` (`0` requests, `0` slot charge) while allowing text-only generation. Step 2 verifies in `GET /__ctl/state` that Call 2 delivered `inline_data_digests == [D_att, D_gen1]` in exact caller order followed by `{"text": ...}` and `responseModalities: ["TEXT", "IMAGE"]`. In Step 3, after returning to single-Agent mode, `@brand-illustrator` retains full `ls` / `read_file` / `source_images` / `export_file` access to its own historical `main-<brand_id>/<gen_b1>.png` and new `main/<gen_b2>.png`, while every attempt against `@visual-designer`'s `main` / `main-<vd_id>` files or `run IS NULL` `orphan.png` fails closed (`0` Gemini requests). All Step 4 negative calls fail pre-dispatch with `0` requests and `0` slot charges.

**Record**  `image_input_not_enabled` receipts, `/__ctl/state` `inline_data_digests == [D_att, D_gen1]` + trailing text verification, post-removal positive `gen_b1` read/edit/export receipts, and negative peer + `orphan.png` + malformed zero-request counts.

## IG-05 — Verify `RunBudget.settle`, `extract_usage({"usage": ...})`, quota cooldowns, corrupt outputs, and hook-driven failover

Spec scenarios

- `image-generation` / Meter Gemini image generation tokens and enforce the per-run image call cap
- `image-generation` / Deduplicate replayed image generation calls across Worker failover and fence expired leases
- `image-generation` / Respect quota cooldowns and sanitize upstream safety or transport failures

**Setup and roles**  Create three dedicated Gemini `kind="image"` connections (`input_rate=0.30`, `cached_rate=0.075`, `output_rate=30.0`): `Nano Metered` (`/gemini-metered`), `Nano RateLimit` (`/gemini-ratelimit`), and `Nano Quota` (`/gemini-quota`), and three dedicated Agents: `Metered Designer` (`image_model_connection = Nano Metered`, `max_image_calls = 2`), `Resilient Designer` (`image_model_connection = Nano RateLimit`, `max_image_calls = 6`), and `Quota Designer` (`image_model_connection = Nano Quota`, `max_image_calls = 4`).

1. **Logical slots, `RunBudget.settle`, `extract_usage({"usage": ...})`, and `imageSize` strip preservation**:
   - In Run `M1` on `Metered Designer` (`max_image_calls = 2`):
     - Call 1 passes `aspect_ratio="3:2", size="2K"`; arm `/gemini-metered` (`count=1`) with HTTP 400 `{"error":{"code":400,"message":"Invalid argument: imageSize is not supported","status":"INVALID_ARGUMENT"}}`, followed by `200` PNG with `usageMetadata={"promptTokenCount": 200, "cachedContentTokenCount": 100, "candidatesTokenCount": 150, "thoughtsTokenCount": 250}`.
     - Call 2 dispatches parallel parent + `general-purpose` `generate_image` calls competing for the 1 remaining slot (winner receives `usageMetadata={"promptTokenCount": 120}` omitting output/cache keys), after which parent exports Image 1.
   - In independent Run `M2` on `Metered Designer`, inject generic HTTP 400 `{"error":{"code":400,"message":"Invalid prompt syntax","status":"INVALID_ARGUMENT"}}` (`0` retries = `1` physical request), and in independent unit/harness checks verify both pre-send cancellation (`dispatched=False`) and initial `RunBudget` `max_model_calls` exhaustion leave `runs.image_calls_reserved == 0` and `run_model_requests == 0`.
2. **Deterministic failover & lease-fencing verification (using Task `2.3` hooks + 120s lease backdate)**:
   - **(2a) Post-commit, pre-`ToolMessage` crash replay (Run `F1`)**: Run `worker-1` on Run `F1` with `_after_commit_hook` terminating `worker-1` immediately after the atomic 5-write commit transaction (`thread_files` + `model_calls` + `tool_effects` + `tool_calls` + `runs.active_checkpoint_ref`) and **before** LangGraph writes the `ToolMessage` checkpoint. Backdate `UPDATE runs SET lease_until = EXTRACT(EPOCH FROM clock_timestamp()) - 1 WHERE id = '<F1_id>'` via `ig_exec`, start `worker-2` (`ig_exec uv run agentos worker`) to reclaim and finish Run `F1`, then **stop `worker-2` and restart a clean `worker-1`** before Step (2b).
   - **(2b) In-flight lease loss & late upstream response (Run `F2`)**: Hold `worker-1` on Run `F2` inside `/gemini-metered` (`hold_id="inflight-late"`) with `_pause_renewal_hook` (or `kill -STOP <worker1_pid>`), backdate `runs.lease_until` past expiry on Run `F2`, and start `worker-2` so `worker-2` claims a new `runs.lease` and **completes** `generate_image`. **Before** releasing `inflight-late`, query PostgreSQL on Run `F2` and record `worker-2`'s single committed result (`thread_files` count = `1` with digest `D_w2`, `tool_effects` count = `1`, `model_calls` image-call count = `1`). **Then** resume `worker-1` (`kill -CONT <worker1_pid>`) and call `POST /__ctl/release` `{"hold_id": "inflight-late"}` so `worker-1` receives its distinct late PNG payload, re-query Run `F2` to verify `worker-1` added **`0` additional** rows (totals remain `1` `thread_files` row with digest `D_w2`, `1` `tool_effects` row, and `1` image `model_calls` row), and finally **stop `worker-2` and restart a clean `worker-1`**.
   - **(2c) Standalone mid-lock pre-commit wall-clock expiry (Run `F3`, no takeover Worker)**: On independent Run `F3`, execute `_before_commit_hook` advancing `lease_until` past `time.time()` after `_lock_and_check_lease` and the 5 SQL writes execute inside the transaction but before commit, verifying `_ExpiredRunLeaseError` rolls back the entire transaction so Run `F3` has **`0` total** `thread_files`, `tool_effects`, image `model_calls`, and completed `generate_image` `tool_calls` rows.
3. **Billed `IMAGE_SAFETY`, billed corrupt bytes, per-minute `429` vs daily-quota `429`, and recovery**:
   - On `Resilient Designer` (`Nano RateLimit`), sequentially inject:
     - (a) HTTP `200` `IMAGE_SAFETY` (no image part) with `usageMetadata={"promptTokenCount": 100, "cachedContentTokenCount": 0, "candidatesTokenCount": 40}`;
     - (b) HTTP `200` corrupt non-PNG bytes (`b"NOT_A_PNG"`) declared as `image/png` with `usageMetadata={"promptTokenCount": 90, "cachedContentTokenCount": 0, "candidatesTokenCount": 30}`;
     - (c) HTTP `429` `RESOURCE_EXHAUSTED` `"Resource exhausted: requests per minute rate limit exceeded"`;
     - (d) a clean follow-up `generate_image` + `export_file` recovery turn.
   - On `Quota Designer` (`Nano Quota`), inject HTTP `429` `RESOURCE_EXHAUSTED` `"Quota exceeded for daily limit and billing plan"` on `worker-1`, then run a second task on `worker-2` (confirming `model_recovery.blocked` skips `Nano Quota` with `0` HTTP requests and `0` `image_calls_reserved` charge while conversational `Local Chat` stays uncooled).

**Expected**  In Step 1, Call 1 charges `1` logical `image_calls_reserved` slot and `2` physical `run_model_requests` (with `/__ctl/state` confirming Attempt 2 stripped only `imageSize` while preserving `responseModalities: ["TEXT", "IMAGE"]`, `imageConfig: {"aspectRatio": "3:2"}`, and `contents`) and records `1` `model_calls` row (`input=200`, `cached_input=100`, `output=400`, `estimated_usd=0.0120375` attributed to `Nano Metered`); Call 2 grants slot `2` to one caller (`input=120`, `output=NULL`, `cached_input=NULL`, `partial=true`, `cache_partial=true`) and returns `image_call_limit_reached` (`0` requests) to the concurrent loser while exporting Image 1 cleanly; generic 400 makes `1` request and unsent/`RunBudget`-rejected attempts charge `0` slots. In Step 2: (2a) on Run `F1`, `worker-2` re-enters `generate_image`, hits `tool_effects`, and sends `0` extra Gemini requests with `image_calls_reserved` unchanged; (2b) on Run `F2`, `worker-2` commits `1` valid result (`D_w2`) before release, and releasing `worker-1`'s late response adds **`0` additional** `thread_files`, `tool_effects`, or image `model_calls` rows (totals stay `1` / `1` / `1` with digest `D_w2`); (2c) on Run `F3`, mid-lock expiry rolls back completely with **`0` total** committed `thread_files`, `tool_effects`, image `model_calls`, and completed `generate_image` `tool_calls` rows. In Step 3, both `IMAGE_SAFETY` (`image_safety_blocked`) and corrupt bytes (`invalid_generated_image`) record their billed `model_calls` rows while writing `0` `thread_files` or `tool_effects` rows and leaking zero raw bytes or secrets; per-minute `429` writes `0` `model_cooldowns` rows and recovers on (d); quota `429` cools only `Nano Quota`.

**Record**  `runs.image_calls_reserved`, `run_model_requests`, `model_calls`, `GET /api/usage` (`400` output tokens, `0.0120375` USD, `Nano Metered` attribution), Attempt 2 `imageConfig` diff, Run `F1` zero-replay count, Run `F2` pre-release (`1/1/1`, `D_w2`) vs post-late-release (`1/1/1`, `0` added rows) comparison, Run `F3` `0`-total rollback check, corrupt-image zero-file + billed-usage check, and `model_cooldowns` comparison.

## IG-06 — Deliver `15 MiB` generated images and enforce `role='export'`-only inline preview boundaries

Spec scenarios

- `thread-files` / Turn a data attachment into a downloadable report
- `thread-files` / Deny a protected export and retry with a working file
- `thread-files` / Export a collaborative /shared/ report after peer edits
- `thread-files` / Export a high-resolution generated image up to 15 MiB while keeping uploads at 5 MiB
- `thread-files` / Preview and download an exported thread image safely

**Setup and roles**  `owner`, invited `alice`, uninvited `bob`, and `foreign_owner` (`ws_other`); `Visual Designer` **v4** (`Nano Banana Studio` with `input_media=["image"]`, `max_image_calls = 8`).

1. **Exact `5 MiB` upload & text export boundaries**:
   - Upload an exact `5,242,880`-byte (`5 MiB`) PNG (`upload_5m.png`) and attempt a `5,242,881`-byte (`5 MiB + 1 B`) PNG via `POST /api/uploads`.
   - Attach `upload_5m.png` and an `A,7` / `B,11` CSV in `Thread Files-1` (inviting `alice` via `POST /api/threads/{thread}/members`), have `@visual-designer` and `@security-reviewer` collaborate on `/shared/summary.md` (`18`), deny a protected `/skills/...` export and a `>5 MiB` working text export (`export_too_large`), and export `/shared/summary.md` before editing `/shared/summary.md` again.
2. **Exact `15 MiB` generated & `apply_patch_tool.py` export boundaries**:
   - Configure `/gemini-img` sequentially to return: (a) an `8 MiB` lossless `2K` PNG (`gen_8m` -> `exp_8m`), (b) an exact `15,728,640`-byte (`15 MiB`) valid PNG (`gen_15m` -> `exp_15m`), (c) an unexported `1 MiB` generated PNG (`gen_unexported`), (d) a `15,728,641`-byte (`15 MiB + 1 B`) PNG payload, and (e) a small-byte PNG header exceeding `MAX_IMAGE_PIXELS`.
3. **Role-aware `?disposition=inline` matrix & reproducible access revocation**:
   - As `alice`, verify `exp_8m` and `exp_15m` inline thumbnails, click-to-zoom preview, and downloads in the browser, checking SHA-256 parity across `generated` -> `export` -> download, and inspect `GET /api/threads/{thread}/files/{id}?disposition=inline` headers on `exp_8m` (`role='export'`, PNG), `upload_5m.png` (`role='upload'`, PNG), `gen_unexported` (`role='generated'`, PNG), and `/shared/summary.md` (`role='export'`, Markdown).
   - Test unauthorized access as uninvited `bob` and `foreign_owner` (`ws_other`), and test revoked access both by deleting `alice`'s membership row (`DELETE FROM task_members WHERE task = <task_id> AND member = (SELECT id FROM users WHERE ws = 'workspace' AND username = 'alice')` via `ig_exec`) and on a Channel-backed thread after removing `alice`'s repository mapping from `AGENTOS_CHANNEL_MAP`.

**Expected**  `5,242,880`-byte upload succeeds while `5,242,881`-byte upload (`413 upload_too_large`) and `>5 MiB` text exports (`export_too_large`) fail; `/shared/summary.md` retains `18` bytes. Both `8 MiB` and exact `15,728,640`-byte generated PNGs persist and export via `apply_patch_tool.py` with identical SHA-256 digests, while `15,728,641`-byte and `>MAX_IMAGE_PIXELS` payloads fail with zero rows. Only `role='export'` PNG/JPEG returns `Content-Disposition: inline` (with `Content-Security-Policy` sandbox, `nosniff`, `private, no-store`); `role='upload'` `upload_5m.png` and Markdown exports force `Content-Disposition: attachment`; `gen_unexported`, `bob`, `foreign_owner`, and revoked `alice` all return HTTP 404.

**Record**  Boundary status codes, SHA-256 parity table, response headers across `export` PNG vs `upload` PNG vs `export` Markdown, and HTTP 404 checks across `generated`, `bob`, `foreign_owner`, and revoked `alice`.

## IG-07 — Publish the image-gen Skill and verify bilingual preview and controls

Spec scenarios

- `image-generation` / Publish and follow the standard image-gen Skill workflow
- `interface-localization` / Switch languages while configuring an image connection and previewing an exported image

**Setup and roles**  `owner` (`admin`) and invited `alice` (`member`); `Visual Designer` **v4** (`image_model_connection = Nano Banana Studio` with `input_media=["image"]`, `max_image_calls = 8`); ZIP archive built from `examples/image-gen/`.

1. As `owner`, preview and publish the `examples/image-gen/` ZIP on Skills. Pin the Skill onto `General Agent` (no `image_model_connection`) and verify `tool_search` and forged `generate_image` calls still grant zero image capability, then pin the Skill onto `Visual Designer` (creating **v5**, preserving `image_model_connection = Nano Banana Studio` and `max_image_calls = 8`).
2. In a new thread on `Visual Designer` v5 (inviting `alice`), attach a sample banner PNG and ask in Simplified Chinese to refine its background lighting and deliver the verified banner. Confirm in Trace Explorer that `Visual Designer` reads `/skills/main/image-gen/SKILL.md`, invokes `generate_image` with `source_images`, checks the generated PNG via `read_file`, and publishes it with `export_file`.
3. Open Model Connections (editing a `kind="image"` form with unsaved inputs) and Agent Configuration as `owner`, and open the thread's exported PNG zoom modal with an unsent reply draft as `alice`. Switch interface language between English and Simplified Chinese and back on both screens, then run the `Shared setup` Step 1 teardown snippet to drop exclusively `$IG_RUN_DIR/created_schema` on `agentos_test` and remove `$IG_RUN_DIR`.

**Expected**  `examples/image-gen/` previews and publishes cleanly as an immutable Skill release, guides `read_file` (Skill) -> `generate_image` -> `read_file` (`/generated/...`) -> `export_file` without widening authority on unbound Agents, and all `kind` controls, Agent image settings, progress/error notices, zoom modal controls, and Download buttons localize immediately in place while preserving unsaved inputs, open previews, filenames, and unsent drafts, leaving `0` leftover session schemas after teardown.

**Record**  Published Skill digest, Trace Explorer tool sequence, English/Simplified Chinese state preservation checks, and session-schema teardown check.
