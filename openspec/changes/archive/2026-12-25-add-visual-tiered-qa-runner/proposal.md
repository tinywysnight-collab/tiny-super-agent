# Proposal

## Why

Although every test in `tests/` already provisions an isolated disposable PostgreSQL schema (`<prefix>_<12hex>`) inside `agentos_test` and binds ephemeral ports (`127.0.0.1:0`), the repository currently runs all 770+ backend tests serially on a single CPU (~7 minutes), carries zero domain or tier pytest markers, omits `tests/acceptance_ui.py` (95 Playwright Chrome items launching 95 separate browser processes) from default pytest discovery, lacks deterministic full-stack browser E2E smoke journeys across all eight product domains, and emits zero visual HTML reports, Playwright trace archives, or `git diff`-aware impact selection after code edits.

## What Changes

- Add `pytest-xdist` to the `dev` dependency group in `pyproject.toml` (locked in `uv.lock`) and configure `[tool.pytest.ini_options]` with `--strict-markers`, `norecursedirs` (excluding `.agentos`, `.venv`, `dist`, `prototype`, `openspec`), `python_files = ["test_*.py", "acceptance_ui.py"]`, and strict markers for the **8 Product Domains** (`workspace`, `models`, `tools`, `multi_agent`, `mcp_channels`, `sandbox`, `observability`, `k8s`), **4 Execution Tiers** (`unit`, `integration`, `e2e`, `live`), and `smoke`.
- Classify 100% of test modules through native `pytest_collection_modifyitems` in `tests/conftest.py` backed by `tests/qa_catalog.py` (`MODULE_CLASSIFICATION`, `SOURCE_DOMAIN_RULES`, and `DOMAIN_CASEBOOKS`), attaching `(domain, tier, smoke)` JUnit XML `<properties>` automatically and failing collection if a new test module omits domain/tier classification.
- Upgrade Playwright browser lifecycle in `tests/acceptance_ui.py` (and shared browser E2E fixtures in `tests/conftest.py`) from per-test Chrome cold starts to module-scoped browser reuse with per-test `BrowserContext` teardown, native Playwright `context.tracing` (`--pw-trace=off|retain-on-failure|on`), PNG screenshot capture (`--qa-artifacts-dir`), and `--headed` / `--slowmo` CLI options—keeping `sync_playwright()` strictly scoped to synchronous browser modules so `pytest-asyncio` loops never conflict.
- Add `tests/test_e2e_browser.py` (`@pytest.mark.e2e`, `@pytest.mark.smoke`) delivering deterministic full-stack browser E2E smoke journeys across all 8 product domains (Chrome -> Uvicorn FastAPI -> PostgreSQL `agentos_test` disposable schema -> Worker -> local `tests.protocol_stub` / `tests/mcp_fixture`), capturing milestone screenshots and Playwright `trace.zip` artifacts.
- Add `scripts/qa.py` (`affected`, `smoke`, `domain`, `tier`, `full`, `matrix`) reusing native `pytest --junitxml`, `pytest-xdist` (`-n auto --dist loadfile`), `pytest-cov` (`--cov-report=json`), and Playwright tracing—without custom test runners or stdout parsers—to execute fast post-edit regression and generate a self-contained visual HTML dashboard at `dist/test-reports/<run-id>/index.html` and `dist/test-reports/latest/index.html` (8×4 Domain × Tier matrix, `git diff` trigger summary, parallel speedup & coverage KPIs, E2E screenshot gallery, `uv run playwright show-trace` commands, slowest-test chart, failure tracebacks, and links to `testcases/`), backed by unit/integration tests in `tests/test_qa_runner.py` and documented in `README.md` and `AGENTS.md`.

## Capabilities

### New Capabilities

<!-- None: developer QA tooling, test classification, and visual reporting infrastructure only (`skip_specs: true`; zero changes to `src/agentos/`). -->

### Modified Capabilities

<!-- None: zero changes to product runtime, APIs, schemas, or deployment behavior (`skip_specs: true`). -->

## Impact

- **Dependencies & configuration**: Adds `pytest-xdist` to `dev` dependencies in `pyproject.toml` and `uv.lock`; updates `[tool.pytest.ini_options]`.
- **Tests & QA tooling**: Adds `tests/qa_catalog.py`, `tests/test_e2e_browser.py`, `tests/test_qa_runner.py`, and `scripts/qa.py`; updates `tests/conftest.py` and `tests/acceptance_ui.py`; documents usage in `README.md` and `AGENTS.md`.
- **Product runtime**: Zero edits to `src/agentos/` or `deploy/`; all test artifacts write exclusively to gitignored `dist/test-reports/` and disposable schemas inside `agentos_test`.
