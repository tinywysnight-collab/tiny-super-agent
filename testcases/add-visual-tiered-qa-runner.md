# Manual End-to-End Casebook: Visual Tiered QA Runner and Full-Stack Browser E2E Suite

Use this casebook from the repository root (`release/baseline` or an isolated worktree) to verify the 8-Domain × 4-Tier pytest classification, module-scoped Playwright browser E2E smoke journeys with trace/screenshot capture, `git diff`-aware post-change regression, parallel `pytest-xdist` schema isolation, and the self-contained visual HTML report dashboard.

---

## Case `VQA-01`: Verify exhaustive 8-Domain × 4-Tier classification and unclassified-module guard

- **Spec / design scope**: `design.md` Decision 1 (`tests/qa_catalog.py` + `pytest_collection_modifyitems` strict marker enforcement).
- **Prerequisites & role**: Repository checkout with `uv` synced (`uv sync --locked`).
- **Concrete inputs**: `pyproject.toml`, `tests/qa_catalog.py`, `tests/conftest.py`, and all collected pytest modules (`tests/test_*.py` + `tests/acceptance_ui.py`).
- **Numbered actions**:
  1. Run `uv run python scripts/qa.py matrix` and inspect the printed 8-Domain × 4-Tier test inventory across `workspace`, `models`, `tools`, `multi_agent`, `mcp_channels`, `sandbox`, `observability`, and `k8s`.
  2. Run `uv run pytest --collect-only -q` across the full test tree, plus filtered collections `uv run pytest --collect-only -m "models and unit" -q`, `uv run pytest --collect-only -m "sandbox and integration" -q`, and `uv run pytest --collect-only -m "e2e and smoke" -q`.
  3. Run `uv run pytest tests/test_qa_runner.py -q` to verify every collected module maps to a valid `(domain, tier)` pair, every `DOMAIN_CASEBOOKS` entry resolves to an existing `testcases/<guide>.md` file, and an unclassified synthetic module raises a collection error.
- **Observable expected results**:
  - `qa.py matrix` prints non-zero test counts across all 8 domains (`workspace`, `models`, `tools`, `multi_agent`, `mcp_channels`, `sandbox`, `observability`, `k8s`) and tiers (`unit`, `integration`, `e2e`), including `tests/acceptance_ui.py` and `tests/test_e2e_browser.py`.
  - Every marker filter (`models and unit`, `sandbox and integration`, `e2e and smoke`) exits `0` with zero unknown-marker warnings under `--strict-markers`.
  - `tests/test_qa_runner.py` passes (`0` failures).
- **Evidence to record**: `qa.py matrix` table output, total collected item count, `e2e and smoke` item count (`>= 8`, covering all 8 domains), and `test_qa_runner.py` result.

---

## Case `VQA-02`: Execute 8-domain full-stack browser E2E smoke suite with screenshots, Playwright Traces, and optional headed playback

- **Spec / design scope**: `design.md` Decision 2 (module-scoped Chrome reuse, per-test context cleanup, full-stack Chrome -> API -> PostgreSQL `agentos_test` -> Worker -> stub E2E smoke, screenshots, and `trace.zip`).
- **Prerequisites & role**: Local PostgreSQL `agentos_test` running (`AGENTOS_TEST_DB_URL=postgresql:///agentos_test`) and Chrome / Chromium installed for Playwright.
- **Concrete inputs**: `tests/test_e2e_browser.py`, `tests/acceptance_ui.py`, and `scripts/qa.py smoke --trace`.
- **Numbered actions**:
  1. Run the 8-domain full-stack browser E2E smoke suite with Playwright trace recording enabled:
     ```sh
     AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python scripts/qa.py smoke --trace
     ```
  2. Inspect `dist/test-reports/latest/index.html` and `dist/test-reports/latest/artifacts/`:
     - Confirm PNG screenshots and `.zip` Playwright trace archives exist under `dist/test-reports/latest/artifacts/`.
     - Confirm `dist/test-reports/latest/index.html` renders all 8 domains green in the `e2e` column, embeds/links the captured E2E screenshots, and displays copyable `uv run playwright show-trace ...` commands.
  3. (Optional interactive visual check on a desktop workstation): Run a single domain E2E smoke journey in visible browser mode with step pacing:
     ```sh
     AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run pytest tests/test_e2e_browser.py -m "models and smoke" --headed --slowmo 150 -q
     ```
     Or open any recorded trace timeline visually via `uv run playwright show-trace dist/test-reports/latest/artifacts/<trace>.zip`.
- **Observable expected results**:
  - All 8 domain E2E smoke journeys pass against real Chrome, real Uvicorn FastAPI, disposable `agentos_test` schemas, real Worker execution, and local stubs (`tests.protocol_stub` / `tests/mcp_fixture`), reusing a single Chrome launch for the module.
  - Non-empty `.png` screenshots and `.zip` Playwright traces are written to `dist/test-reports/latest/artifacts/` and linked in `dist/test-reports/latest/index.html`.
- **Evidence to record**: `qa.py smoke --trace` duration and pass count, artifact list (`ls -lh dist/test-reports/latest/artifacts/`), and HTML dashboard verification.

---

## Case `VQA-03`: Verify change-aware `qa.py affected` regression mapping and visual HTML report dashboard

- **Spec / design scope**: `design.md` Decisions 3 & 4 (`git diff` -> affected domains + domain E2E smoke + self-contained HTML dashboard).
- **Prerequisites & role**: Local PostgreSQL `agentos_test` running and Chrome available.
- **Concrete inputs**: `scripts/qa.py affected` and `scripts/qa.py domain models`.
- **Numbered actions**:
  1. Run a domain-scoped regression (`models`) and verify parallel xdist execution plus HTML report output:
     ```sh
     AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python scripts/qa.py domain models --tier unit
     ```
  2. Run change-aware regression (`affected`) against an explicit git revision range (or current working tree diff):
     ```sh
     AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python scripts/qa.py affected --base HEAD~1
     ```
  3. Open `dist/test-reports/latest/index.html` (or inspect its DOM structure) and verify:
     - Top summary cards show run mode, pass/fail/skip totals, wall-clock vs cumulative test time, and changed-file -> impacted-domain trigger badges;
     - The **8 Domains × 4 Tiers** matrix lists counts, durations, and clickable relative links to the living manual guides in `testcases/`;
     - Zero external `http://` or `https://` script/stylesheet/font dependencies are referenced in `index.html` (100% offline self-contained).
- **Observable expected results**:
  - `qa.py domain models --tier unit` and `qa.py affected --base HEAD~1` exit `0` and refresh `dist/test-reports/latest/index.html`.
  - `index.html` contains zero external CDN URLs, renders all 8 domains and 4 tiers, and displays the triggered changed files and impacted domains.
- **Evidence to record**: Selected pytest marker/file expression printed by `qa.py affected`, exit status, and offline HTML validation output.

---

## Case `VQA-04`: Verify full parallel regression, `>= 80%` coverage, and zero leftover `agentos_test` schemas

- **Spec / design scope**: `design.md` Risks / Trade-offs (parallel `-n auto --dist loadfile` isolation, coverage preservation, and clean PostgreSQL schema teardown).
- **Prerequisites & role**: Local PostgreSQL `agentos_test` running (`agentos_dev` and `agentos_uat` untouched).
- **Concrete inputs**: Full repository test suite (`tests/`), static linters, type checker, and package build.
- **Numbered actions**:
  1. Record any pre-existing schemas in `agentos_test`, then execute the full parallel QA suite with coverage and HTML report generation:
     ```sh
     AGENTOS_TEST_DB_URL=postgresql:///agentos_test uv run python scripts/qa.py full
     ```
  2. Run static analysis, strict mypy, OpenSpec validation, and wheel/sdist build verification:
     ```sh
     uv sync --locked
     uv run ruff check src/ tests/ scripts/
     uv run mypy --strict src/
     openspec validate --specs --strict
     uv build
     ```
  3. Query `information_schema.schemata` in `agentos_test` to confirm zero leftover temporary test schemas remain from the run, and confirm `dist/test-reports/latest/index.html` shows overall `src/agentos` line coverage `>= 80%`.
- **Observable expected results**:
  - `qa.py full` passes 100% of backend (`unit` + `integration`) and browser (`e2e`) tests in parallel with `src/agentos` coverage `>= 80%` (baseline `~87%`).
  - `ruff`, `mypy --strict`, `openspec validate --specs --strict` (`24/24`), and `uv build` exit `0`, and `0` leftover test schemas remain in `agentos_test`.
- **Evidence to record**: Total parallel pass count, wall-clock duration, coverage percentage in `coverage.json` and `index.html`, and post-run `agentos_test` schema list.
