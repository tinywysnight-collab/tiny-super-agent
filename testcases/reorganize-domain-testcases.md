# Manual End-to-End Casebook: Reorganize Manual Test Cases by Product Domain

Use this casebook from the repository root (`release/baseline` or an isolated worktree) to verify that top-level `testcases/` contains only current, domain-classified manual acceptance guides aligned with PostgreSQL `agentos_test` disposable schemas and active AgentOS capabilities, while preserving all historical archived originals under `openspec/changes/archive/`.

---

## Case `RDT-01`: Verify historical archive preservation and removal of superseded top-level duplicates

- **Spec / design scope**: `design.md` Decision 1 (separate immutable `openspec/changes/archive/*/testcases.md` snapshots from the living `testcases/` catalog).
- **Prerequisites & role**: Clean repository checkout with Git and Python 3.12+ available.
- **Concrete inputs**: `openspec/changes/archive/*/testcases.md` and top-level `testcases/*.md`.
- **Numbered actions**:
  1. Confirm zero tracked modifications under `openspec/changes/archive/` and verify that every one of the 17 pruned top-level filenames still has its immutable original under `openspec/changes/archive/`:
     ```sh
     python3 -c '
     import glob, os, subprocess
     pruned = [
         "build-agent-workspace-mvp.md",
         "complete-readme-followups.md",
         "fix-worker-and-tool-followups.md",
         "integrate-deep-agents-worker.md",
         "recover-worker-runs.md",
         "delegate-to-workspace-agents.md",
         "retire-demo-tools.md",
         "remove-agent-tool-count-limit.md",
         "redesign-mcp-connections.md",
         "configure-model-connections-per-turn.md",
         "configure-reasoning-and-api-compatibility.md",
         "slim-native-deep-agent.md",
         "migrate-to-postgresql.md",
         "consolidate-current-specs.md",
         "close-successful-thread-invite.md",
         "show-thread-members.md",
         "fix-narrow-router-panels.md",
     ]
     for name in pruned:
         assert not os.path.exists(f"testcases/{name}"), f"Still present in testcases/: {name}"
         stem = name[:-3]
         matches = glob.glob(f"openspec/changes/archive/*-{stem}/testcases.md")
         assert len(matches) == 1 and os.path.getsize(matches[0]) > 0, f"Missing archive original for {name}"
     diff = subprocess.check_output(["git", "status", "--porcelain", "openspec/changes/archive/"], text=True)
     assert diff.strip() == "" or all("reorganize-domain-testcases" in line for line in diff.splitlines()), diff
     print("RDT-01 OK: 17 obsolete top-level duplicates pruned, all archived originals preserved.")
     '
     ```
- **Observable expected results**:
  - None of the 17 pruned files exist at `testcases/<name>.md`.
  - Every pruned guide retains its exact archived original at `openspec/changes/archive/YYYY-MM-DD-<name>/testcases.md`, and zero existing archive directories were modified.
- **Evidence to record**: Output of the `RDT-01` verification command and `ls testcases/*.md | wc -l`.

---

## Case `RDT-02`: Verify active casebooks contain zero retired positive commands and preserve external test contracts

- **Spec / design scope**: `design.md` Decision 2 (eliminate retired execution steps while keeping negative regression assertions and external contracts intact).
- **Prerequisites & role**: Repository checkout with `uv` and `AGENTOS_TEST_DB_URL=postgresql:///agentos_test` available.
- **Concrete inputs**: All retained `testcases/*.md` files (excluding `testcases/reorganize-domain-testcases.md`, which cites the prohibited literals inside its audit script) and `tests/test_image_generation.py`.
- **Numbered actions**:
  1. Scan all active product guides in `testcases/*.md` for prohibited positive invocations of retired tools/commands (`sqlite3 "$AGENTOS_DB"`, `.sqlite3` DSN assignments, `sh "$QA" check-import`, `README planner decision`, `"name":"github_readme"`, `PR tracking setup`, `Sync tokens are alice-sync`, `AGENTOS_WATCHDOG_MODE=nudge` outside negative rejection checks):
     ```sh
     python3 -c '
     import glob, os, re
     banned = [
         ("sqlite3_cli", re.compile(r"sqlite3\s+\"?\$AGENTOS_DB\"?")),
         ("sqlite_dsn", re.compile(r"AGENTOS_DB=.*\.sqlite3")),
         ("k8s_check_import", re.compile(r"check-import")),
         ("readme_planner", re.compile(r"README planner decision")),
         ("github_readme_call", re.compile(r"\"name\"\s*:\s*\"github_readme\"")),
         ("retired_pr_tracking_setup", re.compile(r"^## PR tracking setup", re.M)),
         ("retired_sync_tokens", re.compile(r"Sync tokens are alice-sync")),
     ]
     failures = []
     for path in sorted(glob.glob("testcases/*.md")):
         if os.path.basename(path) == "reorganize-domain-testcases.md":
             continue
         text = open(path, encoding="utf-8").read()
         for label, pat in banned:
             if pat.search(text):
                 failures.append((path, label))
     assert not failures, f"Found retired positive instructions: {failures}"
     print("RDT-02 hygiene scan OK across", len(glob.glob("testcases/*.md")), "files.")
     '
     ```
  2. Run the `testcases/add-image-generation.md` bootstrap/CLI contract regression in `tests/test_image_generation.py` and verify `testcases/model_fixture.py --help` executes cleanly:
     ```sh
     AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run pytest tests/test_image_generation.py -k "testcases" -q
     uv run python testcases/model_fixture.py --help
     ```
- **Observable expected results**:
  - Hygiene scan exits `0` with zero prohibited positive instructions across all active `testcases/*.md` files.
  - Intentional negative assertions (`GPC-05`, `MP-02`, `ND-08`, `ND-09`, `PW-*`, `SL-04`) remain present in their respective guides.
  - `tests/test_image_generation.py -k "testcases"` passes and `testcases/model_fixture.py --help` exits `0`.
- **Evidence to record**: Hygiene scan output, pytest pass summary for `test_image_generation.py -k "testcases"`, and `model_fixture.py --help` exit status.

---

## Case `RDT-03`: Verify 8-domain index completeness, bidirectional link integrity, and OpenSpec strict validation

- **Spec / design scope**: `design.md` Decisions 1 & 3 (`testcases/README.md` 8-domain index, `AGENTS.md` lifecycle update, and bidirectional link integrity).
- **Prerequisites & role**: Clean repository checkout with `openspec` CLI and Python 3.12+ available.
- **Concrete inputs**: `testcases/README.md`, `AGENTS.md`, `README.md`, `GUIDELINE.md`, `docs/*.md`, and `openspec/specs/*/spec.md`.
- **Numbered actions**:
  1. Verify that `testcases/README.md` defines all 8 canonical domain sections (`workspace`, `models`, `tools`, `multi_agent`, `mcp_channels`, `sandbox`, `observability`, `k8s`), links every active `testcases/<guide>.md` file (except `README.md` itself) at least once with zero broken links, and that every relative Markdown link across `README.md`, `AGENTS.md`, `GUIDELINE.md`, `docs/*.md`, and `testcases/*.md` resolves on disk:
     ```sh
     python3 -c '
     import glob, os, re
     from pathlib import Path

     readme = Path("testcases/README.md").read_text(encoding="utf-8")
     for domain in ("workspace", "models", "tools", "multi_agent", "mcp_channels", "sandbox", "observability", "k8s"):
         assert f"`{domain}`" in readme, f"Missing domain marker `{domain}` in testcases/README.md"

     linked_guides = set(re.findall(r"\]\(([A-Za-z0-9._-]+\.md)\)", readme))
     actual_guides = {
         os.path.basename(p)
         for p in glob.glob("testcases/*.md")
         if os.path.basename(p) != "README.md"
     }
     missing_from_index = sorted(actual_guides - linked_guides)
     dead_in_index = sorted(g for g in linked_guides if not Path("testcases", g).exists())
     assert not missing_from_index, f"Unindexed guides in testcases/: {missing_from_index}"
     assert not dead_in_index, f"Broken guide links in testcases/README.md: {dead_in_index}"

     doc_files = ["README.md", "AGENTS.md", "GUIDELINE.md", *sorted(glob.glob("docs/*.md")), *sorted(glob.glob("testcases/*.md"))]
     link_re = re.compile(r"\[[^\]]+\]\(([^)#]+)(?:#[^)]*)?\)")
     broken = []
     for doc in doc_files:
         src = Path(doc)
         in_fence = False
         for line in src.read_text(encoding="utf-8").splitlines():
             if line.lstrip().startswith(("```", "~~~")):
                 in_fence = not in_fence
                 continue
             if in_fence:
                 continue
             for target in link_re.findall(line):
                 if target.startswith(("http://", "https://", "mailto:", "file://", "conversation://")):
                     continue
                 resolved = (src.parent / target).resolve()
                 if not resolved.exists():
                     broken.append((doc, target))
     assert not broken, f"Broken relative Markdown links: {broken}"
     print(f"RDT-03 OK: 8 domains present, {len(actual_guides)} active guides indexed, 0 broken links across {len(doc_files)} docs.")
     '
     ```
  2. Validate OpenSpec specifications and whitespace formatting:
     ```sh
     openspec validate --specs --strict
     git diff --check
     ```
- **Observable expected results**:
  - All 8 domain identifiers appear in `testcases/README.md`, 100% of active `testcases/*.md` guides are indexed, and zero broken relative links exist across top-level docs, `docs/*.md`, and `testcases/*.md`.
  - `openspec validate --specs --strict` (`24/24` main specs) and `git diff --check` exit `0`.
- **Evidence to record**: Link/index check output, `openspec validate --specs --strict` pass count, and `git diff --check` exit status.
