from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path
from typing import Any

import pytest
from demo_tools import TOOL_PARAMS
from pg_harness import temporary_test_schema, test_database_url
from qa_catalog import DOMAINS, MODULE_CLASSIFICATION, TIERS

from agentos import api, runtime, store
from agentos.db import jsonb


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("agentos-qa", "AgentOS visual E2E and QA runner options")
    group.addoption(
        "--headed",
        action="store_true",
        default=False,
        help="Launch Playwright Chrome in headed (visible) mode for browser E2E tests.",
    )
    group.addoption(
        "--slowmo",
        type=int,
        default=0,
        help="Delay Playwright browser operations by N milliseconds for visual observation.",
    )
    group.addoption(
        "--pw-trace",
        choices=("off", "retain-on-failure", "on"),
        default="retain-on-failure",
        help="Playwright trace capture policy for browser E2E tests.",
    )
    group.addoption(
        "--qa-artifacts-dir",
        default="",
        help="Directory where browser E2E screenshots and Playwright trace.zip files are saved.",
    )


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]) -> Iterator[None]:
    outcome = yield
    rep = outcome.get_result()
    setattr(item, f"rep_{rep.when}", rep)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    del config
    domain_set = set(DOMAINS)
    tier_set = set(TIERS)

    for item in items:
        module_name = Path(str(item.fspath)).name
        explicit_domains = [m.name for m in item.iter_markers() if m.name in domain_set]
        explicit_tiers = [m.name for m in item.iter_markers() if m.name in tier_set]

        default_pair = MODULE_CLASSIFICATION.get(module_name)
        if default_pair is None and (not explicit_domains or not explicit_tiers):
            raise pytest.UsageError(
                f"Unclassified test module '{module_name}': register (domain, tier) in "
                f"tests/qa_catalog.py MODULE_CLASSIFICATION or apply @pytest.mark.<domain> and @pytest.mark.<tier>."
            )

        domain = explicit_domains[0] if explicit_domains else default_pair[0]  # type: ignore[index]
        tier = explicit_tiers[0] if explicit_tiers else default_pair[1]  # type: ignore[index]

        if not explicit_domains:
            item.add_marker(getattr(pytest.mark, domain))
        if not explicit_tiers:
            item.add_marker(getattr(pytest.mark, tier))

        is_smoke = item.get_closest_marker("smoke") is not None
        item.user_properties.append(("domain", domain))
        item.user_properties.append(("tier", tier))
        item.user_properties.append(("smoke", "true" if is_smoke else "false"))


def _sanitize_artifact_stem(nodeid: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", nodeid).strip("_")
    return stem[-110:] if len(stem) > 110 else stem


@contextmanager
def launch_module_playwright_browser(pytestconfig: pytest.Config) -> Iterator[Any]:
    """Launch one Chrome/Chromium instance per synchronous browser module without leaking asyncio loops."""
    from playwright.sync_api import sync_playwright

    headed = bool(pytestconfig.getoption("--headed"))
    slowmo = int(pytestconfig.getoption("--slowmo") or 0)
    channel = os.getenv("AGENTOS_BROWSER", "chrome")
    with sync_playwright() as pw:
        launch_kwargs: dict[str, Any] = {"headless": not headed}
        if slowmo > 0:
            launch_kwargs["slow_mo"] = slowmo
        try:
            browser = pw.chromium.launch(channel=channel, **launch_kwargs)
        except Exception:
            if channel != "chrome":
                raise
            browser = pw.chromium.launch(**launch_kwargs)
        try:
            yield browser
        finally:
            browser.close()


@contextmanager
def managed_browser_test_contexts(browser: Any, request: pytest.FixtureRequest) -> Iterator[Path | None]:
    """Wrap a browser test to auto-start tracing on created contexts, save screenshots/traces, and close all contexts."""
    trace_mode = str(request.config.getoption("--pw-trace") or "retain-on-failure")
    raw_dir = str(request.config.getoption("--qa-artifacts-dir") or os.getenv("AGENTOS_QA_ARTIFACTS_DIR", ""))
    artifacts_dir = Path(raw_dir).resolve() if raw_dir else None
    if artifacts_dir is not None:
        artifacts_dir.mkdir(parents=True, exist_ok=True)

    traced_contexts: list[Any] = []
    orig_new_context = browser.new_context
    orig_new_page = browser.new_page

    def _start_trace(ctx: Any) -> Any:
        if trace_mode != "off" and artifacts_dir is not None and ctx not in traced_contexts:
            with suppress(Exception):
                ctx.tracing.start(screenshots=True, snapshots=True, sources=True)
                traced_contexts.append(ctx)
        return ctx

    def tracked_new_context(*args: Any, **kwargs: Any) -> Any:
        ctx = orig_new_context(*args, **kwargs)
        return _start_trace(ctx)

    def tracked_new_page(*args: Any, **kwargs: Any) -> Any:
        page = orig_new_page(*args, **kwargs)
        _start_trace(page.context)
        return page

    browser.new_context = tracked_new_context
    browser.new_page = tracked_new_page
    try:
        yield artifacts_dir
    finally:
        browser.new_context = orig_new_context
        browser.new_page = orig_new_page
        rep_call = getattr(request.node, "rep_call", None)
        rep_setup = getattr(request.node, "rep_setup", None)
        failed = bool(
            (rep_call is not None and rep_call.failed)
            or (rep_setup is not None and rep_setup.failed)
        )
        is_smoke = request.node.get_closest_marker("smoke") is not None
        stem = _sanitize_artifact_stem(request.node.nodeid)

        if artifacts_dir is not None and (failed or is_smoke or trace_mode == "on"):
            existing_shots = [v for k, v in request.node.user_properties if k == "screenshot"]
            if not existing_shots:
                for ctx in list(browser.contexts):
                    pages = list(ctx.pages)
                    if pages:
                        shot_path = artifacts_dir / f"{stem}.png"
                        with suppress(Exception):
                            pages[-1].screenshot(path=str(shot_path), full_page=False)
                            if shot_path.exists():
                                request.node.user_properties.append(("screenshot", shot_path.name))
                                break

        keep_trace = artifacts_dir is not None and (
            trace_mode == "on" or (trace_mode == "retain-on-failure" and failed)
        )
        for idx, ctx in enumerate(traced_contexts):
            with suppress(Exception):
                if keep_trace and artifacts_dir is not None:
                    suffix = "" if idx == 0 else f"_{idx + 1}"
                    trace_path = artifacts_dir / f"{stem}{suffix}.trace.zip"
                    ctx.tracing.stop(path=str(trace_path))
                    if trace_path.exists() and idx == 0:
                        request.node.user_properties.append(("trace", trace_path.name))
                else:
                    ctx.tracing.stop()

        for ctx in list(browser.contexts):
            with suppress(Exception):
                ctx.close()


@pytest.fixture(autouse=True)
def _track_and_close_stores() -> Iterator[None]:
    """Ensure every Store pool opened during a test closes cleanly before schema teardown."""
    created: list[store.Store] = []
    orig_init = store.Store.__init__

    def tracked_init(self: store.Store, cfg: store.Settings) -> None:
        orig_init(self, cfg)
        created.append(self)

    store.Store.__init__ = tracked_init  # type: ignore[method-assign]
    try:
        yield
    finally:
        store.Store.__init__ = orig_init  # type: ignore[method-assign]
        for instance in reversed(created):
            close_fn = getattr(instance, "close", None)
            if callable(close_fn):
                with suppress(Exception):
                    close_fn()


@pytest.fixture
def pg_dsn_factory() -> Iterator[Callable[[], str]]:
    """Provision one or more isolated disposable schemas in `agentos_test` per test."""
    base_url = test_database_url()
    with ExitStack() as stack:

        def make_dsn() -> str:
            _schema, scoped_dsn = stack.enter_context(temporary_test_schema(base_url))
            return scoped_dsn

        yield make_dsn


@pytest.fixture
def pg_dsn(pg_dsn_factory: Callable[[], str]) -> str:
    """Provision a single disposable schema DSN in `agentos_test` for a test."""
    return pg_dsn_factory()


@pytest.fixture
def demo_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    """Opt archived scenarios into their former catalog only in the temporary test workspace."""
    monkeypatch.setattr(store, "TOOL_NAMES", tuple(TOOL_PARAMS))
    monkeypatch.setattr(api, "TOOL_NAMES", tuple(TOOL_PARAMS))
    for name, spec in TOOL_PARAMS.items():
        monkeypatch.setitem(runtime.TOOL_PARAMS, name, spec)
    initialize = store.Store.initialize

    def initialize_demo(workspace: store.Store) -> None:
        initialize_schema = getattr(workspace, "initialize_schema", None)
        if callable(initialize_schema):
            initialize_schema()
            with workspace.connection() as db:
                fresh = db.execute("SELECT 1 FROM workspaces LIMIT 1").fetchone() is None
        else:
            fresh = True
        initialize(workspace)
        if fresh:
            with workspace.connection(True) as db:
                db.execute(
                    "UPDATE versions SET tools = %s WHERE agent = 'general' AND version = 1",
                    (jsonb(["weather"]),),
                )

    monkeypatch.setattr(store.Store, "initialize", initialize_demo)
