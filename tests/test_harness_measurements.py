"""The trial capture counts resumption and accepted child work, not only the first run."""

from harness_acceptance.matched import measurements
from test_workspace_delegation_graph import OWNER

from agentos.store import Settings, Store


def test_physical_attempts_and_unknown_usage(tmp_path):
    store = Store(Settings(tmp_path / "qa.db", password="test"))
    store.initialize()
    thread = store.enqueue(OWNER, "Question", "test", agent="general")["thread_id"]
    run = store.claim()
    for call in ("stopped", "normal", "grade"):
        store.trace(run, "model_request", {
            "request_id": call, "stage": "verification" if call == "grade" else "agent"
        })
    store.model_call(run, "normal", "model", 30, 15, 10)
    store.model_call(run, "grade", "model", None, None)
    store.finish(run, "completed", "done")
    with store.connection() as db:
        row = measurements(db, thread)
    assert row["attempts"] == 3 and row["turns"] == 2
    assert row["model_receipts"][0]["cached_input"] == 10
    assert row["model_receipts"][1]["stage"] == "verification"
    assert row["model_receipts"][1]["input"] is None and row["child_runs"] == []
