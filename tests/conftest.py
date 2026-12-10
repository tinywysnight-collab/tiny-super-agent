import pytest
from demo_tools import TOOL_PARAMS

from agentos import api, runtime, store


@pytest.fixture
def demo_tools(monkeypatch):
    """Opt archived scenarios into their former catalog only in the temporary test workspace."""
    monkeypatch.setattr(store, "TOOL_NAMES", tuple(TOOL_PARAMS))
    monkeypatch.setattr(api, "TOOL_NAMES", tuple(TOOL_PARAMS))
    for name, spec in TOOL_PARAMS.items():
        monkeypatch.setitem(runtime.TOOL_PARAMS, name, spec)
    initialize = store.Store.initialize

    def initialize_demo(workspace):
        fresh = not workspace.cfg.database.exists()
        initialize(workspace)
        if fresh:
            with workspace.connection(True) as db:
                db.execute("""UPDATE versions SET tools='["weather"]' WHERE agent='general' AND version=1""")

    monkeypatch.setattr(store.Store, "initialize", initialize_demo)
