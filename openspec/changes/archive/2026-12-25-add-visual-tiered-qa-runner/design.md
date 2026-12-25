# Design

## Context

See `proposal.md` — Why. Following the repository's do-not-reinvent-the-wheel standard (`AGENTS.md` and `GUIDELINE.md`), the QA pipeline should build directly on native `pytest`, `pytest-xdist`, `pytest-cov`, Python standard library `xml.etree.ElementTree` / `json` / `html`, and Playwright's built-in `context.tracing` and `page.screenshot` primitives.

Two codebase constraints govern the design:
1. `playwright.sync_api.sync_playwright()` activates an internal greenlet event loop on the main thread while entered; opening it at `scope="session"` breaks subsequent `pytest-asyncio` (`asyncio.run`) tests in the same worker process.
2. Every database test uses `tests/pg_harness.py` (`temporary_test_schema` inside `agentos_test`) and ephemeral ports (`127.0.0.1:0`), so `pytest-xdist` `--dist loadfile` can safely execute modules concurrently across worker processes without schema or port collisions while keeping `agentos_dev` and `agentos_uat` untouched.

## Goals / Non-Goals

**Goals:**
- Enforce an exhaustive **8-Domain × 4-Tier** taxonomy (`workspace`, `models`, `tools`, `multi_agent`, `mcp_channels`, `sandbox`, `observability`, `k8s` × `unit`, `integration`, `e2e`, `live`, plus `smoke`) across all collected tests without scattering repetitive boilerplate across 52 existing test files.
- Cut full regression wall-clock time via `pytest-xdist` (`-n auto --dist loadfile`) and module-scoped Chrome browser reuse.
- Provide deterministic full-stack browser E2E smoke coverage (real Chrome + Uvicorn FastAPI + PostgreSQL `agentos_test` + Worker + local protocol/MCP stubs) across all 8 domains with native Playwright trace and screenshot artifacts.
- Deliver one ergonomic CLI (`scripts/qa.py`) for `affected` (`git diff` impact regression), `smoke`, `domain`, `tier`, `full`, and `matrix`, producing a self-contained static HTML dashboard under `dist/test-reports/`.

**Non-Goals:**
- Introducing third-party dashboard daemons, external CDN assets, or custom test execution engines replacing `pytest`.
- Automating live external billable LLM calls or destructive cluster-wide minikube operations inside default `affected` / `smoke` / `full` runs (those remain opt-in `live` / manual tier checks).

## Decisions

### 1. Declarative catalog + `pytest_collection_modifyitems` instead of 52-file marker edits
- **Choice**: Define `DOMAINS`, `TIERS`, `MODULE_CLASSIFICATION`, `SOURCE_DOMAIN_RULES`, and `DOMAIN_CASEBOOKS` in `tests/qa_catalog.py`, and apply domain/tier markers plus JUnit XML `user_properties` (`domain`, `tier`, `smoke`) inside `pytest_collection_modifyitems` in `tests/conftest.py`. Individual tests (such as per-domain journeys inside `tests/test_e2e_browser.py` or `tests/acceptance_ui.py`) may override the module default with explicit `@pytest.mark.<domain>` or `@pytest.mark.<tier>` decorators. Any unclassified test module raises `pytest.UsageError` at collection time.
- **Alternatives considered**:
  - *Edit all 52 `tests/test_*.py` files to add `pytestmark`*: Rejected under `GUIDELINE.md` ("Surgical Changes") because a single centralized catalog is cleaner, self-validating, and simultaneously powers `scripts/qa.py matrix` and `affected` domain mapping.

### 2. Module-scoped `sync_playwright()` browser with per-test context tracing & cleanup
- **Choice**: Scope the Playwright `browser` fixture to `scope="module"` inside synchronous browser modules (`tests/acceptance_ui.py` and `tests/test_e2e_browser.py`), launch once per module (honoring `--headed` and `--slowmo`), and run a per-test finalizer that captures milestone/failure screenshots, stops `context.tracing` (`--pw-trace=off|retain-on-failure|on`, recording `screenshot` and `trace` relative paths in JUnit XML `user_properties`), and closes all `browser.contexts` opened during that test.
- **Alternatives considered**:
  - *Session-scoped `sync_playwright()`*: Rejected after verifying that an open `sync_playwright()` context leaves a running `_UnixSelectorEventLoop` on the thread, causing `RuntimeError: asyncio.run() cannot be called from a running event loop` when `pytest-asyncio` tests run afterward in the same worker.

### 3. Native JUnit XML + `pytest-cov` JSON feeding a zero-dependency static HTML generator
- **Choice**: `scripts/qa.py` invokes `pytest` directly (with `-n auto --dist loadfile` when `workers != "0"`, `--junitxml=<run_dir>/junit.xml` with `-o junit_family=xunit1` so `user_properties` serialize cleanly into `<properties>`, and `--cov=src/agentos --cov-report=json:<run_dir>/coverage.json` when coverage is requested), parses `junit.xml` and `coverage.json` with Python stdlib `xml.etree.ElementTree` and `json`, and writes `<run_dir>/index.html` plus `dist/test-reports/latest/index.html` (copying/referencing `<run_dir>/artifacts/`).
- **Alternatives considered**:
  - *Custom pytest terminal output scraping*: Fragile under xdist interleaved output and violates do-not-reinvent-the-wheel.
  - *`pytest-html` alone*: Adds extra transitive dependencies without rendering the project's 8-Domain × 4-Tier matrix, `git diff` impact trigger banner, or `testcases/` manual guide cross-links.

### 4. Change-aware `affected` mapping with safe fallback
- **Choice**: `qa.py affected` inspects modified, staged, and untracked paths via `git status --porcelain` / `git diff --name-only <base>` (falling back to `HEAD~1..HEAD` when the working tree is clean and `--base` is omitted). Paths match ordered prefix/glob rules in `SOURCE_DOMAIN_RULES`:
  - Core cross-cutting files (`src/agentos/db.py`, `src/agentos/store*.py`, `src/agentos/api.py`, `src/agentos/runtime.py`, `src/agentos/schema.sql`, `pyproject.toml`) select affected core tests plus **all 8 domain `e2e and smoke` tests**.
  - Domain-specific files (for example `src/agentos/image_generation.py` or `src/agentos/static/models.js` -> `models`; `src/agentos/sandbox_*.py` -> `sandbox`; `src/agentos/mcp_*.py` or `src/agentos/channels.py` -> `mcp_channels`) select `(<domain> and (unit or integration)) or (<domain> and e2e and smoke)`.
  - Docs-only changes (`*.md` outside `src/` and `tests/`) run fast catalog/hygiene checks (`tests/test_qa_runner.py` and `tests/test_image_generation.py -k testcases`).

## Risks / Trade-offs

- **[Risk] Leftover disposable schemas under parallel xdist execution** → Every test continues using `temporary_test_schema` (`DROP SCHEMA IF EXISTS ... CASCADE` in `finally`) and `_track_and_close_stores`; `VQA-04` explicitly verifies `0` leftover test schemas in `agentos_test` after parallel execution.
- **[Risk] JUnit XML omitting `user_properties` under `xunit2` default** → Pass `-o junit_family=xunit1` from `scripts/qa.py` (or configure in `pyproject.toml`) because pytest's built-in `xunit1` writer natively emits `<properties><property name="..." value="..."/></properties>` on every `<testcase>`.
