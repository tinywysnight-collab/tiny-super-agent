import json

import httpx
import pytest
from demo_tools import TOOL_PARAMS

from agentos import api, runtime, store

STATUS = "Platform status (not a new user request"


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


@pytest.fixture(autouse=True)
def conversation_requests(request, monkeypatch):
    """Let scripted models answer the conversation without parsing trailing platform status.

    Tests marked ``raw_requests`` receive the exact provider payload and own its assertions.
    """
    if request.node.get_closest_marker("raw_requests"):
        return
    start = httpx.MockTransport.__init__

    def without_status(outgoing):
        try:
            body = json.loads(outgoing.content)
            last = body["messages"][-1]
            text, marker, _ = last["content"].partition(STATUS)
            if not marker:
                text, marker, _ = text.rpartition("[Budget: turn ")
                if text and not text.endswith("\n\n"):
                    return outgoing
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            return outgoing
        if not marker or last["role"] != "user":
            return outgoing
        if text:
            last["content"] = text.removesuffix("\n\n")
        else:
            body["messages"].pop()
        headers = {k: v for k, v in outgoing.headers.items() if k != "content-length"}
        return httpx.Request(outgoing.method, outgoing.url, headers=headers, json=body)

    def init(transport, handler):
        start(transport, lambda outgoing: handler(without_status(outgoing)))

    monkeypatch.setattr(httpx.MockTransport, "__init__", init)
