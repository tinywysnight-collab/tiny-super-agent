import json

import httpx
import pytest
from deepagents.middleware import FilesystemMiddleware
from deepagents.middleware.patch_tool_calls import PatchToolCallsMiddleware

from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store

pytestmark = pytest.mark.usefixtures("demo_tools")


def reply(message):
    return httpx.Response(200, json={"choices": [{"message": message}]})


def instruction(name, args, identifier):
    return {
        "tool_calls": [
            {
                "id": identifier,
                "type": "function",
                "function": {
                    "name": name,
                    "arguments": json.dumps(args),
                },
            }
        ]
    }


async def test_execution_exception_fails_one_run_and_worker_completes_the_next(tmp_path):
    store = Store(Settings(tmp_path / "workspace.sqlite", password="test"))
    store.initialize()
    user = {"id": "owner", "ws": "workspace"}
    first = store.enqueue(user, "First task", "first", agent="general")["thread_id"]
    second = store.enqueue(user, "Second task", "second", agent="general")["thread_id"]
    calls = []

    def provider(request):
        calls.append(json.loads(request.content)["messages"][-1]["content"])
        if len(calls) == 1:
            raise RuntimeError("internal diagnostic")
        return reply({"content": "Second task done."})

    async def unexpected(name, args):
        pytest.fail(name)

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        worker = Worker(store, ChatModel(http), unexpected)
        assert await worker.once()
        assert await worker.once()
        assert not await worker.once()
    failed = store.thread(user, first)
    assert failed["status"] == "failed" and failed["messages"][-1]["text"] == "run_failed"
    failures = [e["data"] for e in failed["execution_log"][0]["events"] if e["kind"] == "failed"]
    assert failures == [{"error": "run_failed"}]
    assert "internal diagnostic" not in str(failed)
    assert calls == ["First task", "Second task"]
    succeeded = store.thread(user, second)
    assert succeeded["status"] == "completed"
    assert succeeded["messages"][-1]["text"] == "Second task done."


@pytest.mark.parametrize("question_id", ["unrelated-question", None])
async def test_missing_checkpoint_answer_does_not_consume_other_input(tmp_path, question_id):
    store = Store(Settings(tmp_path / "workspace.sqlite", password="test"))
    store.initialize()
    user = {"id": "owner", "ws": "workspace"}
    thread = store.enqueue(user, "Tell me the weather", "start", agent="general")["thread_id"]
    requests = []

    def provider(request):
        requests.append(json.loads(request.content)["messages"])
        if len(requests) == 1:
            store.enqueue(user, "Use Celsius", "supplement", thread=thread)
            return reply(instruction(
                "write_file", {"file_path": "/note.txt", "content": "violet-92"}, "write"
            ))
        if len(requests) == 2:
            return reply(instruction("ask_user", {"text": "Which city?"}, "city"))
        if len(requests) == 3:
            return reply(instruction("read_file", {"file_path": "/note.txt"}, "read"))
        result = requests[-1][-1]
        assert result["tool_call_id"] == "read" and "violet-92" in result["content"]
        return reply({"content": "The note says violet-92."})

    async def unexpected(name, args):
        pytest.fail(name)

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        worker = Worker(store, ChatModel(http), unexpected)
        assert await worker.once()
        waiting = store.thread(user, thread)
        store.enqueue(user, "Shanghai", "answer", thread=thread, question=waiting["question_id"])
        with store.connection(True) as db:
            db.execute(
                "UPDATE run_events SET data=json_set(data,'$.question_id',?) WHERE kind='waiting'",
                (question_id,),
            )
        assert await worker.once()
    result = store.thread(user, thread)
    assert result["status"] == "failed"
    failure = result["execution_log"][-1]
    assert failure["error"] == "checkpoint_answer_missing"
    assert len(requests) == 2
    assert not any(e["kind"] in ("tool_request", "model_request") for e in failure["events"])

    # A replacement opens the same rows a pre-upgrade Worker left behind.
    reopened = Store(store.cfg)
    reopened.initialize()
    for _ in range(2):
        reopened.enqueue(user, "Read the note", "retry", thread=thread)
    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        replacement = Worker(reopened, ChatModel(http), unexpected)
        assert await replacement.once()
        assert not await replacement.once()

    recovered = reopened.thread(user, thread)
    assert recovered["thread_id"] == thread and recovered["status"] == "completed"
    assert recovered["execution_log"][-2] == failure
    assert [(call["name"], call["status"]) for call in recovered["calls"]] == [
        ("write_file", "completed"), ("read_file", "completed"),
    ]
    assert [m["text"] for m in recovered["messages"]].count("Read the note") == 1
    assert recovered["messages"][-1]["text"] == "The note says violet-92."
    retry_input = requests[2]
    assert [m["content"] for m in retry_input if m["role"] == "user"] == [
        "Tell me the weather", "Use Celsius", "Shanghai", "Read the note",
    ]
    assert all(m["content"] != "Shanghai" for m in retry_input if m.get("tool_call_id") == "city")


async def test_checkpoint_resumes_with_new_worker_and_preserves_question(tmp_path):
    settings = Settings(tmp_path / "workspace.sqlite", password="test")
    store = Store(settings)
    store.initialize()
    user = {"id": "owner", "ws": "workspace"}
    task = store.enqueue(user, "Weather?", "original", agent="general")
    weather_calls = []
    requests = []

    async def transport(request):
        messages = json.loads(request.content)["messages"]
        requests.append(messages)
        if len(requests) == 1:
            return reply(
                instruction("ask_user", {"text": "Which city?", "options": ["北京", "上海"]}, "ask")
            )
        if len(requests) == 2:
            assert messages[-1]["role"] == "tool" and "上海" in messages[-1]["content"]
            return reply(instruction("weather", {"city": "Shanghai"}, "lookup"))
        return reply({"content": "Shanghai, 15 °C."})

    async def tool(name, args):
        weather_calls.append((name, args))
        return {"city": "Shanghai", "temperature": 15}

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        assert await Worker(store, ChatModel(http), tool).once()
        waiting = store.thread(user, task["thread_id"])
        assert waiting["status"] == "waiting"
        assert waiting["question_options"] == ["北京", "上海"]
        assert list(tmp_path.rglob("*.checkpoints/*/*.sqlite3"))
        reopened = Store(settings)
        reopened.initialize()
        assert reopened.thread(user, task["thread_id"])["question_id"] == waiting["question_id"]
        reopened.enqueue(
            user, "上海", "answer", thread=task["thread_id"], question=waiting["question_id"]
        )
        reopened.enqueue(
            user, "上海", "answer", thread=task["thread_id"], question=waiting["question_id"]
        )
        worker = Worker(reopened, ChatModel(http), tool)
        assert await worker.once()
        assert not await worker.once()
    finished = reopened.thread(user, task["thread_id"])
    assert finished["question_options"] == []
    assert [m["text"] for m in finished["messages"]] == [
        "Weather?",
        "Which city?",
        "上海",
        "Shanghai, 15 °C.",
    ]
    assert weather_calls == [("weather", {"city": "Shanghai"})]
    assert len(finished["execution_log"]) == 2
    assert len(requests) == finished["usage"]["model_requests"] == 3


@pytest.mark.parametrize("delegated,answer", [(False, "上海"), (True, "南京\n浦口区")])
async def test_question_answer_and_queued_context_survive_retry(
    tmp_path, monkeypatch, delegated, answer
):
    settings = Settings(tmp_path / "workspace.sqlite", password="test")
    store = Store(settings)
    store.initialize()
    user = {"id": "owner", "ws": "workspace"}
    thread = store.enqueue(user, "Weather?", "start", agent="general")["thread_id"]
    supplement = "请用摄氏度"
    retry = "Try again"
    question = "Which city?"
    delegate = instruction(
        "task", {"description": "Find the weather", "subagent_type": "general-purpose"}, "child"
    )
    ask = instruction("ask_user", {"text": question, "options": ["北京", "上海"]}, "ask")
    first_turns = iter([delegate, ask] if delegated else [ask])
    resumed = []

    def transport(request):
        messages = json.loads(request.content)["messages"]
        next_call = next(first_turns, None)
        if next_call:
            if next_call is ask:
                store.enqueue(user, supplement, "supplement", thread=thread)
            return reply(next_call)
        resumed.append(messages)
        if len(resumed) <= 3:
            return httpx.Response(503)
        return reply({"content": "Weather delivered."})

    async def unexpected(name, args):
        raise AssertionError(name)

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        # Load subclasses before replacing the previous-release middleware factory.
        import agentos.deep_execution  # noqa: F401

        # The Worker may be upgraded while a graph from the previous release is paused.
        with monkeypatch.context() as prior_version:
            prior_version.setattr(
                "agentos.deep_graph.ConversationMiddleware", lambda _: PatchToolCallsMiddleware()
            )
            prior_version.setattr(
                "agentos.deep_graph.MeteredFilesystemMiddleware",
                lambda backend, _, saved, **kwargs: FilesystemMiddleware(
                    backend=backend,
                    tools=["ls", "read_file", "write_file", "edit_file", "delete", "glob", "grep"],
                ),
            )
            assert await Worker(store, ChatModel(http), unexpected).once()
        waiting = store.thread(user, thread)
        assert waiting["question_options"] == ["北京", "上海"]
        restarted = Store(settings)
        restarted.initialize()
        for _ in range(2):
            restarted.enqueue(
                user, answer, "answer", thread=thread, question=waiting["question_id"]
            )
        worker = Worker(restarted, ChatModel(http), unexpected)
        assert await worker.once()
        assert restarted.thread(user, thread)["status"] == "failed"
        restarted.enqueue(user, retry, "retry", thread=thread)
        assert await worker.once()
        assert restarted.thread(user, thread)["status"] == "completed"
        assert not await worker.once()
        restarted.enqueue(user, "Remind me of my preference", "later", thread=thread)
        assert await worker.once()
    assert resumed[0] == resumed[1] == resumed[2]  # Three physical attempts for the failed turn.
    resumed = resumed[2:]
    for attempt, messages in enumerate(resumed[:2]):
        tool_answers = [m for m in messages if m.get("tool_call_id") == "ask"]
        assert [json.loads(m["content"])["data"] for m in tool_answers] == [answer]
        user_messages = [m["content"] for m in messages if m["role"] == "user"]
        assert user_messages.count(supplement) == 1
        assert user_messages.count(retry) == attempt
    # Check both child ask_user and parent task exchanges on every provider turn.
    for messages in resumed:
        for index, message in enumerate(messages):
            calls = message.get("tool_calls", [])
            results = messages[index + 1 : index + 1 + len(calls)]
            assert {item.get("tool_call_id") for item in results} == {c["id"] for c in calls}
    for messages in resumed[2:]:
        user_messages = [m["content"] for m in messages if m["role"] == "user"]
        assert user_messages.count(supplement) == user_messages.count(retry) == 1
    assert [m["text"] for m in restarted.thread(user, thread)["messages"]].count(answer) == 1


async def test_second_pending_question_retains_supplement_until_model_runs(tmp_path):
    store = Store(Settings(tmp_path / "workspace.sqlite", password="test"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    thread = store.enqueue(owner, "Plan a visit", "start", agent="general")["thread_id"]
    requests = []

    def provider(request):
        messages = json.loads(request.content)["messages"]
        requests.append(messages)
        if len(requests) == 1:
            store.enqueue(owner, "By train", "extra", thread=thread)
            return reply(
                {
                    "tool_calls": [
                        *instruction("ask_user", {"text": "City?"}, "city")["tool_calls"],
                        *instruction("ask_user", {"text": "Date?"}, "date")["tool_calls"],
                    ]
                }
            )
        return reply({"content": "Your trip is planned."})

    async def unexpected(name, args):
        raise AssertionError(name)

    answers = {"City?": "Shanghai", "Date?": "Tomorrow"}
    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        worker = Worker(store, ChatModel(http), unexpected)
        assert await worker.once()
        for _ in range(2):
            detail = store.thread(owner, thread)
            prompt = detail["messages"][-1]["text"]
            store.enqueue(
                owner, answers.pop(prompt), prompt, thread=thread, question=detail["question_id"]
            )
            assert await worker.once()
    assert not answers and store.thread(owner, thread)["status"] == "completed"
    assert len(requests) == 2
    assert [(m["role"], json.loads(m["content"])["data"] if m["role"] == "tool" else m["content"]) for m in requests[-1][-3:]] == [
        ("tool", "Shanghai"),
        ("tool", "Tomorrow"),
        ("user", "By train"),
    ]


async def test_legacy_readme_initialized_once_without_reading_again(tmp_path):
    store = Store(Settings(tmp_path / "old.sqlite", password="test"))
    store.initialize()
    user = {"id": "owner", "ws": "workspace"}
    reader = store.save_agent(
        user,
        {
            "name": "Reader",
            "instructions": "Read documents",
            "tools": ["github_readme"],
            "model": "",
        },
    )
    task = store.enqueue(user, "Read pallets/flask", "first", agent=reader["id"])
    old = store.claim()
    store.tool_call(
        old, "github_readme", {"repo": "pallets/flask"}, {"text": "legacy evidence"}, "completed"
    )
    store.finish(old, "completed", "Read.")
    seen = []
    source_requests = []

    async def transport(request):
        payload = json.loads(request.content)
        messages = payload["messages"]
        if payload.get("response_format"):
            decision_input = json.loads(messages[-1]["content"])
            assert decision_input["repository"] == "pallets/flask"
            assert decision_input["has_saved_readme"] is False  # This receipt predates source URLs.
            source_requests.append(decision_input["request"])
            plan = {
                "source": "saved",
                "document_question": decision_input["request"],
                "remaining_request": "",
                "required_tools": [],
            }
            return reply({"content": json.dumps(plan)})
        seen.append(messages)
        assert sum(m["role"] == "tool" and "legacy evidence" in m["content"] for m in messages) == 1
        return reply({"content": "legacy evidence"})

    async def unexpected(name, args):
        raise AssertionError(name)

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        for index in range(2):
            store.enqueue(
                user, f"Check earlier evidence {index}", str(index), thread=task["thread_id"]
            )
            assert await Worker(store, ChatModel(http), unexpected).once()
    assert source_requests == ["Check earlier evidence 0", "Check earlier evidence 1"]
    assert len(seen) == 2
    detail = store.thread(user, task["thread_id"])
    assert detail["status"] == "completed"
    assert [m["text"] for m in detail["messages"] if m["role"] == "assistant"] == [
        "Read.", "legacy evidence", "legacy evidence",
    ]
    assert detail["usage"]["tool_calls"] == 1
    assert detail["usage"]["model_calls"] == len(source_requests) + len(seen) == 4
