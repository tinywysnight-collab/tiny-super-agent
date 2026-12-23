# Manual End-to-End Casebook: Consolidate Current Specifications and Repository Guides

Use this casebook from the repository root (`release/baseline` or an isolated worktree) to verify that the consolidated specifications, top-level engineering guides, and repository root remain internally consistent, strictly valid under OpenSpec, aligned with runtime permissions and checkpoint/model-binding invariants, and free of clean-checkout broken links or tracked review handoff clutter.

---

## Case `CS-01`: Verify main-spec terminology, model-binding & admin-role invariants, and strict OpenSpec validation

- **Spec scenarios**:
  - `task-conversations`: `Record Watchdog pause and child early-return end reasons in the execution log`, `Inspect framework file tools and actual subagent execution`, `PostgreSQL contention during queue or lease operations`, `Change the model while a turn is active`, `Change the inherited default`, `Inspect offloaded evidence, early small tool receipts, and long outputs`, `Ephemeral tail budget and context-window notice leaves stable prefix unmodified`, `Confirm or decline a new title`
  - `http-mcp-connections`: `Replace the Worker during consent`, `Read a delegated reply in the parent thread`
  - `agent-context`: `Separate the built-in helper catalog from its parent`
  - `agent-configuration`: `Save and retrieve Agent reasoning and API compatibility settings`, `Preserve existing reasoning settings when omitted from an Agent update`, `Save and preserve optional Agent run limits and fallback connection`
  - `workspace-branding`: `Save a model against the deployed Agent definition API`
- **Prerequisites & role**: Clean repository checkout or worktree with `openspec` CLI, `uv`, and `AGENTOS_TEST_DB_URL` (`postgresql:///agentos_test`) available. Works in **both** the pre-archive active layout (`openspec/changes/consolidate-current-specs`) and the post-archive layout (`openspec/changes/archive/*-consolidate-current-specs`).
- **Concrete inputs**: Active or archived `consolidate-current-specs/specs/*/spec.md`, all 21 main specifications under `openspec/specs/*/spec.md`, and deterministic disposable-schema checks using `tests/test_multi_agent_threads.py`, `tests/test_reasoning_policy.py`, and `tests/test_plugin_api.py`.
- **Numbered actions**:
  1. **Single-layout-counted, fail-fast strict OpenSpec validation (`R-06`, `R-07`)**: Run inside a `set -eu` subshell so interactive shells without `set -e` still abort immediately with a non-zero exit code on any directory-count, active-delta, or main-spec validation failure before reaching the separate `--all` diagnostic. Count both `openspec/changes/consolidate-current-specs` and all `openspec/changes/archive/*-consolidate-current-specs` matches together and require their combined count to equal `1` (rejecting missing, coexisting active+archived, or duplicate-archive layouts):
     ```sh
     (
       set -eu
       set +o nomatch 2>/dev/null || true
       found=0
       active=0
       CHANGE_DIR=""
       if [ -e openspec/changes/consolidate-current-specs ]; then
         [ -d openspec/changes/consolidate-current-specs ] || { echo "FAIL: active path is not a directory"; exit 1; }
         found=$((found + 1))
         active=1
         CHANGE_DIR="openspec/changes/consolidate-current-specs"
       fi
       for candidate in openspec/changes/archive/*-consolidate-current-specs; do
         if [ -e "$candidate" ]; then
           [ -d "$candidate" ] || { echo "FAIL: archive path is not a directory: $candidate"; exit 1; }
           found=$((found + 1))
           CHANGE_DIR="$candidate"
         fi
       done
       if [ "$found" -ne 1 ]; then
         echo "FAIL: expected exactly 1 active or archived consolidate-current-specs directory, found $found"
         exit 1
       fi
       [ -d openspec/specs ] || { echo "FAIL: missing openspec/specs"; exit 1; }
       [ -d "$CHANGE_DIR/specs" ] || { echo "FAIL: missing $CHANGE_DIR/specs"; exit 1; }
       if [ "$active" -eq 1 ]; then
         openspec validate consolidate-current-specs --strict || exit 1
       fi
       openspec validate --specs --strict || exit 1
       openspec validate --all --strict || true
     )
     ```
  2. **Self-contained exit-code-checked grep for retired active-runtime terms (`R-07`)**: Resolve the same unique `CHANGE_DIR` (`found == 1`), run `grep` across `openspec/specs/` and `"$CHANGE_DIR/specs/"`, and require **exact exit code `1`** (zero matches with all target directories readable; exit code `0` for unintended matches or exit code `2` for missing/unreadable paths MUST fail):
     ```sh
     (
       set -eu
       set +o nomatch 2>/dev/null || true
       found=0
       CHANGE_DIR=""
       for candidate in openspec/changes/consolidate-current-specs openspec/changes/archive/*-consolidate-current-specs; do
         if [ -e "$candidate" ]; then
           [ -d "$candidate" ] || exit 1
           found=$((found + 1))
           CHANGE_DIR="$candidate"
         fi
       done
       [ "$found" -eq 1 ] || { echo "FAIL: expected exactly 1 consolidate-current-specs directory, found $found"; exit 1; }
       [ -d openspec/specs ] || { echo "FAIL: missing openspec/specs"; exit 1; }
       [ -d "$CHANGE_DIR/specs" ] || { echo "FAIL: missing $CHANGE_DIR/specs"; exit 1; }
       set +e
       /usr/bin/grep -rn -i -E "Scenario: SQLite contention|partially-reported indicators|blocked specialist|in a specialist subagent|in-process specialist subagent|delegated specialist|Separate a specialist catalog|lossless one-time migration from legacy SQLite" openspec/specs/ "$CHANGE_DIR/specs/"
       rc=$?
       set -e
       [ "$rc" -eq 1 ] || exit 1
     )
     ```
  3. Inspect `openspec/specs/postgresql-storage/spec.md` and `openspec/specs/web-search/spec.md` lines 1–8 (`## Purpose`) and confirm historical read-only compatibility clauses in `openspec/specs/agent-configuration/spec.md`, `openspec/specs/postgresql-storage/spec.md`, and `openspec/specs/http-mcp-connections/spec.md` remain intact.
  4. **Verify behavioral invariants in isolated disposable `agentos_test` schemas (`R-03`, `R-04`)**:
     - **4a. Parked `mention_agent(wait=true)` + mixed question `v1 -> v2` model-binding preservation across both arrival orders (`R-03`)**:
       First run the existing early/late barrier ordering tests (`2` items):
       ```sh
       AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run pytest tests/test_multi_agent_threads.py -k "test_peer_barrier_lifecycle and (early or late)" -q
       ```
       Because `test_peer_barrier_lifecycle` exercises arrival ordering without switching models mid-wait, also run the following isolated disposable-schema check covering **both** `"early"` (member answers before peer finishes) and `"late"` (peer finishes before member answers) while an administrator edits `@architect` from connection `v1` (`model-v1`) to `v2` (`model-v2`) during the parked wait:
       ```sh
       PYTHONPATH=src:tests AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python -c '
       import asyncio, json, os, httpx
       from cryptography.fernet import Fernet
       from pg_harness import temporary_test_schema
       from test_multi_agent_threads import _create_agent, _login_client, _reply, _tool_call
       from agentos.runtime import ChatModel, Worker
       from agentos.store import Settings, Store, uid

       os.environ.setdefault("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())

       async def verify_order(order: str) -> None:
           with temporary_test_schema(prefix=f"test_r03_{order}") as (_schema, dsn):
               store = Store(Settings(dsn, password="testing-secret"))
               try:
                   store.initialize()
                   admin = _login_client(store, "owner")
                   c1 = admin.post("/api/model-connections", json={"name": "C1", "base_url": "https://m.example/v1", "model": "model-v1", "default": True}).raise_for_status().json()
                   c2 = admin.post("/api/model-connections", json={"name": "C2", "base_url": "https://m.example/v1", "model": "model-v2"}).raise_for_status().json()
                   arch = _create_agent(admin, "Architect", model_connection=c1["id"])
                   peer = _create_agent(admin, "Reviewer", model_connection=c1["id"])
                   task = admin.post("/api/tasks", json={"text": "Start design", "agent_id": arch["id"], "request_id": uid()}).raise_for_status().json()
                   turl = "/api/threads/" + task["thread_id"]
                   admin.post(turl + "/agents", json={"agent_id": peer["id"]}).raise_for_status()
                   models_seen: list[str] = []

                   def respond(req: httpx.Request) -> httpx.Response:
                       body = json.loads(req.content)
                       models_seen.append(body["model"])
                       if len(models_seen) == 1:
                           call = _tool_call("mention_agent", {"handles": ["reviewer"], "prompt": "review", "wait": True}, "p1")
                           call["tool_calls"] += _tool_call("ask_user", {"text": "City?"}, "q1")["tool_calls"]
                           return _reply(call)
                       return _reply({"content": f"Done-{len(models_seen)}"})

                   async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
                       worker = Worker(store, ChatModel(http), None)
                       assert await worker.once()  # Architect turn 1 on model-v1 -> parks in awaiting_children
                       admin.put("/api/agents/" + arch["id"], json={"name": "Architect", "instructions": "Assist carefully.", "tools": [], "model_connection": c2["id"]}).raise_for_status()
                       if order == "late":
                           assert await worker.once()  # Reviewer finishes first
                       qs = admin.get(turl).raise_for_status().json()["pending_questions"]
                       assert len(qs) == 1
                       admin.post(turl + "/messages", json={"question_id": qs[0]["question_id"], "text": "Shanghai", "request_id": uid()}).raise_for_status()
                       if order == "early":
                           assert await worker.once()  # Reviewer finishes second
                       assert await worker.once()      # Architect single continuation resumes on model-v1
                       assert not await worker.once()  # No duplicate continuation
                       assert models_seen == ["model-v1", "model-v1", "model-v1"], (order, models_seen)
                       admin.post(turl + "/messages", json={"text": "@architect Next turn", "request_id": uid()}).raise_for_status()
                       assert await worker.once()      # Independent turn resolves model-v2
                       assert models_seen == ["model-v1", "model-v1", "model-v1", "model-v2"], (order, models_seen)
               finally:
                   store.close()

       for mode in ("early", "late"):
           asyncio.run(verify_order(mode))
       print("Verified R-03 early and late parked continuations stay on v1 and next turn resolves v2.")
       '
       ```
     - **4b. Administrator-only Agent reasoning/limit mutations vs member read-only field inspection (`R-04`)**:
       Run the existing lifecycle and admin-boundary tests:
       ```sh
       AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run pytest tests/test_reasoning_policy.py::test_agent_reasoning_fallback_and_harness_limits_lifecycle tests/test_plugin_api.py::test_workspace_admin_boundaries_and_sanitized_plugin_summaries -q
       ```
       Then verify directly in an isolated disposable schema that an ordinary member (`admin=False`) reads the exact saved `api_compatibility`, `reasoning_enabled`, `reasoning_effort`, `fallback_model_connection`, and `harness_limits` values on `GET /api/agents` and that `403` `POST`/`PUT` rejections leave `version` and fields unchanged:
       ```sh
       PYTHONPATH=src:tests AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python -c '
       import os
       from cryptography.fernet import Fernet
       from fastapi.testclient import TestClient
       from pg_harness import temporary_test_schema
       from agentos.api import create_app
       from agentos.store import Settings, Store

       os.environ.setdefault("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
       with temporary_test_schema(prefix="test_r04_role") as (_schema, dsn):
           store = Store(Settings(dsn, password="testing-secret"))
           try:
               store.initialize()
               store.add_member("member", "testing-secret")
               with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as api:
                   assert api.post("/api/login", json={"username": "owner", "password": "testing-secret"}).json()["admin"] is True
                   c1 = api.post("/api/model-connections", json={"name": "P", "base_url": "https://p.example/v1", "model": "m1", "default": True}).raise_for_status().json()
                   c2 = api.post("/api/model-connections", json={"name": "B", "base_url": "https://b.example/v1", "model": "m2"}).raise_for_status().json()
                   limits = {"max_input_tokens": 500000, "max_model_calls": 40, "max_run_seconds": 600}
                   ag = api.post("/api/agents", json={"name": "Reasoner", "instructions": "Check.", "tools": [], "model_connection": c1["id"], "fallback_model_connection": c2["id"], "api_compatibility": "openai", "reasoning_enabled": True, "reasoning_effort": "low", "harness_limits": limits}).raise_for_status().json()
                   assert ag["version"] == 1
                   assert api.post("/api/login", json={"username": "member", "password": "testing-secret"}).json()["admin"] is False
                   visible = next(item for item in api.get("/api/agents").raise_for_status().json() if item["id"] == ag["id"])
                   assert (visible["version"], visible["api_compatibility"], visible["reasoning_enabled"], visible["reasoning_effort"], visible["fallback_model_connection"], visible["harness_limits"]) == (1, "openai", True, "low", c2["id"], limits)
                   r_post = api.post("/api/agents", json={"name": "Rogue", "instructions": "No.", "tools": [], "reasoning_enabled": True})
                   r_put = api.put("/api/agents/" + ag["id"], json={"name": "Reasoner", "instructions": "Tamper.", "tools": [], "reasoning_effort": "high"})
                   assert r_post.status_code == 403 and r_post.json()["error"] == "access_denied"
                   assert r_put.status_code == 403 and r_put.json()["error"] == "access_denied"
                   after = next(item for item in api.get("/api/agents").raise_for_status().json() if item["id"] == ag["id"])
                   assert after["version"] == 1 and after["reasoning_effort"] == "low" and after["harness_limits"] == limits
           finally:
               store.close()
       print("Verified R-04 admin save, member GET field visibility, and 403 version immutability.")
       '
       ```
- **Observable expected results**:
  - `openspec validate consolidate-current-specs --strict` (when active) and `openspec validate --specs --strict` exit `0` (`21 passed, 0 failed`, `0` warnings); `openspec validate --all --strict` is recorded separately.
  - Step 2 `grep` returns exact exit code `1` (`0` matches, `0` missing-path errors).
  - Step 4a passes both `test_peer_barrier_lifecycle` (`2 passed`) and the `early`/`late` `v1 -> v2` switch verification; Step 4b passes both pytest nodes (`2 passed`) and confirms member `GET /api/agents` field visibility plus unchanged `version == 1` after `403` `POST`/`PUT`.
- **Evidence to record**: Exact validation command outputs (including separate `--all` summary), `grep` exit code `1`, and pytest + disposable-schema verification outputs.

---

## Case `CS-02`: Verify clean-checkout links, offline-vs-CLI import admission docs, per-path ignore rules, and top-level index cleanup

- **Spec scenarios**: Repository documentation and workspace hygiene alignment (`AGENTS.md`, `README.md`, `docs/KUBERNETES.md`, `.gitignore`, Git index cleanup).
- **Prerequisites & role**: Maintainer or reviewer inspecting the repository root after Apply (never staging or deleting any active review-cycle handoff file).
- **Concrete inputs**: `AGENTS.md`, `README.md`, `GUIDELINE.md`, `docs/DATABASE.md`, `docs/KUBERNETES.md`, `testcases/README.md`, `examples/timezone_tool/pyproject.toml`, `.gitignore`, and `tests/test_kubernetes.py`.
- **Numbered actions**:
  1. **Clean-checkout relative link check + non-document negative control (`R-01`)**: Project all tracked and non-ignored untracked files (`(git ls-files -c -o --exclude-standard) \ (git ls-files -d)`, which includes newly published `testcases/consolidate-current-specs.md` even before `git add` while excluding gitignored `DISCUSSIONS.md` and root handoff files) into a temporary directory. Verify that all relative links across the 6 Markdown guides resolve with `DISCUSSIONS.md` absent, and then remove `examples/timezone_tool/pyproject.toml` (a pure link target referenced from `README.md`, not one of the 6 scanned Markdown docs) and confirm the checker catches `("README.md", "examples/timezone_tool/pyproject.toml")`:
     ```sh
     uv run python -c '
     import pathlib, re, shutil, subprocess, tempfile

     root = pathlib.Path(".").resolve()
     visible = set(subprocess.check_output(["git", "ls-files", "-c", "-o", "--exclude-standard"], text=True).splitlines())
     deleted = set(subprocess.check_output(["git", "ls-files", "-d"], text=True).splitlines())
     projected = sorted((visible - deleted) - {"DISCUSSIONS.md"})

     def check_links(base: pathlib.Path) -> list[tuple[str, str]]:
         docs = ["AGENTS.md", "README.md", "GUIDELINE.md", "docs/DATABASE.md", "docs/KUBERNETES.md", "testcases/README.md"]
         missing: list[tuple[str, str]] = []
         for rel in docs:
             doc = base / rel
             stripped = re.sub(r"```.*?```|``[^`\n]+``|`[^`\n]+`", "", doc.read_text(encoding="utf-8"), flags=re.S)
             for raw in re.findall(r"\[[^\]]+\]\(([^)]+)\)", stripped):
                 target = raw.split("#", 1)[0].strip()
                 if not target or target.startswith(("http://", "https://", "mailto:")):
                     continue
                 if not (doc.parent / target).resolve().exists():
                     missing.append((rel, raw))
         return missing

     with tempfile.TemporaryDirectory() as tmp:
         troot = pathlib.Path(tmp)
         for rel in projected:
             src = root / rel
             if src.is_file():
                 dst = troot / rel
                 dst.parent.mkdir(parents=True, exist_ok=True)
                 shutil.copy2(src, dst)
         assert not (troot / "DISCUSSIONS.md").exists()
         missing = check_links(troot)
         assert not missing, f"Broken links in clean checkout without DISCUSSIONS.md: {missing}"
         target_only = troot / "examples/timezone_tool/pyproject.toml"
         assert target_only.is_file()
         target_only.unlink()
         neg = check_links(troot)
         assert ("README.md", "examples/timezone_tool/pyproject.toml") in neg, f"Unexpected negative-control result: {neg}"
     print("Clean-checkout link check passed (without DISCUSSIONS.md) and negative control caught README.md -> examples/timezone_tool/pyproject.toml.")
     '
     ```
  2. **Per-file `.gitignore` positive and negative checks including future legitimate root docs (`R-02`)**: Test each candidate path **individually** with `git check-ignore --no-index -q`:
     ```sh
     for ignored in \
       consolidate-current-specs.md \
       add-sandbox-workspaces.md \
       example-change.code.md \
       example-change.code.20261223-1200.md \
       example-change.spec.md \
       example-change.spec.20261223-1200.md \
       example-change.implementation-review.md \
       DISCUSSIONS.md; do
       git check-ignore --no-index -q "$ignored" || { echo "FAIL (not ignored): $ignored"; exit 1; }
     done
     for tracked in \
       README.md \
       AGENTS.md \
       CLAUDE.md \
       GUIDELINE.md \
       CONTRIBUTING.md \
       docs/DATABASE.md \
       docs/KUBERNETES.md \
       openspec/specs/task-conversations/spec.md \
       testcases/README.md; do
       if git check-ignore --no-index -q "$tracked"; then
         echo "FAIL (unexpectedly ignored): $tracked"
         exit 1
       fi
     done
     ```
  3. **Non-recursive root Markdown & `openspec/PRIORITIES.md` Git-index verification (`R-02`)**: Do **not** stage or delete any active review handoff file (`consolidate-current-specs.md`). Use Git's non-recursive top-level pathspec `':(top,glob)*.md'` (rather than `"*.md"`, which matches subdirectories recursively) to verify that after Apply stages `git rm`, the root tracked `.md` list is strictly `AGENTS.md`, `CLAUDE.md`, `GUIDELINE.md`, and `README.md`, and `openspec/PRIORITIES.md` is absent from tracked files:
     ```sh
     test "$(git ls-files ':(top,glob)*.md' | LC_ALL=C sort | tr '\n' ' ')" = "AGENTS.md CLAUDE.md GUIDELINE.md README.md "
     test -z "$(git ls-files openspec/PRIORITIES.md)"
     ```
     *(Note: if inspected prior to index staging, compare `(git ls-files -c ':(top,glob)*.md')` minus `(git ls-files -d ':(top,glob)*.md')` against the same 4 filenames and confirm `openspec/PRIORITIES.md` appears in `git ls-files -d openspec/PRIORITIES.md`.)*
  4. **Historical `origin='import'` admission vs both `bootstrap` and normal-startup rejection on incomplete `import` (`R-05`)**: Confirm `docs/KUBERNETES.md` distinguishes `init --bootstrap` recovery from offline import operations and omits retired `import` / `interrupted-import` QA checks, `README.md` omits per-Agent Watchdog overrides and attributes skill ZIP publishing to workspace administrators, run `test_historical_import_generation_admitted`, and run the isolated normal-startup rejection check on `(state='initializing', origin='import')`:
     ```sh
     AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run pytest tests/test_kubernetes.py::test_historical_import_generation_admitted -q
     PYTHONPATH=src:tests AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python -c '
     import os
     from cryptography.fernet import Fernet
     from pg_harness import temporary_test_schema
     from agentos.store import Settings, Store, salted_password

     with temporary_test_schema(prefix="test_r05_import") as (_schema, dsn):
         old_mode = os.environ.get("AGENTOS_DEPLOYMENT_MODE")
         os.environ["AGENTOS_DEPLOYMENT_MODE"] = "kubernetes"
         os.environ.setdefault("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
         store = Store(Settings(dsn, password="testing-secret"))
         try:
             store.initialize_schema()
             with store.connection(True) as db:
                 db.execute("CREATE TABLE IF NOT EXISTS agentos_schema_version (singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton), generation integer NOT NULL, state text NOT NULL, origin text NOT NULL)")
                 db.execute("DELETE FROM agentos_schema_version")
                 db.execute("INSERT INTO agentos_schema_version VALUES (true, 1, '\''initializing'\'', '\''import'\'')")
             for kwargs, expected in (({"bootstrap": True}, "Conflicting initialization"), ({}, "Incomplete workspace"), ({"check_only": True}, "Incomplete workspace")):
                 try:
                     store.initialize(**kwargs)
                 except RuntimeError as exc:
                     assert str(exc) == expected, (kwargs, str(exc))
                 else:
                     raise AssertionError(f"Expected RuntimeError({expected!r}) for {kwargs}")
             with store.connection(True) as db:
                 db.execute("INSERT INTO workspaces (id) VALUES ('\''workspace'\'') ON CONFLICT DO NOTHING")
                 db.execute("INSERT INTO users (id, ws, username, password, locale) VALUES ('\''owner'\'', '\''workspace'\'', '\''imported'\'', %s, '\''en'\'')", (salted_password("fixture"),))
                 db.execute("UPDATE agentos_schema_version SET state = '\''ready'\'' WHERE origin = '\''import'\''")
             store.initialize(check_only=True)
             store.initialize()
         finally:
             store.close()
             if old_mode is None:
                 os.environ.pop("AGENTOS_DEPLOYMENT_MODE", None)
             else:
                 os.environ["AGENTOS_DEPLOYMENT_MODE"] = old_mode
     print("Verified R-05: incomplete import rejected by bootstrap (Conflicting initialization) and normal/check-only startup (Incomplete workspace); ready import admitted.")
     '
     ```
- **Observable expected results**:
  - Clean-checkout link check passes with `DISCUSSIONS.md` absent, and removing `examples/timezone_tool/pyproject.toml` triggers `("README.md", "examples/timezone_tool/pyproject.toml")` without `FileNotFoundError`.
  - Every individual root handoff filename (including `consolidate-current-specs.md` and `add-sandbox-workspaces.md`) is ignored (`exit 0`), while `README.md`, `AGENTS.md`, `CLAUDE.md`, `GUIDELINE.md`, **`CONTRIBUTING.md`**, and all tested subdirectory `.md` files remain unignored (`exit 1`).
  - `git ls-files ':(top,glob)*.md'` returns strictly `AGENTS.md`, `CLAUDE.md`, `GUIDELINE.md`, `README.md` (`4` items), and `git ls-files openspec/PRIORITIES.md` is empty.
  - Both `initialize(bootstrap=True)` (`Conflicting initialization`) and `initialize()` / `initialize(check_only=True)` (`Incomplete workspace`) reject an unfinished `origin='import'` schema, while `state='ready', origin='import'` is admitted cleanly.
- **Evidence to record**: Link-checker output (positive + negative control), per-path `git check-ignore --no-index` results, `git ls-files ':(top,glob)*.md'` output, and `pytest` + R-05 admission check outputs.

---

## Case `CS-03`: Two-phase pre-archive Verify publication and post-archive confirmation

- **Spec scenarios**: End-to-end OpenSpec Verify → Casebook Publication → Archive synchronization (`R-07`).
- **Prerequisites & role**: `CS-01` and `CS-02` completed after Apply.
- **Concrete inputs**: `openspec/changes/consolidate-current-specs/`, `testcases/consolidate-current-specs.md`, `testcases/README.md`, and `openspec/specs/`.
- **Numbered actions**:
  1. **Phase A — Pre-Archive Verify & Casebook Publication (Task `3.1`, while `openspec/changes/consolidate-current-specs/` is active)**:
     - Confirm `CS-01` and `CS-02` pass against the active change directory.
     - Write the complete verification report to `openspec/changes/consolidate-current-specs/verification.md`.
     - Copy `openspec/changes/consolidate-current-specs/testcases.md` to `testcases/consolidate-current-specs.md`, verify `cmp -s openspec/changes/consolidate-current-specs/testcases.md testcases/consolidate-current-specs.md`, link `consolidate-current-specs.md` in `testcases/README.md`, and re-run `CS-02` Step 1 to confirm the new `testcases/README.md` link resolves in the clean-checkout projection.
  2. **Phase B — Separate Archive Step & Post-Archive Confirmation (Task `3.2`)**:
     - Run `openspec archive consolidate-current-specs -y` once.
     - Verify the archived directory and published casebook parity:
       ```sh
       (
         set -eu
         set +o nomatch 2>/dev/null || true
         set -- openspec/changes/archive/*-consolidate-current-specs
         [ "$#" -eq 1 ] || exit 1
         [ -d "$1" ] || exit 1
         [ ! -e openspec/changes/consolidate-current-specs ] || exit 1
         ARCHIVE_DIR="$1"
         cmp -s "$ARCHIVE_DIR/testcases.md" testcases/consolidate-current-specs.md || exit 1
         [ -f "$ARCHIVE_DIR/verification.md" ] || exit 1
       )
       ```
     - Re-run `CS-01` Steps 1–3 (`found == 1` against `"$ARCHIVE_DIR"`, fail-fast `openspec validate --specs --strict` `21/21`, exit-code-`1` `grep` across `openspec/specs/` and `"$ARCHIVE_DIR/specs/"`, and `Purpose` checks on `postgresql-storage` and `web-search`) plus `git diff --check`.
- **Observable expected results**:
  - Phase A completes `verification.md` and publishes byte-identical `testcases/consolidate-current-specs.md` (`cmp -s` exit `0`) **before** `openspec archive` moves the active change directory.
  - Phase B archives cleanly, `cmp -s "$ARCHIVE_DIR/testcases.md" testcases/consolidate-current-specs.md` exits `0`, all 5 delta specs and 2 `Purpose` headers are reflected in `openspec/specs/`, `openspec validate --specs --strict` passes (`21/21`, `0` warnings), and `git diff --check` exits `0`.
- **Evidence to record**: Pre-archive `verification.md` path and `cmp -s` exit code, `openspec archive` summary, post-archive `CS-01` Steps 1–2 outputs, and `git status --short`.
