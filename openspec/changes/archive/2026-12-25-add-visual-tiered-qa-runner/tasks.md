# Tasks: Add Visual Tiered QA Runner and Full-Stack Browser E2E Suite

Manual end-to-end verification cases live beside this task list in [testcases.md](testcases.md) (`VQA-01` through `VQA-04`).

## 1. Dependencies, Pytest Taxonomy, and Declarative QA Catalog (`VQA-01`)

- [x] 1.1 Add `pytest-xdist` to `[dependency-groups] dev` in `pyproject.toml`, update `uv.lock` with `uv sync`, and configure `[tool.pytest.ini_options]` with `python_files = ["test_*.py", "acceptance_ui.py"]`, `norecursedirs = [".venv", ".agentos", "dist", "prototype", "openspec"]`, `junit_family = "xunit1"`, `addopts = "--strict-markers"`, and strict markers for the 8 product domains (`workspace`, `models`, `tools`, `multi_agent`, `mcp_channels`, `sandbox`, `observability`, `k8s`), 4 tiers (`unit`, `integration`, `e2e`, `live`), and `smoke`. (`VQA-01`)
- [x] 1.2 Create `tests/qa_catalog.py` (`DOMAINS`, `TIERS`, `MODULE_CLASSIFICATION`, `SOURCE_DOMAIN_RULES`, `DOMAIN_CASEBOOKS`, and `resolve_affected_domains`) and wire `pytest_collection_modifyitems` + `--headed`, `--slowmo`, `--pw-trace`, and `--qa-artifacts-dir` CLI options in `tests/conftest.py` so 100% of collected pytest items carry domain/tier markers and JUnit XML `user_properties` (`domain`, `tier`, `smoke`) while failing collection on unclassified test modules; verify with unit tests in `tests/test_qa_runner.py`. (`VQA-01`)

## 2. Module-Scoped Playwright Browser Reuse and 8-Domain Full-Stack E2E Smoke Suite (`VQA-02`)

- [x] 2.1 Upgrade `tests/acceptance_ui.py` from per-test Chrome launches to a module-scoped `browser` fixture with per-test isolated `BrowserContext` teardown, optional Playwright `context.tracing`, failure/milestone screenshot recording, and `--headed` / `--slowmo` support, and verify `tests/acceptance_ui.py` collects and passes under `pytest`. (`VQA-02`)
- [x] 2.2 Create `tests/test_e2e_browser.py` (`@pytest.mark.e2e`, `@pytest.mark.smoke`) implementing deterministic full-stack browser E2E smoke journeys across all 8 product domains (`workspace`, `models`, `tools`, `multi_agent`, `mcp_channels`, `sandbox`, `observability`, `k8s`) exercising real Chrome -> Uvicorn FastAPI -> PostgreSQL `agentos_test` disposable schema -> Worker -> local `tests.protocol_stub` / `tests/mcp_fixture` with captured bilingual screenshots and Playwright `trace.zip` artifacts, and verify `-m "e2e and smoke"` passes end to end. (`VQA-02`)

## 3. Change-Aware QA CLI, Visual HTML Dashboard, and Documentation (`VQA-03`, `VQA-04`)

- [x] 3.1 Implement `scripts/qa.py` (`affected`, `smoke`, `domain`, `tier`, `full`, `matrix`) invoking `pytest` (`-n auto --dist loadfile`, `--junitxml`, `--cov-report=json`) and generating the self-contained visual HTML dashboard (`dist/test-reports/<run-id>/index.html` + `dist/test-reports/latest/index.html`) with the 8×4 Domain × Tier matrix, `git diff` trigger badges, parallel speedup & coverage KPIs, E2E screenshot gallery, `uv run playwright show-trace` commands, slowest-test chart, failure tracebacks, and links to `testcases/`; expand `tests/test_qa_runner.py` to test diff-impact mapping and JUnit/coverage HTML report generation. (`VQA-03`)
- [x] 3.2 Document `scripts/qa.py` commands, visual HTML reports (`dist/test-reports/latest/index.html`), and Playwright trace replay in `README.md`, `AGENTS.md` (`### Automated checks`), and `testcases/README.md`, and run full verification (`uv sync --locked`, `uv run ruff check src/ tests/ scripts/`, `uv run mypy --strict src/`, `uv run python scripts/qa.py smoke --trace`, `uv run python scripts/qa.py affected`, parallel full `pytest --cov=src/agentos`, `uv build`, and zero leftover schemas in `agentos_test`). (`VQA-03`, `VQA-04`)

## Workflow follow-up

- Record `openspec/changes/add-visual-tiered-qa-runner/verification.md`, publish `testcases/add-visual-tiered-qa-runner.md` (`cmp -s`), and link it in `testcases/README.md`.
- Archive `add-visual-tiered-qa-runner` and verify clean repository status and OpenSpec validation.
