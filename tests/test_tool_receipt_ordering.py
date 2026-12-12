import asyncio
import json

import httpx
from langchain_core.messages import AIMessage
from test_deep_worker import instruction, reply
from test_harness_review_followups import tools_for, workspace  # noqa: F401
from test_workspace_delegation_graph import OWNER, define

from agentos import mcp_connections as mcp
from agentos.runtime import ChatModel, Worker
from agentos.tool_batch import ToolBatch, before_receipt


async def test_two_history_reads_then_saved_result(workspace, monkeypatch):  # noqa: F811
    tool = tools_for(workspace, False, ("lookup", True))["lookup"]["id"]
    agent = define(workspace, "Reader", tools=[tool])
    thread = workspace.enqueue(OWNER, "Compare two records", "mixed", agent=agent["id"])[
        "thread_id"
    ]

    async def lookup(store, run, entry, args):
        if args["record"] == "A":
            return "First record."
        return {"document": "\n".join(f"record line {i}" for i in range(1800))}

    monkeypatch.setattr(mcp, "invoke", lookup)
    turns = 0

    def respond(req):
        nonlocal turns
        turns += 1
        if turns <= 2:
            key = "A" if turns == 1 else "B"
            return reply(instruction(tool, {"record": key}, f"seed-{key}"))
        if turns == 3:
            with workspace.connection() as db:
                paths = [
                    (
                        f"history-{r['call_id'][-1]}",
                        {"file_path": "/run_history/" + r["model_turn"]},
                    )
                    for r in db.execute("SELECT call_id,model_turn FROM tool_calls ORDER BY seq")
                ]
            assert [key for key, _ in paths] == ["history-A", "history-B"]
            paths.append(
                ("saved", {"file_path": "/large_tool_results/seed-B", "offset": 1581, "limit": 190})
            )
            return reply(
                {
                    "tool_calls": [
                        instruction("read_file", args, key)["tool_calls"][0] for key, args in paths
                    ]
                }
            )
        results = json.loads(req.content)["messages"][-3:]
        assert [msg["tool_call_id"] for msg in results] == ["history-A", "history-B", "saved"]
        for result, marker in zip(results, ["seed-A", "seed-B", "record line 1582"], strict=True):
            assert marker in json.loads(result["content"])["data"]
        return reply({"content": "Compared both records."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        await asyncio.wait_for(Worker(workspace, ChatModel(http), None).once(), timeout=8)
    detail = workspace.thread(OWNER, thread)
    assert turns == 4 and detail["status"] == "completed"
    assert detail["messages"][-1]["text"] == "Compared both records."
    with workspace.connection() as db:
        receipts = db.execute(
            "SELECT call_id,status,model_turn,run FROM tool_calls WHERE name='read_file' ORDER BY seq"
        ).fetchall()
    assert [(r["call_id"], r["status"]) for r in receipts] == [
        ("history-A", "completed"),
        ("history-B", "completed"),
        ("saved", "completed"),
    ]
    assert len({(r["model_turn"], r["run"]) for r in receipts}) == 1


async def test_cancelled_middle_slot_preserves_predecessor_order():
    batch = ToolBatch({"read_file"}, serial=False)
    msg = AIMessage(
        content="",
        id="turn",
        tool_calls=[
            {"id": key, "name": "read_file", "args": {}} for key in ("first", "middle", "last")
        ],
    )
    release = asyncio.Event()
    entered = {key: asyncio.Event() for key in ("first", "middle", "last")}
    committed = []

    async def call(key):
        async with batch.slot(msg, key, 1):
            entered[key].set()
            if key == "first":
                await release.wait()
            await before_receipt()
            committed.append(key)

    first, middle, last = [asyncio.create_task(call(key)) for key in entered]
    try:
        await asyncio.wait_for(asyncio.gather(*(e.wait() for e in entered.values())), 2)
        middle.cancel()
        done, _ = await asyncio.wait({middle}, timeout=1)
        assert middle in done and middle.cancelled()
        assert not last.done()
    finally:
        release.set()
        await asyncio.wait_for(asyncio.gather(first, middle, last, return_exceptions=True), 2)
    assert committed == ["first", "last"] and not batch.turns
