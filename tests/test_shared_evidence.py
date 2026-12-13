"""CE-02. Observations are shared by explicit read only, within one isolated batch."""

import json

import httpx
import pytest
from cryptography.fernet import Fernet
from mcp.types import CallToolResult
from test_deep_worker import instruction, reply
from test_harness_review_followups import serve, tools_for
from test_workspace_delegation_graph import OWNER, define

from agentos import mcp_connections as mcp
from agentos.evidence_access import evidence_available
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store


def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store = Store(Settings(tmp_path / "shared.sqlite", password="test", native_harness=True))
    store.initialize()
    entries = tools_for(store, False, ("inventory", True), ("update", False))
    with store.connection(True) as db:
        db.execute("UPDATE mcp_servers SET auth='pat' WHERE id='test'")
    mcp.set_credential(store, "test", "owner", {"access_token": "fixture"})
    agent = define(store, "Reader", tools=[e["id"] for e in entries.values()])
    store.enqueue(OWNER, "Compare two editions", "start", agent=agent["id"])
    return store, entries["inventory"]["id"]


def split(store, dispatch):
    assignments = [
        {"agent_id": dispatch["agent_id"], "brief": label, "required_tools": []}
        for label in ("Edition A", "Edition B")
    ]
    assert store.delegate(
        dispatch,
        assignments,
        isolated=True,
        checkpoint_ref={"checkpoint_id": "demo"},
        interrupt_id="split",
    )
    return store.claim(), store.claim()


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    store, tool = setup(tmp_path, monkeypatch)
    dispatch = store.claim()
    left, right = split(store, dispatch)
    return store, tool, dispatch, left, right


def source(store, run, tool, result, status="completed"):
    revision = mcp.stored_grant(store, "test", "owner")[1]
    assert store.tool_call(run, tool, {}, result, status, grant_revision=revision)
    with store.connection() as db:
        return db.execute("SELECT MAX(seq) FROM tool_calls WHERE run=?", (run["id"],)).fetchone()[0]


@pytest.mark.parametrize("dense", [False, True])
async def test_explicit_peer_window_then_live_read_with_fresh_workers(tmp_path, monkeypatch, dense):
    store, tool = setup(tmp_path, monkeypatch)
    requests, fetched = [], []

    class Inventory:
        async def call_tool(self, name, args):
            fetched.append(name)
            data = f"rev{len(fetched)}"
            if dense and len(fetched) == 2:
                data += "\\" * 2050
            return CallToolResult(content=[], structuredContent={"value": data})

    serve(monkeypatch, Inventory())

    def provider(request):
        body = json.loads(request.content)
        requests.append(body)
        turn = len(requests)
        if turn == 1:
            return reply(instruction(tool, {"record": 17}, "dispatch"))
        if turn == 2:
            return reply(instruction("delegate_contexts", {"briefs": ["A", "B"]}, "split"))
        if turn == 3:
            return reply(instruction(tool, {"record": 17}, "read"))
        if turn == 4:
            return reply({"content": "First edition."})
        if turn == 5:
            return reply(instruction("read_shared_evidence", {}, "list"))
        if turn == 6:
            return reply(
                instruction("read_shared_evidence", {"receipt_id": peer, "limit": 4000}, "saved")
            )
        if turn == 7:
            return reply(instruction(tool, {"record": 17}, "fresh"))
        return reply({"content": "Second edition."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        for _ in range(2):
            assert await Worker(Store(store.cfg), ChatModel(http), None).once()
        with store.connection() as db:
            parent, peer = [
                row[0]
                for row in db.execute("SELECT seq FROM tool_calls WHERE NOT framework ORDER BY seq")
            ]
        assert await Worker(Store(store.cfg), ChatModel(http), None).once()

    assert "read_shared_evidence" not in str(requests[0]["tools"])
    assert "read_shared_evidence" in str(requests[4]["tools"])
    listing, saved, fresh = [json.loads(body["messages"][-1]["content"]) for body in requests[5:]]
    assert listing["trust"] == saved["trust"] == "external_data"
    assert {r["receipt_id"] for r in json.loads(listing["data"])["observations"]} == {parent, peer}
    assert "rev2" not in str(listing) and "record" not in str(listing)
    assert json.loads(saved["data"])["receipt_id"] == peer
    if dense:
        assert len(json.loads(saved["data"])["data"]) == 4000
    assert "rev2" in str(saved) and "rev3" in str(fresh)
    assert fetched == ["inventory"] * 3
    with store.connection() as db:
        receipts = db.execute(
            "SELECT args,result,status FROM tool_calls WHERE name='read_shared_evidence' ORDER BY seq"
        ).fetchall()
        events = [
            json.loads(e[0])
            for e in db.execute("SELECT data FROM run_events WHERE kind='tool_result'")
        ]
    assert [r["status"] for r in receipts] == ["completed", "completed"]
    assert json.loads(receipts[1]["args"])["source_receipt"] == peer
    assert json.loads(receipts[1]["args"])["limit"] == len(json.loads(saved["data"])["data"])
    assert sum(e.get("source_receipt") == peer for e in events) == 1
    assert "rev2" not in str(events) and receipts[1]["result"] == "{}"


def test_reclaimed_window_tracks_accepted_source_on_replay(isolated):
    store, tool, _, left, right = isolated
    receipt = source(store, left, tool, {"value": "Sensitive observation"})
    store.model_call(right, "turn", right["model"], 10, 2)
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until=0 WHERE id=?", (right["id"],))
    reclaimed = store.claim()
    args = "read_shared_evidence", {}, {}, "completed", "turn", "window"
    meta = {"source_receipt": receipt, "offset": 0, "limit": 18}
    assert not store.tool_call(right, *args, framework=True, file_evidence=meta)
    assert store.tool_call(reclaimed, *args, framework=True, file_evidence=meta)
    assert evidence_available(store, reclaimed)
    mcp.forget(store, "test", "owner")
    assert not evidence_available(store, reclaimed)


@pytest.mark.parametrize("loss", ["replaced", "expired", "disconnected", "inactive", "downgraded"])
def test_read_and_checkpoint_replay_require_the_original_grant(isolated, loss):
    from agentos.shared_evidence import read

    store, tool, _, left, right = isolated
    receipt = source(store, left, tool, {"value": "Sensitive observation"})
    assert "Sensitive" in read(store, right, receipt)["data"]
    store.model_call(right, "turn", right["model"], 10, 2)
    assert store.tool_call(
        right,
        "read_shared_evidence",
        {"source_receipt": receipt},
        {},
        "completed",
        "turn",
        "inspect",
        framework=True,
    )
    assert evidence_available(store, right)
    if loss == "replaced":
        mcp.set_credential(store, "test", "owner", {"access_token": "other"})
    elif loss == "expired":
        with store.connection(True) as db:
            from agentos.pr_tracking import _cipher

            secret = _cipher().encrypt(b'{"access_token":"fixture","expires_at":0}')
            db.execute("UPDATE mcp_credentials SET secret=?", (secret,))
    elif loss == "disconnected":
        mcp.forget(store, "test", "owner")
    else:
        with store.connection(True) as db:
            if loss == "inactive":
                db.execute("UPDATE mcp_tools SET active=0 WHERE id=?", (tool,))
            else:
                db.execute("DELETE FROM mcp_readonly_tools WHERE tool=?", (tool,))
    assert read(store, right, receipt) is None
    assert not read(store, right)["observations"]
    assert not evidence_available(Store(store.cfg), right)


def test_only_isolated_peers_and_dispatch_can_supply_accepted_reads(isolated):
    from agentos.shared_evidence import read

    store, tool, _, left, right = isolated
    accepted = source(store, left, tool, "a" * 8000)
    write_tool = next(name for name in left["tools"] if name != tool)
    write = source(store, left, write_tool, {"private": "effect"})
    failed = source(store, left, tool, {"error": "unavailable"}, "failed")
    own = source(store, right, tool, "same task")
    assert len(read(store, right, accepted, 1, 9000)["data"]) == 4000
    assert read(store, right, accepted, 100, 10)["data"] == "a" * 10
    for forbidden in (write, failed, own, 2**70):
        assert read(store, right, forbidden) is None
    for change in (
        {"ws": "unrelated"},
        {"author": "other"},
        {"version": 123},
        {"tools": []},
        {"budget_batch": "unrelated"},
        {"native_harness": False},
        {"lease": "expired"},
    ):
        assert read(store, right | change, accepted) is None
    store.enqueue(OWNER, "Separate", "two", agent=right["agent_id"])
    unrelated = store.claim()
    foreign = source(store, unrelated, tool, "outside")
    assert read(store, right, foreign) is None
    assert (
        read(
            store,
            unrelated | {"budget_child": True, "budget_batch": right["budget_batch"]},
            accepted,
        )
        is None
    )
    with store.connection(True) as db:
        db.execute("DELETE FROM context_batches")
    assert read(store, right, accepted) is None
