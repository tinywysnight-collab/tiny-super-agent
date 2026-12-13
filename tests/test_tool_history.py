import base64
import json

import httpx
import pytest
from demo_tools import Adapter

from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store

pytestmark = pytest.mark.usefixtures("demo_tools")


@pytest.mark.parametrize("complete", [True, False])
async def test_readme_receipt_preserves_returned_text_and_extent(tmp_path, complete):
    readme = ("简介\n" * 11000 + "## Setup\nRun make start.").encode()
    content = readme if complete else readme[:900]
    source = "https://github.com/octo/app/blob/main/README.md"

    def github(request):
        assert request.url.path == "/repos/octo/app/readme"
        return httpx.Response(
            200,
            json={
                "content": base64.b64encode(content).decode(),
                "size": len(readme),
                "html_url": source,
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(github)) as http:
        result = await Adapter(http).call("github_readme", {"repo": "octo/app"})
    assert result["text"] == content.decode("utf-8", "replace")
    assert result["truncated"] is (not complete)
    assert result["source"] == source

    store = Store(Settings(tmp_path / "test.db", password="test"))
    store.initialize()
    user = {"ws": "workspace", "id": "owner"}
    reader = store.save_agent(
        user, {"name": "Reader", "instructions": "Read", "tools": ["github_readme"], "model": ""}
    )
    task = store.enqueue(user, "Read octo/app", "first", agent=reader["id"])
    run = store.claim()
    store.tool_call(run, "github_readme", {"repo": "octo/app"}, result, "completed")
    store.finish(run, "completed", "Read the README.")
    store.enqueue(user, "What setup steps did you find?", "followup", thread=task["thread_id"])
    evidence = next(message for message in store.claim()["history"] if message["role"] == "tool")
    assert json.loads(evidence["text"]) == result


async def test_followup_reuses_batch_evidence_in_model_history(tmp_path):
    store = Store(Settings(tmp_path / "test.db", password="test"))
    store.initialize()
    user = {"ws": "workspace", "id": "owner"}
    task = store.enqueue(user, "Compare the two cities", "first", agent="general")
    model_requests = []

    async def respond(request):
        history = json.loads(request.content)["messages"]
        model_requests.append(history)
        if len(model_requests) == 1:
            message = {
                "tool_calls": [
                    {
                        "id": city,
                        "function": {"name": "weather", "arguments": json.dumps({"city": city})},
                    }
                    for city in ("Shanghai", "New York")
                ]
            }
        else:
            message = {"content": "Readings ready." if len(model_requests) == 2 else "Which city?"}
        return httpx.Response(200, json={"choices": [{"message": message}]})

    calls = []

    async def weather(name, args):
        calls.append(args["city"])
        return {"city": args["city"], "time": "12:05", "temperature": 15}

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        worker = Worker(store, ChatModel(http), weather)
        assert await worker.once()
        # Seed a legacy receipt from another thread to verify task-level isolation.
        store.enqueue(user, "Other thread", "other", agent="general")
        other = store.claim()
        store.tool_call(
            other, "weather", {"city": "PrivateCity"}, {"city": "PrivateCity"}, "completed"
        )
        store.finish(other, "completed", "Other result")
        store.enqueue(user, "What was the observation time?", "reply", thread=task["thread_id"])
        assert await worker.once()

    def strip_tail_notice(messages):
        copied = [dict(m) for m in messages]
        if copied and isinstance(copied[-1].get("content"), str):
            copied[-1]["content"] = copied[-1]["content"].split("\n\n[Remaining budget:", 1)[0]
        return copied

    assert "\n\n[Remaining budget:" in model_requests[1][-1]["content"]
    assert "\n\n[Remaining budget:" in model_requests[2][-1]["content"]
    assert all("\n\n[Remaining budget:" not in str(m.get("content")) for m in model_requests[2][1:-1])
    expected = strip_tail_notice(model_requests[1][1:])
    resumed = strip_tail_notice(model_requests[2][1:])
    assert resumed[:-2] == expected
    assert [m["role"] for m in resumed] == [
        "user",
        "assistant",
        "tool",
        "tool",
        "assistant",
        "user",
    ]
    assert resumed[-2]["content"] == "Readings ready."
    assert resumed[-1]["content"] == "What was the observation time?"
    assert calls == ["Shanghai", "New York"]
    assert store.thread(user, task["thread_id"])["status"] == "completed"


def test_legacy_tool_receipts_survive_resume_without_incrementing_usage(tmp_path):
    store = Store(Settings(tmp_path / "test.db", password="test"))
    store.initialize()
    user = {"ws": "workspace", "id": "owner"}
    task = store.enqueue(user, "Look up the weather", "first", agent="general")
    run = store.claim()
    with store.connection(True) as db:
        db.execute("ALTER TABLE tool_calls DROP COLUMN model_turn")
        db.execute("ALTER TABLE tool_calls DROP COLUMN call_id")
        db.execute("ALTER TABLE tool_calls DROP COLUMN framework")
        db.execute(
            "INSERT INTO tool_calls(run,name,args,result,status) VALUES (?,?,?,?,?)",
            (run["id"], "weather", '{"city":"Shanghai"}', '{"temperature":15}', "completed"),
        )
    store.initialize()
    store.finish(run, "completed", "15 degrees.")
    store.enqueue(user, "What city was that?", "next", thread=task["thread_id"])
    history = store.claim()["history"]
    assert [m["role"] for m in history] == ["user", "tool", "assistant", "user"]
    assert history[1]["args"] == {"city": "Shanghai"} and history[1]["id"]
    assert json.loads(history[1]["text"]) == {"temperature": 15}
    assert store.thread(user, task["thread_id"])["usage"]["tool_calls"] == 1
