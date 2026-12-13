import json

import httpx
import pytest
from langchain_core.messages import HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from test_deep_worker import instruction, reply

from agentos.deep_graph import build_graph
from agentos.deep_model import BusinessToolError, MeteredChatModel
from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store

pytestmark = pytest.mark.usefixtures("demo_tools")


def claimed(tmp_path):
    store = Store(Settings(tmp_path / "workspace.db", password="test", default_model="alias"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    task = store.enqueue(owner, "Weather?", "one", agent="general")
    return store, owner, task, store.claim()


async def test_physical_requests_and_correlated_receipts(tmp_path):
    store, owner, task, run = claimed(tmp_path)
    payloads = []

    def provider(request):
        payloads.append(json.loads(request.content))
        if len(payloads) == 1:
            return httpx.Response(503)
        if len(payloads) == 2:
            return httpx.Response(
                200,
                json={
                    "id": "glm-response",
                    "model": "glm-5.4",
                    "choices": [
                        {
                            "message": {
                                "reasoning_content": "internal-thinking",
                                "tool_calls": [
                                    {
                                        "id": "call-weather",
                                        "function": {
                                            "name": "weather",
                                            "arguments": '{"city":"Shanghai"}',
                                        },
                                    }
                                ],
                            }
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 12,
                        "completion_tokens": 4,
                        "prompt_tokens_details": {"cached_tokens": 3},
                    },
                },
            )
        return httpx.Response(200, json={"choices": [{"message": {"content": "warm"}}]})

    schema = {
        "name": "weather",
        "description": "Weather by city",
        "parameters": {
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
        },
    }
    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        model = MeteredChatModel(
            http=http,
            base_url="https://model.test/v1",
            api_key="test-key",
            model_name="alias",
            store=store,
            run=run,
        ).bind_tools([schema])
        prompt = HumanMessage("Weather in Shanghai")
        reply = await model.ainvoke([prompt])
        assert reply.tool_calls == [
            {
                "name": "weather",
                "args": {"city": "Shanghai"},
                "id": "call-weather",
                "type": "tool_call",
            }
        ]
        assert reply.usage_metadata["total_tokens"] == 16
        args = (
            run,
            "weather",
            {"city": "Shanghai"},
            {"degrees": 18},
            "completed",
            reply.id,
            "call-weather",
        )
        assert store.tool_call(*args)
        assert store.tool_call(*args)
        await model.ainvoke(
            [prompt, reply, ToolMessage('{"degrees":18}', tool_call_id="call-weather")]
        )
    assert payloads[-1]["messages"][-2]["reasoning_content"] == "internal-thinking"
    detail = store.thread(owner, task["thread_id"])
    assert "internal-thinking" not in json.dumps(detail) and "test-key" not in json.dumps(detail)
    usage = detail["usage"]
    assert (usage["model_requests"], usage["model_calls"], usage["tool_calls"]) == (3, 2, 1)
    assert usage["total"] == 16 and usage["partial"]
    requests = [
        e["data"] for e in detail["execution_log"][0]["events"] if e["kind"] == "model_request"
    ]
    receipts = [
        e["data"] for e in detail["execution_log"][0]["events"] if e["kind"] == "model_response"
    ]
    assert [r["request_id"] for r in requests[1:]] == [r["call_id"] for r in receipts]
    assert receipts[0]["provider_call_id"] == "glm-response"
    assert receipts[0]["call_id"] == detail["calls"][0]["model_turn"]
    assert detail["calls"][0]["call_id"] == "call-weather"


def test_repeated_superseded_tool_receipt(tmp_path):
    store, owner, task, run = claimed(tmp_path)
    with store.connection(write=True) as db:
        db.execute("UPDATE runs SET lease_until=0 WHERE id=?", (run["id"],))
    assert store.claim()["lease"] != run["lease"]
    args = (run, "weather", {}, {"city": "wrong"}, "completed", "model-turn", "call")
    assert not store.tool_call(*args)
    assert not store.tool_call(*args)
    detail = store.thread(owner, task["thread_id"])
    assert [r["status"] for r in detail["calls"]] == ["superseded"]


def test_reclaimed_lease_finishes_the_same_delegation_once(tmp_path):
    store, owner, task, initial = claimed(tmp_path)
    store.model_call(initial, "model-turn", "alias", 1, 1)
    store.finish(initial, "waiting", "Continue?")
    question = store.thread(owner, task["thread_id"])["question_id"]
    store.enqueue(owner, "Yes", "reply", thread=task["thread_id"], question=question)
    interrupted = store.claim()
    with store.connection(write=True) as db:
        db.execute("UPDATE runs SET lease_until=0 WHERE id=?", (interrupted["id"],))
    fresh = store.claim()
    args = "task", {}, {}, "completed", "model-turn", "delegate"
    assert not store.tool_call(interrupted, *args, framework=True)
    assert store.tool_call(fresh, *args, framework=True)
    assert store.tool_call(fresh, *args, framework=True)
    assert not store.tool_call(interrupted, *args, framework=True)
    detail = store.thread(owner, task["thread_id"])
    (receipt,) = detail["calls"]
    assert receipt["status"] == "completed" and receipt["run"] == initial["id"]
    events = detail["execution_log"][0]["events"]
    assert [e["data"]["status"] for e in events if e["kind"] == "tool_result"] == [
        "superseded", "completed"
    ]
    store.finish(fresh, "completed", "Done")
    store.enqueue(owner, "Continue", "next", thread=task["thread_id"])
    assert all(item["role"] != "tool" for item in store.claim()["history"])


async def test_superseded_model_attempt_is_metered_only_if_already_sent(tmp_path):
    store, owner, task, run = claimed(tmp_path)
    sent = 0

    def provider(request):
        nonlocal sent
        sent += 1
        if sent == 1:
            with store.connection(write=True) as db:
                db.execute("UPDATE runs SET lease_until=0 WHERE id=?", (run["id"],))
            assert store.claim()["lease"] != run["lease"]
        return httpx.Response(200, json={"choices": [{"message": {"content": "reply"}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        model = MeteredChatModel(
            http=http,
            base_url="https://model.test",
            api_key=None,
            model_name="alias",
            store=store,
            run=run,
        )
        await model.ainvoke([HumanMessage("Already sent")])
        with pytest.raises(BusinessToolError, match="superseded"):
            await model.ainvoke([HumanMessage("Stale attempt")])
    assert sent == 1
    usage = store.thread(owner, task["thread_id"])["usage"]
    assert (usage["model_requests"], usage["model_calls"]) == (1, 1)


async def test_delegated_model_requests_belong_to_the_parent_run(tmp_path):
    store, owner, task, run = claimed(tmp_path)
    replies = iter(
        [
            {
                "tool_calls": [
                    {
                        "id": "delegate",
                        "function": {
                            "name": "task",
                            "arguments": json.dumps(
                                {
                                    "description": "Check Shanghai",
                                    "subagent_type": "general-purpose",
                                }
                            ),
                        },
                    }
                ]
            },
            {
                "tool_calls": [
                    {
                        "id": "read",
                        "function": {"name": "weather", "arguments": '{"city":"Shanghai"}'},
                    }
                ]
            },
            {"content": "Shanghai is warm."},
            {"content": "Reported."},
        ]
    )

    def provider(request):
        return httpx.Response(
            200,
            json={
                "model": "glm-5.4",
                "choices": [{"message": next(replies)}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2},
            },
        )

    async def weather(name, args, call_id, model_turn):
        result = {"degrees": 18}
        assert store.tool_call(run, name, args, result, "completed", model_turn, call_id)
        return result

    async def framework_receipt(name, status, model_turn, call_id, evidence):
        args = run, name, {}, {}, status, model_turn, call_id
        assert store.tool_call(*args, framework=True)
        assert store.tool_call(*args, framework=True)

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        model = MeteredChatModel(
            http=http,
            base_url="https://model.test",
            api_key=None,
            model_name="alias",
            store=store,
            run=run,
        )
        graph = build_graph(
            model, "", ["weather"], {}, weather, InMemorySaver(), framework_receipt
        )
        await graph.ainvoke(
            {"messages": [HumanMessage("Delegate to check Shanghai")]},
            {"configurable": {"thread_id": task["thread_id"]}},
        )
    detail = store.thread(owner, task["thread_id"])
    usage = detail["usage"]
    assert (usage["model_requests"], usage["model_calls"], usage["total"]) == (4, 4, 48)
    assert usage["tool_calls"] == 2
    receipt, delegation = detail["calls"]
    assert delegation["call_id"] == "delegate" and delegation["framework"]
    assert receipt["run"] == run["id"] and receipt["call_id"] == "read"
    child_request = next(
        e["data"]
        for e in detail["execution_log"][0]["events"]
        if e["kind"] == "model_response" and e["data"]["call_id"] == receipt["model_turn"]
    )
    assert child_request["requests"][0]["name"] == "weather"


async def test_framework_receipts_follow_real_calls_across_a_delegated_interrupt(tmp_path):
    store = Store(Settings(tmp_path / "framework.db", password="test"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    task = store.enqueue(owner, "Delegate this lookup", "start", agent="general")
    thread = task["thread_id"]
    path = "/private-notes.txt"
    secret = "private virtual file contents"
    description = "private delegation instructions"
    responses = iter([
        instruction("write_file", {"file_path": path, "content": secret}, "write"),
        instruction("read_file", {"file_path": path}, "read"),
        instruction("read_file", {"file_path": "/missing"}, "missing"),
        instruction(
            "task", {"description": description, "subagent_type": "general-purpose"}, "task"
        ),
        instruction("ls", {"path": "/"}, "list"),
        instruction("ask_user", {"text": "Continue?"}, "ask"),
        instruction("read_file", {"file_path": path}, "child-read"),
        {"content": "Child done."},
        {"content": "Done."},
    ])

    def provider(request):
        payload = json.loads(request.content)
        if "write_file" in {t["function"]["name"] for t in payload.get("tools", [])}:
            system = next(m["content"] for m in payload["messages"] if m["role"] == "system")
            assert "You have read-only tools." not in system
        return reply(next(responses))

    async def unexpected(*args):
        raise AssertionError(args)

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        assert await Worker(store, ChatModel(http), unexpected).once()
        waiting = store.thread(owner, thread)
        assert waiting["status"] == "waiting"
        assert [c["call_id"] for c in waiting["calls"]] == ["write", "read", "missing", "list"]
        store.enqueue(owner, "Yes", "answer", thread=thread, question=waiting["question_id"])
        assert await Worker(store, ChatModel(http), unexpected).once()

    detail = store.thread(owner, thread)
    assert detail["status"] == "completed"
    assert detail["usage"]["tool_calls"] == len(detail["calls"]) == 6
    assert [(c["call_id"], c["status"]) for c in detail["calls"]] == [
        ("write", "completed"), ("read", "completed"), ("missing", "failed"),
        ("list", "completed"), ("child-read", "completed"), ("task", "completed"),
    ]
    model_turns = {
        (log["run"], e["data"]["call_id"]): e["data"]["requests"]
        for log in detail["execution_log"]
        for e in log["events"] if e["kind"] == "model_response"
    }
    for c in detail["calls"]:
        assert {"name": c["name"], "id": c["call_id"]} in model_turns[c["run"], c["model_turn"]]
    for private in (path, secret, description):
        assert private not in json.dumps(detail)


async def test_sse_streaming_reasoning_fallback_and_question_mark_completion(tmp_path):
    store = Store(Settings(tmp_path / "stream.db", password="test"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    t1 = store.enqueue(owner, "Rhetorical question", "sse-1", agent="general")
    t2 = store.enqueue(owner, "No-stream endpoint", "sse-2", agent="general")

    sse_body = (
        'data: {"id":"sse-call","model":"glm-5.4","choices":[{"index":0,"delta":{"role":"assistant","reasoning_content":"step 1 "}}]}\n\n'
        'data: {"id":"sse-call","model":"glm-5.4","choices":[{"index":0,"delta":{"reasoning_content":"step 2","content":"Gravity pulls things down, right?"}}]}\n\n'
        'data: {"id":"sse-call","model":"glm-5.4","choices":[{"index":0,"delta":{},"finish_reason":"stop"}],"usage":{"prompt_tokens":15,"completion_tokens":7}}\n\n'
        "data: [DONE]\n\n"
    )
    calls = 0

    def provider(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        body = json.loads(request.content)
        if calls == 1:
            assert body["stream"] is True
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=sse_body.encode(),
            )
        if body.get("stream") is True:
            return httpx.Response(400, json={"error": "stream parameter is not supported"})
        return httpx.Response(
            200,
            json={
                "id": "nostream-call",
                "model": "glm-5.4",
                "choices": [{"message": {"content": "Fallback succeeded？"}}],
                "usage": {"prompt_tokens": 9, "completion_tokens": 3},
            },
        )

    async def noop_tool(name: str, args: dict) -> object:
        return {}

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        worker = Worker(store, ChatModel(http), noop_tool)
        assert await worker.once()
        assert await worker.once()

    d1 = store.thread(owner, t1["thread_id"])
    d2 = store.thread(owner, t2["thread_id"])
    # Replies ending with ? or ？ without ask_user must complete, never hang in waiting!
    assert d1["status"] == "completed"
    assert d1["messages"][-1]["text"] == "Gravity pulls things down, right?"
    assert "step 1" not in json.dumps(d1)
    assert d1["usage"]["total"] == 22
    assert d2["status"] == "completed"
    assert d2["messages"][-1]["text"] == "Fallback succeeded？"
    assert d2["usage"]["total"] == 12


async def test_atomic_run_budget_prevents_concurrent_overshoot(tmp_path):
    import asyncio

    from agentos.deep_model import FatalRunError, RunBudget

    store, _owner, _task, run = claimed(tmp_path)
    budget = RunBudget(max_input_tokens=50_000, max_model_calls=80, max_run_seconds=1800)
    budget.calls_reserved = 79

    dispatched = 0

    async def delayed_provider(request: httpx.Request) -> httpx.Response:
        nonlocal dispatched
        dispatched += 1
        await asyncio.sleep(0.02)
        return httpx.Response(
            200,
            json={
                "id": f"c-{dispatched}",
                "model": "glm-5.4",
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 5},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(delayed_provider)) as http:
        models = [
            MeteredChatModel(
                http=http,
                base_url="https://model.test/v1",
                api_key=None,
                model_name="alias",
                store=store,
                run=run,
                budget=budget,
            )
            for _ in range(3)
        ]
        results = await asyncio.gather(
            *(m.ainvoke([HumanMessage(f"subagent-{i}")]) for i, m in enumerate(models)),
            return_exceptions=True,
        )

    assert dispatched == 1
    successes = [r for r in results if not isinstance(r, BaseException)]
    failures = [r for r in results if isinstance(r, FatalRunError)]
    assert len(successes) == 1 and len(failures) == 2
    assert all(str(err) == "run_turn_limit" for err in failures)
    assert budget.calls_reserved == 80 and budget.input_tokens_settled == 100

    # Also verify run_input_budget and run_deadline pre-call enforcement.
    token_budget = RunBudget(max_input_tokens=10, max_model_calls=10, max_run_seconds=1800)
    with pytest.raises(FatalRunError, match="run_input_budget"):
        token_budget.reserve(50)
    expired_budget = RunBudget(
        max_input_tokens=50_000, max_model_calls=10, max_run_seconds=1, started_at=0.0
    )
    with pytest.raises(FatalRunError, match="run_deadline"):
        expired_budget.reserve(1)
