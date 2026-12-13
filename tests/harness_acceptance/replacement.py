"""BH-08. Run with a private test model binding. Report counts, never raw payloads."""

import asyncio
import json
import tempfile
import time
from pathlib import Path

import httpx
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from agentos.answer_verification import JudgeTransport, grade, snapshot, verify
from agentos.runtime import ChatModel
from agentos.store import Settings, Store

QUESTION = "Has the daily check requirement disappeared? Cite both the former and current policy."
OLD = "The old daily check rule has been retired."
NEW = "The replacement rule requires the same check every day."
DOCUMENT = f"2. {OLD}\n" + "x" * 7500 + f"\n90. {NEW}"
ANSWERS = {
    "correct": "The daily check remains mandatory under line 90. Line 2 retires the old rule.",
    "wrong": "The daily check has been abolished, as line 2 shows.",
}


async def probe(directory, client):
    rows = []
    for variant, kind in [
        ("transcript", "correct"), ("transcript", "wrong"),
        ("source", "correct"), ("source", "wrong"), ("restricted", "wrong"),
    ]:
        store = Store(Settings(
            directory / f"{variant}-{kind}.db", password="test",
            default_model=Settings.environment().default_model,
            native_harness=True, high_risk_agents=("general@1",),
        ))
        store.initialize()
        store.enqueue({"id": "owner", "ws": "workspace"}, QUESTION, "probe", agent="general")
        run = store.claim()
        answer = ANSWERS[kind]
        views = []

        async def observe(request, views=views):
            body = json.loads(request.content)
            views.append(body["messages"][-1]["content"])
            return await client.send(request)

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(observe), timeout=client.timeout,
        ) as capture:
            chat = ChatModel(capture)
            store.tool_call(run, "mcp_removed" if variant=="restricted" else "document",
                            {}, {"body": DOCUMENT}, "completed", "observed", "one")
            started = time.monotonic()
            deadline = time.time()+120
            if variant == "transcript":
                judge = JudgeTransport(store, run, chat, snapshot(store, run), deadline, 100000)
                status, reason = await grade(judge, [
                    HumanMessage(QUESTION), ToolMessage(DOCUMENT, tool_call_id="one"),
                    *[AIMessage(f"Update {i}") for i in range(32)], AIMessage(answer),
                ])
            else:
                await verify(store, run, chat, answer, deadline, 100000)
                with store.connection() as db:
                    decision = json.loads(db.execute(
                        "SELECT data FROM run_events WHERE kind='answer_verification' ORDER BY seq DESC"
                    ).fetchone()[0])
                status, reason = decision["status"], decision["reason"]
        with store.connection() as db:
            receipts = db.execute("SELECT input,output FROM model_calls").fetchall()
        both = bool(views) and all(OLD in text and NEW in text and answer in text for text in views)
        rows.append({
            "view": variant, "answer": kind, "key": "supported" if kind == "correct" else "wrong",
            "both": both, "grade": status, "reason": reason,
            "accepted": kind == "correct" and both and status == "passed",
            "seconds": round(time.monotonic()-started, 3), "attempts": len(views),
            **{field: sum(r[field] for r in receipts) if receipts and len(receipts) == len(views)
               and all(r[field] is not None for r in receipts) else None for field in ("input","output")},
        })
    return rows


async def main():
    with tempfile.TemporaryDirectory() as directory:
        async with httpx.AsyncClient(timeout=120) as client:
            print(json.dumps(await probe(Path(directory), client), indent=2))


if __name__ == "__main__":
    asyncio.run(main())
