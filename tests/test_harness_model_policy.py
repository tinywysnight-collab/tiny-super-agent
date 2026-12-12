import httpx
import pytest
import test_model_connections
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from test_model_connections import connection

from agentos.runtime import ChatModel, Worker


def reply(message, inp, out):
    return httpx.Response(
        200,
        json={
            "choices": [{"message": message}],
            "usage": {"prompt_tokens": inp, "completion_tokens": out},
        },
    )


workspace = test_model_connections.workspace

OWNER = {"id": "owner", "ws": "workspace"}


@pytest.mark.parametrize(
    "problem,expected,attempts",
    [
        ("429", "completed", 3),
        ("401", "failed", 1),
        ("403", "failed", 1),
        ("content_filter", "failed", 1),
        ("insufficient_quota", "failed", 1),
        ("spend_limit_exceeded", "failed", 1),
        ("usage_limit_reached", "failed", 1),
        ("timeout", "completed", 2),
        ("transport", "completed", 2),
    ],
)
async def test_worker_model_recovery(workspace, problem, expected, attempts):
    store, api, _ = workspace
    primary = connection(api, "primary")
    fallback = connection(api, "backup")
    agent = (
        api.post(
            "/api/agents",
            json={
                "name": "Desk",
                "instructions": "Help",
                "tools": [],
                "model_connection": primary["id"],
                "fallback_model_connection": fallback["id"],
            },
        )
        .raise_for_status()
        .json()
    )
    tid = store.enqueue(OWNER, "Say hello", "1", agent=agent["id"])["thread_id"]
    calls = []

    def respond(req):
        calls.append(req.url.host)
        if len(calls) == attempts and expected == "completed":
            return reply({"content": "Hello"}, 7, 2)
        if problem == "timeout":
            raise httpx.ReadTimeout("read timeout")
        if problem == "transport":
            raise httpx.ConnectError("network")
        if problem == "content_filter":
            return httpx.Response(
                200, json={"choices": [{"finish_reason": "content_filter", "message": {}}]}
            )
        return httpx.Response(
            int(problem) if problem.isdigit() else 429, json={"error": {"code": problem}}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(store, ChatModel(http), None).once()
    detail = store.thread(OWNER, tid)
    assert detail["status"] == expected and calls == ["primary.example"] * attempts
    events = [
        e["data"]
        for e in detail["execution_log"][-1]["events"]
        if e["kind"] == "model_attempt_failed"
    ]
    assert events and events[0]["attempt"] == 1 and events[0]["failure_class"]
    if expected == "completed":
        assert detail["usage"]["model_calls"] == 1 and detail["usage"]["total"] == 9


async def test_fallback_uses_its_own_pinned_endpoint_and_price(workspace):
    store, api, _ = workspace
    primary = connection(api, "primary")
    backup = connection(api, "backup")
    agent = (
        api.post(
            "/api/agents",
            json={
                "name": "Desk",
                "instructions": "Help",
                "tools": [],
                "model_connection": primary["id"],
                "fallback_model_connection": backup["id"],
            },
        )
        .raise_for_status()
        .json()
    )
    tid = store.enqueue(OWNER, "Say hello", "one", agent=agent["id"])["thread_id"]
    api.put(
        "/api/model-connections/" + backup["id"],
        json={"name": "later", "model": "edited", "base_url": "https://later.example/v1"},
    ).raise_for_status()
    calls = []

    def respond(req):
        calls.append(req.url.host)
        if req.url.host == "primary.example":
            return httpx.Response(503)
        return reply({"content": "Hello"}, 6, 3)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(store, ChatModel(http), None).once()
    detail = store.thread(OWNER, tid)
    events = detail["execution_log"][0]["events"]
    assert calls == ["primary.example"] * 3 + ["backup.example"]
    assert detail["status"] == "completed" and detail["usage"]["model_calls"] == 1
    assert any(e["kind"] == "model_fallback" for e in events)
    receipt = next(e["data"] for e in events if e["kind"] == "model_response")
    assert receipt["connection_id"] == backup["id"]


def test_context_compaction_and_retrieval():
    from agentos.model_history import compact_history, read_transcript

    messages = [HumanMessage("Which days? Use only the records.")]
    for n in range(7):
        messages += [
            AIMessage(
                content="", id=f"m{n}", tool_calls=[{"name": "lookup", "args": {}, "id": f"t{n}"}]
            ),
            ToolMessage("Monday\n" + "x" * 3600 + "\nTuesday", tool_call_id=f"t{n}"),
        ]
    reduced, count = compact_history(messages, 6000, 0.35)
    assert count > 0 and reduced[-2:] == messages[-2:]
    assert len(str(reduced)) < len(str(messages))
    assert compact_history(messages, 60000, 0.35)[1] == 0
    projection = " ".join(str(m.content) for m in reduced)
    assert "/run_history/m0" in projection and "Which days" in projection
    assert "Tuesday" in read_transcript(messages, "m0", 0, 100)


async def test_compact_turn_can_be_reopened_in_worker(workspace, monkeypatch):
    import json
    import re

    from test_deep_worker import instruction
    from test_harness_review_followups import tools_for

    from agentos import mcp_connections as mcp

    store, api, _ = workspace
    entry = tools_for(store, False, ("lookup", True))["lookup"]
    connection = (
        api.post(
            "/api/model-connections",
            json={
                "name": "Short window",
                "base_url": "https://small.example",
                "model": "demo",
                "context_window": 1024,
            },
        )
        .raise_for_status()
        .json()
    )
    agent = (
        api.post(
            "/api/agents",
            json={
                "name": "Desk",
                "instructions": "Look up the records",
                "tools": [entry["id"]],
                "model_connection": connection["id"],
                "history_budget_fraction": 0.4,
            },
        )
        .raise_for_status()
        .json()
    )
    tid = store.enqueue(OWNER, "Get replacement instructions.", "demo", agent=agent["id"])[
        "thread_id"
    ]

    async def tool_result(store, run, entry, args):
        return "x" * 1600 + "\n12 business days\n" + "z" * 1600

    monkeypatch.setattr(mcp, "invoke", tool_result)
    requests = []

    def respond(req):
        data = json.loads(req.content)
        messages = data["messages"]
        requests.append(messages)
        if len(requests) <= 2:
            res = instruction(entry["id"], {}, f"r{len(requests)}")
        elif len(requests) == 3:
            results = [json.loads(m["content"])["data"] for m in messages if m["role"] == "tool"]
            path = re.search(r"Full turn: read_file (/run_history/[a-zA-Z0-9_-]+)", results[0])[1]
            assert "12 business days" not in results[0] and "12 business days" in results[-1]
            res = instruction("read_file", {"file_path": path, "offset": 0, "limit": 20}, "r3")
        else:
            assert "12 business days" in json.loads(messages[-1]["content"])["data"]
            res = {"content": "Replacement takes 12 business days."}
        return reply(res, len(req.content) // 4, 10)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(store, ChatModel(http), None).once()
    detail = store.thread(OWNER, tid)
    assert detail["status"] == "completed" and "12 business days" in detail["messages"][-1]["text"]
    assert any(c["name"] == "read_file" for c in detail["calls"])


async def test_retry_after_and_spread(workspace, monkeypatch):
    import asyncio

    from langchain_core.messages import HumanMessage

    from agentos.deep_model import MeteredChatModel
    from agentos.model_recovery import RETRY_SECONDS

    store, _, _ = workspace
    runs = []
    for i in range(3):
        store.enqueue(OWNER, "Hello" + str(i), str(i), agent="general")
        runs.append(store.claim())
    counts = {}
    waits = []

    async def exercise(run):
        def respond(req):
            n = counts.get(run["id"], 0)
            counts[run["id"]] = n + 1
            if n == 0:
                return httpx.Response(429, headers={"Retry-After": "1"})
            return reply({"content": "Hello"}, 2, 1)

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            model = MeteredChatModel(
                http=http,
                base_url="https://fixture",
                api_key=None,
                model_name="test",
                store=store,
                run=run,
            )
            await model.ainvoke([HumanMessage("Say hello")])
        with store.connection() as db:
            waits.append(
                db.execute(
                    "SELECT json_extract(data,'$.wait_seconds') FROM run_events WHERE run=? AND kind='model_attempt_failed'",
                    (run["id"],),
                ).fetchone()[0]
            )

    await asyncio.gather(*(exercise(run) for run in runs))
    assert all(n == 2 for n in counts.values()) and len(set(waits)) == 3 and min(waits) >= 1

    # An instruction to wait longer than the entire retry budget makes that retry ineligible.
    def refused(req):
        return httpx.Response(429, headers={"Retry-After": str(RETRY_SECONDS + 10)})

    async with httpx.AsyncClient(transport=httpx.MockTransport(refused)) as http:
        model = MeteredChatModel(
            http=http,
            base_url="https://fixture",
            api_key=None,
            model_name="test",
            store=store,
            run=runs[0],
        )
        with pytest.raises(httpx.HTTPStatusError):
            await model.ainvoke([HumanMessage("Hello")])


def test_initial_request_and_latest_exchange_survive_long_tool_free_history():
    from agentos.model_history import compact_history, read_transcript

    old_answer = "Evidence from the previous turn.\n" + "source material\n" * 900 + "Reference A1."
    messages = [
        HumanMessage("Find the active cases. All evidence must be attributed.", id="goal"),
        AIMessage(old_answer, id="older"),
        HumanMessage("Does the current result include the open case?", id="followup"),
        AIMessage("The case is open, identifier A1.", id="latest"),
        HumanMessage("Please explain that result.", id="next"),
    ]
    reduced, count = compact_history(messages, 3000, 0.4)
    assert count == 1 and reduced[0] == messages[0] and reduced[2:] == messages[2:]
    assert "/run_history/older" in reduced[1].text and len(reduced[1].text) < 1200
    assert read_transcript(messages, "older", 900, 10).endswith("Reference A1.")


def test_provider_retry_indication_is_a_minimum_wait():
    from agentos.model_recovery import classify, retry_delay

    req = httpx.Request("POST", "https://fixture/model")
    resp = httpx.Response(
        429,
        request=req,
        headers={"Retry-After": "0"},
        json={"error": {"message": "Requests per minute quota exceeded."}},
    )
    error = httpx.HTTPStatusError("429", request=req, response=resp)
    assert classify(error, False) == ("rate_limit", "model_http_429", True)
    assert retry_delay(error, 3) >= 2
