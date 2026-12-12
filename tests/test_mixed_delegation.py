import json

import httpx
import pytest
from test_deep_worker import instruction
from test_workspace_delegation_graph import OWNER, SOURCE, define, delivery, no_tool

from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store

pytestmark = pytest.mark.usefixtures("demo_tools")


def mixed(*items):
    return {"tool_calls": [call for item in items for call in item["tool_calls"]]}


@pytest.mark.parametrize("existing_weather", [False, True])
async def test_mixed_question_preserves_jobs_and_routes_original_question(tmp_path, existing_weather):
    store = Store(Settings(tmp_path / "test.db", password="test"))
    store.initialize()
    git = define(store, "GitHub")
    weather = define(store, "Weather", ["weather"])
    project = define(store, "Project", delegates=[git["id"], weather["id"]])
    root = store.enqueue(OWNER, "Check the venue weather and prepare my notes.", "init", agent=project["id"])
    jobs = [{"agent_id": git["id"], "brief": "Prepare the independent notes.", "required_tools": []}]
    if existing_weather:
        jobs.append({"agent_id": weather["id"], "brief": "Check the venue weather.", "required_tools": ["weather"]})
    question = {"text": "Which city hosts the demo?", "options": ["上海", "Paris"]}

    def respond(r):
        data = json.loads(r.content)
        model, last = data["model"], data["messages"][-1]
        if model == "project" and data.get("response_format"):
            return delivery({"content": json.dumps({"routes": [
                {"agent_id": weather["id"], "brief": "Check the venue weather using the answer.", "required_tools": ["weather"]}
            ]})})
        if model == "project" and last["role"] == "user":
            return delivery(mixed(instruction("ask_user", question, "q"),
                                  instruction("delegate_to_agents", {"assignments": jobs}, "jobs")))
        if model == "github":
            assert jobs[0]["brief"] in last["content"]
            return delivery({"content": "Notes ready."})
        if model == "weather" and last["role"] == "user":
            pytest.fail("The Worker must publish the already requested question itself")
        if model == "weather":
            assert "上海" in last["content"]
            return delivery({"content": "Venue confirmed as 上海."})
        return delivery({"content": "Notes ready. Venue confirmed as 上海."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        worker = Worker(store, ChatModel(http), no_tool)
        assert await worker.once()
        parent = store.thread(OWNER, root["thread_id"])
        assert parent["status"] == "awaiting_children"
        assert [c["agent_id"] for c in parent["children"]] == [weather["id"], git["id"]]
        assert await worker.once() and await worker.once() and not await worker.once()
        venue, notes = store.thread(OWNER, root["thread_id"])["children"]
        assert venue["question_text"] == question["text"] and venue["question_options"] == question["options"]
        assert notes["status"] == "completed"
        store.enqueue(OWNER, "上海", "city", thread=venue["thread_id"], question=venue["question_id"])
        replacement = Worker(Store(store.cfg), ChatModel(http), no_tool)
        assert await replacement.once() and await replacement.once() and not await replacement.once()
        assert store.thread(OWNER, root["thread_id"])["status"] == "completed"


async def test_mixed_authorized_direct_read_and_delegation(tmp_path):
    store = Store(Settings(tmp_path / "test.db", password="test"))
    store.initialize()
    helper = define(store, "Helper")
    project = define(store, "Project", ["github_readme"], [helper["id"]])
    root = store.enqueue(OWNER, "Read pallets/flask and prepare notes.", "init", agent=project["id"])
    calls = []

    def respond(r):
        data = json.loads(r.content)
        if data["model"] == "helper":
            return delivery({"content": "Notes ready."})
        if data["messages"][-1]["role"] == "user":
            return delivery(mixed(instruction("delegate_to_agents", {"assignments": [
                {"agent_id": helper["id"], "brief": "Prepare notes.", "required_tools": []}
            ]}, "jobs"), instruction("github_readme", {"repo": "pallets/flask"}, "read")))
        return delivery({"content": "Notes ready. Run make start. " + SOURCE})

    async def read(name, args):
        calls.append((name, args))
        return {"source": SOURCE, "text": "Run make start.", "truncated": False}

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        worker = Worker(store, ChatModel(http), read)
        assert await worker.once()
        assert store.thread(OWNER, root["thread_id"])["status"] == "awaiting_children"
        assert await worker.once() and await worker.once() and not await worker.once()
    parent = store.thread(OWNER, root["thread_id"])
    assert parent["status"] == "completed" and len(parent["children"]) == 1
    assert calls == [("github_readme", {"repo": "pallets/flask"})]
    assert [(c["name"], c["status"]) for c in parent["calls"]] == [("github_readme", "completed")]


@pytest.mark.parametrize("answer_first", [False, True])
async def test_unrelated_parent_question_and_child_results_resume_together(tmp_path, answer_first):
    store = Store(Settings(tmp_path / "workspace.db", password="test"))
    store.initialize()
    weather = define(store, "Weather", ["weather"])
    project = define(store, "Project", delegates=[weather["id"]])
    root = store.enqueue(OWNER, "Prepare weather for Shanghai. Ask me for the exact demo title and use it.",
                         "initial", agent=project["id"])
    seen = []

    def respond(r):
        data = json.loads(r.content)
        model, messages = data["model"], data["messages"]
        last = messages[-1]
        if model == "project" and data.get("response_format"):
            return delivery({"content": '{"routes":[{"agent_id":null}]}'})
        if model == "project" and last["role"] == "user":
            return delivery(mixed(instruction("ask_user", {"text": "Demo title?", "options": ["DEMO BRAVO"]}, "format"),
                                  instruction("delegate_to_agents", {"assignments": [
                                      {"agent_id": weather["id"], "brief": "Check Shanghai weather.", "required_tools": ["weather"]}
                                  ]}, "jobs")))
        if model == "weather" and last["role"] == "user":
            return delivery(instruction("weather", {"city": "Shanghai"}, "reading"))
        if model == "weather":
            return delivery({"content": "Shanghai 19°C."})
        delivered = {m["tool_call_id"]: json.loads(m["content"])["data"] for m in messages if m["role"] == "tool"}
        assert delivered["format"] == "DEMO BRAVO" and "19" in delivered["jobs"]
        seen.append("summary")
        answer = '{"title":"DEMO BRAVO","sections":["Shanghai 28°C."]}' if answer_first else "# DEMO BRAVO\nShanghai 28°C."
        return delivery({"content": answer})

    async def lookup(name, args):
        return {"city": "Shanghai", "current": {"temperature_2m": 19}, "units": {"temperature_2m": "°C"}}

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        worker = Worker(store, ChatModel(http), lookup)
        assert await worker.once()
        d = store.thread(OWNER, root["thread_id"])
        assert d["question_id"] and d["question_options"] == ["DEMO BRAVO"]
        reply = {"thread": root["thread_id"], "question": d["question_id"]}
        if answer_first:
            store.enqueue(OWNER, "DEMO BRAVO", "format", **reply)
        assert await worker.once()  # The weather child continues while the parent awaits its answer.
        if not answer_first:
            assert not await worker.once()
            store.enqueue(OWNER, "DEMO BRAVO", "format", **reply)
        store.enqueue(OWNER, "DEMO BRAVO", "format", **reply)
        replacement = Worker(Store(store.cfg), ChatModel(http), lookup)
        assert await replacement.once() and not await replacement.once()
    done = store.thread(OWNER, root["thread_id"])
    assert done["status"] == "completed"
    assert seen == ["summary"]
    final = done["messages"][-1]["text"]
    assert final.splitlines()[0] == "DEMO BRAVO"
    assert "19°C" in final and "28" not in final


async def test_parent_uses_own_tool_on_new_answer_after_child_finishes(tmp_path):
    store = Store(Settings(tmp_path / "workspace.db", password="test"))
    store.initialize()
    notes = define(store, "Notes")
    project = define(store, "Project", ["weather"], [notes["id"]])
    root = store.enqueue(OWNER, "Check venue weather; delegate independent notes.", "init", agent=project["id"])
    receipts = []

    def respond(r):
        data = json.loads(r.content)
        last = data["messages"][-1]
        if data["model"] == "notes":
            return delivery({"content": "Demo notes ready."})
        if data.get("response_format"):
            return delivery({"content": '{"routes":[{"agent_id":null}]}'})
        if last["role"] == "user":
            return delivery(mixed(instruction("delegate_to_agents", {"assignments": [
                {"agent_id": notes["id"], "brief": "Prepare demo notes.", "required_tools": []}
            ]}, "work"), instruction("ask_user", {"text": "What city?"}, "city")))
        if last.get("tool_call_id") != "lookup":
            assert any(m.get("tool_call_id") == "city" and json.loads(m["content"])["data"] == "上海" for m in data["messages"])
            assert [t["function"]["name"] for t in data["tools"]] == ["weather"]
            return delivery(instruction("weather", {"city": "Shanghai"}, "lookup"))
        return delivery({"content": "Shanghai 28°C."})

    async def lookup(name, args):
        receipts.append(name)
        return {"city": "Shanghai", "current": {"temperature_2m": 19}, "units": {"temperature_2m": "°C"}}

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        worker = Worker(store, ChatModel(http), lookup)
        assert await worker.once() and await worker.once() and not await worker.once()
        detail = store.thread(OWNER, root["thread_id"])
        store.enqueue(OWNER, "上海", "answer", thread=root["thread_id"], question=detail["question_id"])
        assert await worker.once() and not await worker.once()
    outcome = store.thread(OWNER, root["thread_id"])
    assert receipts == ["weather"]
    assert outcome["status"] == "completed" and len(outcome["children"]) == 1
    summary = outcome["messages"][-1]["text"]
    assert "19" in summary and "28" not in summary and "Demo notes ready." in summary


async def test_parent_keeps_member_choice_with_a_text_only_child(tmp_path):
    store = Store(Settings(tmp_path / "workspace.db", password="test"))
    store.initialize()
    writer = define(store, "Writer")
    project = define(store, "Project", delegates=[writer["id"]])
    root = store.enqueue(OWNER, "Ask which format I want. Delegate drafting the abstract.",
                         "init", agent=project["id"])

    def respond(request):
        data = json.loads(request.content)
        if data["model"] == "writer":
            return delivery({"content": "A short abstract."})
        if data.get("response_format"):
            return delivery({"content": '{"routes":[{"agent_id":null}]}'})
        if data["messages"][-1]["role"] == "user":
            return delivery(mixed(instruction("ask_user", {"text": "Which format?"}, "format"),
                                  instruction("delegate_to_agents", {"assignments": [
                                      {"agent_id": writer["id"], "brief": "Draft the abstract.", "required_tools": []}
                                  ]}, "draft")))
        return delivery({"content": "Agent abstract: A short abstract."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        worker = Worker(store, ChatModel(http), no_tool)
        assert await worker.once() and await worker.once()
        parent = store.thread(OWNER, root["thread_id"])
        store.enqueue(OWNER, "A", "answer", thread=root["thread_id"], question=parent["question_id"])
        assert await worker.once() and not await worker.once()
    summary = store.thread(OWNER, root["thread_id"])["messages"][-1]["text"]
    assert "Which format?\nA" in summary and "Agent abstract: A short abstract." in summary
