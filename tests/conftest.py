from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack, suppress

import pytest
from demo_tools import TOOL_PARAMS
from pg_harness import temporary_test_schema, test_database_url

from agentos import api, runtime, store
from agentos.db import jsonb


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
