import json

import httpx
import pytest
from test_deep_worker import instruction
from test_mixed_delegation import mixed
from test_workspace_delegation_graph import OWNER, SOURCE, define, delivery

from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store

pytestmark = pytest.mark.usefixtures("demo_tools")


@pytest.mark.parametrize("needs_second_question", [False, True])
async def test_parent_reads_repository_supplied_after_dispatch(tmp_path, needs_second_question):
    store = Store(Settings(tmp_path / "workspace.db", password="test"))
    store.initialize()
    notes = define(store, "Notes")
    project = define(store, "Project", ["github_readme", "weather"], [notes["id"]])
    request = "Draft the intro with Notes and read the installation steps in the project repository."
    if needs_second_question:
        request += " Also get the current Shanghai weather."
    root = store.enqueue(OWNER, request, "start", agent=project["id"])
    thread = root["thread_id"]
    supplement = "Later please read another/project."
    store.enqueue(OWNER, supplement, "later", thread=thread)
    lookups = []
    actual_step = "Install with python -m pip install flask."
    question = "Use the public README?" if needs_second_question else "Which repository?"

    def respond(r):
        data = json.loads(r.content)
        last = data["messages"][-1]
        if data["model"] == "notes":
            return delivery({"content": "Introduction for the demo."})
        if data.get("response_format"):
            return delivery({"content": '{"routes":[{"agent_id":null}]}'})
        if last["role"] == "user":
            return delivery(mixed(instruction("delegate_to_agents", {"assignments": [
                {"agent_id": notes["id"], "brief": "Draft an introduction.", "required_tools": []}
            ]}, "notes"), instruction("ask_user", {"text": question}, "repo-choice")))
        if last["role"] == "tool" and "text" in last["content"] and SOURCE in last["content"]:
            quotes = [[], [actual_step]] if needs_second_question else [[actual_step]]
            return delivery({"content": json.dumps({"direct_quotes": quotes})})
        if needs_second_question and not any(m.get("tool_call_id") == "weather" for m in data["messages"]):
            return delivery(instruction("weather", {"city": "Shanghai"}, "weather"))
        return delivery(instruction("github_readme", {"repo": "pallets/flask"}, "read"))

    async def read(name, args):
        lookups.append((name, args))
        if name == "weather":
            return {"city": "Shanghai", "current": {"temperature_2m": 9}, "units": {"temperature_2m": "°C"}}
        return {"text": "Maintainers only.\n" + actual_step, "truncated": False, "source": SOURCE}

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        worker = Worker(store, ChatModel(http), read)
        assert await worker.once() and await worker.once()
        assert not await worker.once()
        detail = store.thread(OWNER, thread)
        assert detail["messages"][-1]["text"] == question
        initial = "Yes" if needs_second_question else "pallets/flask"
        store.enqueue(OWNER, initial, "initial-answer", thread=thread, question=detail["question_id"])
        assert await worker.once()
        if needs_second_question:
            detail = store.thread(OWNER, thread)
            assert detail["status"] == "waiting" and lookups == [("weather", {"city": "Shanghai"})]
            assert "Which GitHub repository" in detail["messages"][-1]["text"]
            for _ in range(2):
                store.enqueue(OWNER, "pallets/flask", "confirmed", thread=thread, question=detail["question_id"])
            replacement = Worker(Store(store.cfg), ChatModel(http), read)
            assert await replacement.once()

    expected = [("weather", {"city": "Shanghai"})] if needs_second_question else []
    assert lookups == [*expected, ("github_readme", {"repo": "pallets/flask"})]
    detail = store.thread(OWNER, thread)
    answers = [m["text"] for m in detail["messages"] if m["run_state"] == "completed" and m["role"] == "assistant"]
    assert len(answers) == 1 and "Introduction for the demo." in answers[0]
    assert actual_step in answers[0] and SOURCE in answers[0]
    assert "Maintainers only." not in answers[0]
    if needs_second_question:
        assert "Shanghai" in answers[0] and "9°C" in answers[0]
    assert sum(m["role"] == "user" and m["text"] == "pallets/flask" for m in detail["messages"]) == 1
    next_run = store.claim()
    assert next_run["input"] == supplement and next_run["delegation_results"] is None
    assert [i["text"] for i in next_run["engine_inputs"]] == [supplement]
