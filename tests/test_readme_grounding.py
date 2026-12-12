import asyncio
import json

import httpx
import pytest
from demo_tools import Adapter

from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store

pytestmark = pytest.mark.usefixtures("demo_tools")


SOURCE = "https://github.com/example/service/blob/release/docs/README.md"
TEXT = "## Startup\nRun `make serve` in the project directory."


def make_thread(tmp_path, *, truncated=False, repos=("example/service",), tools=("github_readme",)):
    store = Store(Settings(tmp_path / "readme.sqlite", password="test"))
    store.initialize()
    user = {"id": "owner", "ws": "workspace"}
    reader = store.save_agent(
        user,
        {
            "name": "Reader",
            "instructions": "Read documentation.",
            "tools": list(tools),
            "model": "",
        },
    )
    task = store.enqueue(user, "Read " + " and ".join(repos), "first", agent=reader["id"])
    run = store.claim()
    for repo in repos:
        store.tool_call(
            run,
            "github_readme",
            {"repo": repo},
            {
                "repository": repo,
                "source": SOURCE.replace("example/service", repo),
                "text": TEXT,
                "truncated": truncated,
            },
            "completed",
            "read",
            repo,
        )
    store.finish(run, "completed", "I read the README.")
    return store, user, task["thread_id"]


def request_tool(name, args):
    return {
        "tool_calls": [
            {
                "id": "question",
                "type": "function",
                "function": {
                    "name": name,
                    "arguments": json.dumps(args),
                },
            }
        ]
    }


def test_superseded_clarification_cannot_bind_a_different_waiting_question(tmp_path):
    store, user, thread = make_thread(tmp_path)
    store.enqueue(user, "Check the README", "check", thread=thread)
    stale = store.claim()
    store.record_readme_source(stale, {"source": "clarify", "selected_by": "model"})
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until=0 WHERE id=?", (stale["id"],))
    winner = store.claim()
    store.finish(winner, "waiting", "Which city?")
    question = store.thread(user, thread)["question_id"]
    store.finish(stale, "waiting", "Which README?", readme_origin=(stale["id"], "example/service"))
    assert store.thread(user, thread)["question_id"] == question
    assert store.readme_question(winner, question) is None


def source_decision(payload, source, *, remaining="", required=(), weather_cities=None):
    if not payload.get("response_format"):
        return None
    document = json.loads(payload["messages"][-1]["content"])
    if "request" not in document:
        return None
    plan = {"source": source, "document_question": document["request"],
            "remaining_request": remaining, "required_tools": list(required)}
    if weather_cities is not None:
        plan["weather_cities"] = weather_cities
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(plan)}}]})


@pytest.mark.parametrize(("status", "valid"), [(400, True), (422, False), (401, True), (503, True)])
async def test_json_mode_rejected_by_provider_tracks_actual_requests(tmp_path, status, valid):
    store, user, thread = make_thread(tmp_path)
    store.enqueue(
        user, "Get a fresh README from GitHub before answering.", "refresh", thread=thread
    )
    requests = []
    refreshed = []
    new_text = "Start with make launch."

    def respond(request):
        payload = json.loads(request.content)
        requests.append(payload)
        if "response_format" in payload:
            return httpx.Response(status)
        doc = json.loads(payload["messages"][-1]["content"])
        if "request" in doc:
            content = (
                json.dumps(
                    {
                        "source": "fresh",
                        "document_question": doc["request"],
                        "remaining_request": "",
                        "required_tools": [],
                    }
                )
                if valid
                else "invalid"
            )
        else:
            assert doc["readme"] == new_text
            content = json.dumps({"quotes": [new_text]})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    async def read(name, args):
        refreshed.append((name, args))
        return {"source": SOURCE, "text": new_text, "truncated": False}

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(store, ChatModel(http), read).once()
    detail = store.thread(user, thread)
    assert detail["usage"]["model_requests"] == len(requests)
    assert detail["usage"]["model_calls"] == len(requests) - 1
    if status in (401, 503):
        assert len(requests) == 1 and not refreshed
        assert detail["execution_log"][-1]["error"] == f"model_http_{status}"
    else:
        assert requests[0]["messages"] == requests[1]["messages"]
        assert sum("response_format" in p for p in requests) == 1
        if valid:
            assert len(requests) == 3 and refreshed == [
                ("github_readme", {"repo": "example/service"})
            ]
            assert detail["status"] == "completed" and new_text in detail["messages"][-1]["text"]
        else:
            assert len(requests) == 2 and not refreshed
            assert detail["status"] == "waiting" and detail["question_options"]


async def test_unrelated_followup_returns_to_normal_graph_after_source_none(tmp_path):
    store, user, thread = make_thread(tmp_path)
    prompt = "Give a short greeting to the person who asked about the README."
    store.enqueue(user, prompt, "greeting", thread=thread)
    stages = []

    def respond(request):
        payload = json.loads(request.content)
        if decision := source_decision(payload, "none"):
            stages.append("source")
            return decision
        stages.append("agent")
        assert "github_readme" in {tool["function"]["name"] for tool in payload["tools"]}
        assert payload["messages"][-1]["content"] == prompt
        return httpx.Response(200, json={"choices": [{"message": {"content": "Hello!"}}]})

    async def unexpected_read(name, args):
        pytest.fail(f"The greeting unexpectedly invoked {name}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(store, ChatModel(http), unexpected_read).once()
    detail = store.thread(user, thread)
    assert detail["status"] == "completed" and detail["messages"][-1]["text"] == "Hello!"
    assert stages == ["source", "agent"] and detail["usage"]["model_calls"] == 2
    assert all(c["run"] != detail["execution_log"][-1]["run"] for c in detail["calls"])
    decisions = [
        e["data"]["source"]
        for e in detail["execution_log"][-1]["events"]
        if e["kind"] == "readme_source"
    ]
    assert decisions == ["none"]


@pytest.mark.parametrize("prompt", ["What is the weather in Shanghai?", "写一首关于春天的诗。"])
async def test_standalone_request_in_repo_thread_has_no_planning_charge(tmp_path, prompt):
    store, user, thread = make_thread(tmp_path)
    store.enqueue(user, prompt, "ordinary", thread=thread)
    requests = []

    def respond(request):
        payload = json.loads(request.content)
        requests.append(payload)
        return httpx.Response(200, json={"choices": [{"message": {"content": "Hello!"}}]})

    async def no_read(name, args):
        pytest.fail(name)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(store, ChatModel(http), no_read).once()
    detail = store.thread(user, thread)
    assert detail["status"] == "completed" and detail["usage"]["model_calls"] == len(requests) == 1
    assert requests[0]["messages"][-1]["content"] == prompt and requests[0]["tools"]
    assert "response_format" not in requests[0]


@pytest.mark.parametrize(
    ("response", "truncated", "documented_missing"),
    [
        (request_tool("ask_user", {"text": "Which repository should I read?"}), False, False),
        (request_tool("github_readme", {"repo": "another/project"}), False, False),
        ({"content": "Which repository should I read?"}, False, False),
        (
            {
                "content": json.dumps(
                    {"answer": "Execute `invented --install`.", "quotes": ["invented --install"]}
                )
            },
            True,
            False,
        ),
        ({"content": "I can't answer that."}, False, False),
        ({"content": json.dumps({"quotes": []})}, False, True),
        ({"content": json.dumps({"quotes": []})}, True, True),
    ],
)
async def test_snapshot_missing_steps_complete_with_source(
    tmp_path, response, truncated, documented_missing
):
    store, user, thread = make_thread(tmp_path, truncated=truncated)
    store.enqueue(
        user,
        "Using only the README already read, how do I start it with glide? "
        "If undocumented, say so.",
        "missing",
        thread=thread,
    )
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        if decision := source_decision(requests[-1], "saved"):
            return decision
        return httpx.Response(200, json={"choices": [{"message": response}]})

    async def no_read(name, args):
        pytest.fail(f"unexpected second read: {name}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(store, ChatModel(http), no_read).once()
    detail = store.thread(user, thread)
    assert detail["status"] == "completed"
    answer = detail["messages"][-1]["text"]
    assert SOURCE in answer and "invented" not in answer and "?" not in answer
    assert ("excerpt" if truncated else "README") in answer
    assert ("does not provide" if documented_missing else "could not verify") in answer
    assert len(detail["calls"]) == 1
    assert len(requests) == detail["usage"]["model_calls"] == 2
    assert not requests[0].get("tools")


async def test_model_selects_supporting_passages_without_unverified_commands(tmp_path):
    store, user, thread = make_thread(tmp_path)
    store.enqueue(
        user, "Based only on the README, how do I start the service?", "steps", thread=thread
    )

    def respond(request):
        payload = json.loads(request.content)
        if decision := source_decision(payload, "saved"):
            return decision
        assert json.loads(payload["messages"][-1]["content"])["readme"] == TEXT
        assert not payload.get("tools")
        content = json.dumps(
            {
                "answer": "Run invented --install and then make serve.",
                "quotes": ["Run `make serve` in the project directory."],
            }
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    async def no_read(name, args):
        pytest.fail(name)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        await Worker(store, ChatModel(http), no_read).once()
    detail = store.thread(user, thread)
    answer = detail["messages"][-1]["text"]
    assert (
        detail["status"] == "completed" and "Run `make serve` in the project directory." in answer
    )
    assert "invented" not in answer
    assert SOURCE in answer and not answer.startswith("{") and len(detail["calls"]) == 1


@pytest.mark.parametrize(
    ("repos", "question", "new_read"),
    [
        (
            ("example/service", "example/other"),
            "Based only on the README, how do I start it?",
            None,
        ),
        (
            ("example/service",),
            "Using only the README for new/target, how do I start it?",
            "new/target",
        ),
    ],
)
async def test_open_questions_and_new_reads_keep_normal_tools(tmp_path, repos, question, new_read):
    store, user, thread = make_thread(tmp_path, repos=repos)
    store.enqueue(user, question, "next", thread=thread)
    reads = []

    def respond(request):
        payload = json.loads(request.content)
        if decision := source_decision(payload, "saved"):
            return decision
        functions = {t["function"]["name"] for t in payload["tools"]}
        assert {"github_readme", "ask_user"} <= functions
        if not new_read:
            message = request_tool("ask_user", {"text": "Which README did you mean?"})
        elif not reads:
            message = request_tool("github_readme", {"repo": new_read})
        else:
            message = {"content": "Source updated."}
        return httpx.Response(200, json={"choices": [{"message": message}]})

    async def read(name, args):
        reads.append((name, args["repo"]))
        return {"text": "Updated README", "source": SOURCE.replace("example/service", args["repo"])}

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        await Worker(store, ChatModel(http), read).once()
    assert reads == ([("github_readme", new_read)] if new_read else [])
    assert store.thread(user, thread)["status"] == ("completed" if new_read else "waiting")


@pytest.mark.parametrize(("question", "refresh"), [
    ("Use only the README, but refresh it from GitHub first. How do I start it?", True),
    ("Use only the README, but fetch the latest copy from GitHub first.", True),
    ("Refresh the README from GitHub, but don't fetch any other files.", True),
    ("Using only the latest README for the same repository, how do I start it?", True),
    ("只根据 README 回答，请先去 GitHub 重新读取最新版本。如何启动？", True),
    ("只参考 README，但先去 GitHub 拉取最新版本。", True),
    ("不要读取其他文件，请先刷新 README。", True),
    ("Use the existing README only. What are its startup steps?", False),
    ("仅基于已读的 README，启动命令是什么？", False),
    ("Based on the README we already read, what command starts it? Don't fetch it again.", False),
    ("Use only the existing README. What command starts it?", False),
    ("只用刚才已读的快照回答，如何启动？", False),
    ("Use the README. Don't refresh it. What are its startup steps?", False),
    ("不要刷新 README，只用现有版本回答。如何启动？", False),
    ("不要重新读取最新的 README，按已读内容回答。", False),
    ("What's the refresh token in the existing README?", False),
    ("Use the existing README to explain how to refresh the browser.", False),
])
async def test_readme_source_and_freshness_in_the_worker(tmp_path, question, refresh):
    store, user, thread = make_thread(tmp_path)
    store.enqueue(user, question, "next", thread=thread)
    new_source = SOURCE.replace("/release/", "/new-release/")
    new_text = "Use `make launch` to start."
    expected_source, expected_text = (new_source, new_text) if refresh else (SOURCE, TEXT)
    reads = []
    requests = []

    async def read(name, args):
        reads.append((name, args))
        return {"repository": args["repo"], "source": new_source, "text": new_text, "truncated": False}

    def respond(request):
        payload = json.loads(request.content)
        requests.append(payload)
        if decision := source_decision(payload, "fresh" if refresh and len(requests) == 1 else "saved"):
            return decision
        if payload.get("tools"):
            message = request_tool("ask_user", {"text": "Which repository?"})
        else:
            document = json.loads(payload["messages"][-1]["content"])
            message = {"content": json.dumps({"quotes": [document["readme"]]})}
        return httpx.Response(200, json={"choices": [{"message": message}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(store, ChatModel(http), read).once()
        detail = store.thread(user, thread)
        assert detail["status"] == "completed"
        assert reads == ([("github_readme", {"repo": "example/service"})] if refresh else [])
        assert detail["usage"]["model_calls"] == len(requests) == 2
        assert expected_text in detail["messages"][-1]["text"]
        assert expected_source in detail["messages"][-1]["text"]
        assert len(detail["calls"]) == 1 + int(refresh)
        if refresh:
            refreshed = detail["calls"][-1]
            assert refreshed["run"] != detail["calls"][0]["run"]
            assert refreshed["status"] == "completed" and refreshed["call_id"]
            assert refreshed["model_turn"] is None

        store.enqueue(user, "Use the saved README only, without refreshing.", "reuse", thread=thread)
        assert await Worker(store, ChatModel(http), read).once()
        continued = store.thread(user, thread)
        assert continued["status"] == "completed"
        assert expected_text in continued["messages"][-1]["text"]
        assert expected_source in continued["messages"][-1]["text"]
        assert len(reads) == int(refresh) and len(requests) == 4


async def test_refresh_receipt_survives_worker_replacement(tmp_path):
    store, user, thread = make_thread(tmp_path)
    store.enqueue(user, "Refresh the README first.", "refresh", thread=thread)
    run_id = store.thread(user, thread)["execution_log"][-1]["run"]
    calls = []
    document = {"source": SOURCE, "text": "Run make launch.", "truncated": False}

    async def read(name, args):
        calls.append((name, args))
        return document

    model_started = asyncio.Event()

    async def stop_before_reply(request):
        if decision := source_decision(json.loads(request.content), "fresh"):
            return decision
        model_started.set()
        await asyncio.Event().wait()

    async with httpx.AsyncClient(transport=httpx.MockTransport(stop_before_reply)) as http:
        processing = asyncio.create_task(Worker(store, ChatModel(http), read).once())
        await asyncio.wait_for(model_started.wait(), timeout=5)
        processing.cancel()
        with pytest.raises(asyncio.CancelledError):
            await processing

    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until=0 WHERE id=?", (run_id,))

    def respond(request):
        payload = json.loads(request.content)
        if decision := source_decision(payload, "fresh"):
            return decision
        assert json.loads(payload["messages"][-1]["content"])["readme"] == document["text"]
        content = json.dumps({"quotes": [document["text"]]})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(store, ChatModel(http), read).once()
    detail = store.thread(user, thread)
    assert calls == [("github_readme", {"repo": "example/service"})]
    assert [r["run"] for r in detail["calls"]].count(run_id) == 1
    assert detail["status"] == "completed" and document["text"] in detail["messages"][-1]["text"]


async def test_failed_refresh_does_not_deliver_the_old_snapshot(tmp_path):
    store, user, thread = make_thread(tmp_path)
    store.enqueue(user, "Refresh the README first.", "refresh", thread=thread)

    async def read(name, args):
        raise httpx.ConnectError("unavailable")

    def unexpected(request):
        if decision := source_decision(json.loads(request.content), "fresh"):
            return decision
        pytest.fail("A failed read has no new document to summarize")

    async with httpx.AsyncClient(transport=httpx.MockTransport(unexpected)) as http:
        assert await Worker(store, ChatModel(http), read).once()
    detail = store.thread(user, thread)
    assert detail["status"] == detail["calls"][-1]["status"] == "failed"
    assert detail["usage"]["model_calls"] == 1
    assert TEXT not in detail["messages"][-1]["text"]


@pytest.mark.parametrize(
    ("source", "prompt"),
    [
        ("saved", "Use the saved README to explain startup, and check the weather in Shanghai."),
        (
            "fresh",
            "Only use the README but first get a fresh copy from GitHub. Also check Shanghai weather.",
        ),
        ("fresh", "启动步骤只依据 README，请先从 GitHub 取一份新的。另外看看上海的气温。"),
    ],
)
async def test_document_and_weather_share_one_completed_answer(tmp_path, source, prompt):
    store, user, thread = make_thread(tmp_path, tools=("github_readme", "weather"))
    store.enqueue(user, prompt, "mixed", thread=thread)
    provider_calls = []
    business_calls = []
    new_text = "Run make launch."
    new_source = SOURCE.replace("/release/", "/next/")

    def transport(request):
        if request.url.host == "geocoding-api.open-meteo.com":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": 1796236,
                            "name": "Shanghai",
                            "country_code": "CN",
                            "latitude": 31.22,
                            "longitude": 121.46,
                        }
                    ]
                },
            )
        if request.url.host == "api.open-meteo.com":
            return httpx.Response(200, json={"current": {"temperature_2m": 18.7}})
        payload = json.loads(request.content)
        provider_calls.append(payload)
        if payload.get("response_format"):
            document = json.loads(payload["messages"][-1]["content"])
            if "readme" in document:
                reply = {"quotes": [document["readme"]]}
            else:
                assert document["request"] == prompt
                reply = {
                    "source": source,
                    "document_question": "What is the startup command?",
                    "remaining_request": "Look up Shanghai weather.",
                    "required_tools": ["weather"],
                }
            answer = {"content": json.dumps(reply)}
        else:
            assert "weather" in [tool["function"]["name"] for tool in payload["tools"]]
            if business_calls and business_calls[-1] == "weather":
                assert "18.7" in payload["messages"][-1]["content"]
                answer = {"content": "Done."}
            else:
                answer = request_tool("weather", {"city": "Shanghai"})
        return httpx.Response(
            200,
            json={
                "choices": [{"message": answer}],
                "usage": {"prompt_tokens": 9, "completion_tokens": 2},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        adapter = Adapter(http)

        async def call(name, args):
            business_calls.append(name)
            if name == "github_readme":
                assert args == {"repo": "example/service"}
                return {"source": new_source, "text": new_text, "truncated": False}
            return await adapter.call(name, args)

        assert await Worker(store, ChatModel(http), call).once()

    detail = store.thread(user, thread)
    answer = detail["messages"][-1]["text"]
    assert detail["status"] == "completed"
    assert business_calls == (["github_readme", "weather"] if source == "fresh" else ["weather"])
    assert (new_text if source == "fresh" else TEXT) in answer
    assert (new_source if source == "fresh" else SOURCE) in answer
    assert "18.7" in answer
    followup_run = detail["execution_log"][-1]["run"]
    assert [c["name"] for c in detail["calls"] if c["run"] == followup_run] == business_calls
    assert detail["usage"]["model_calls"] == len(provider_calls) == 4


@pytest.mark.parametrize("resolution", [
    "choices", "confirmed", "skipped", "assumed", "original", "wrong_reply", "source_reply", "first_lookup",
])
async def test_mixed_weather_requires_a_forecast_for_each_city(tmp_path, resolution):
    store, user, thread = make_thread(tmp_path, tools=("github_readme", "weather"))
    springfield = "Springfield, Illinois" if resolution == "original" else "Springfield"
    remainder = f"Check the weather in Shanghai and {springfield}."
    store.enqueue(user, "Use the saved README for startup. " + remainder, "mixed", thread=thread)
    requested_cities = ["Shanghai", "Springfield, Illinois" if resolution == "first_lookup" else "Springfield"]
    lookups = [
        {**request_tool("weather", {"city": city})["tool_calls"][0], "id": f"lookup-{city}"}
        for city in (["Shanghai"] if resolution == "skipped" else requested_cities)
    ]
    replies = [{"tool_calls": lookups}]
    refine = resolution in ("confirmed", "assumed", "original", "wrong_reply", "source_reply")
    if refine:
        if resolution in ("confirmed", "wrong_reply"):
            replies.append(request_tool("ask_user", {"text": "Which Springfield, Illinois or Missouri?"}))
        replies.extend([
            request_tool("weather", {"city": "Springfield, Illinois"}),
            {"content": "Shanghai: 19 °C. Springfield, Illinois: 14 °C."},
        ])
    else:
        replies.append({"content": "Shanghai: 19 °C. Springfield: 28 °C."})
    turns = iter(replies)

    def respond(request):
        payload = json.loads(request.content)
        if decision := source_decision(payload, "saved", remaining=remainder, required=["weather"],
                                       weather_cities=["Shanghai", springfield]):
            if resolution == "source_reply":
                return httpx.Response(200, json={"choices": [{"message": {"content": "invalid"}}]})
            return decision
        message = (
            {"content": json.dumps({"quotes": [TEXT], "remaining_request": remainder,
                                    "required_tools": ["weather"], "weather_cities": ["Shanghai", springfield]})}
            if payload.get("response_format") else next(turns)
        )
        return httpx.Response(200, json={"choices": [{"message": message}]})

    async def weather(name, args):
        assert name == "weather"
        query = args["city"]
        if query == "Springfield":
            return {"choices": [{"name": query, "admin1": region} for region in ("Illinois", "Missouri")]}
        assert query in ("Shanghai", "Springfield, Illinois")
        return {"city": query.split(",")[0], "current": {"temperature_2m": 19 if query == "Shanghai" else 14},
                "units": {"temperature_2m": "°C"}}

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(store, ChatModel(http), weather).once()
        if resolution in ("confirmed", "wrong_reply", "source_reply"):
            waiting = store.thread(user, thread)
            assert waiting["status"] == "waiting"
            response = {"confirmed": "Illinois", "wrong_reply": "Missouri",
                        "source_reply": "Please use the saved README."}[resolution]
            store.enqueue(user, response, "clarification", thread=thread, question=waiting["question_id"])
            assert await Worker(store, ChatModel(http), weather).once()

    detail = store.thread(user, thread)
    cities = sorted(call["args"]["city"] for call in detail["calls"] if call["name"] == "weather")
    expected_cities = ["Shanghai"]
    if resolution != "skipped":
        expected_cities.append("Springfield")
    if refine:
        expected_cities.append("Springfield, Illinois")
    assert cities == expected_cities
    assert detail["usage"]["model_calls"] == (6 if resolution in ("confirmed", "wrong_reply") else 5 if refine else 4)
    if resolution in ("confirmed", "original"):
        assert detail["status"] == "completed"
        answer = detail["messages"][-1]["text"]
        assert "14" in answer
    else:
        assert detail["status"] == "failed"
        partial, reason = detail["messages"][-2:]
        assert partial["run"] == reason["run"] and reason["text"] == "incomplete_tool_result"
        answer = partial["text"]
        assert "unavailable" in answer.lower()
        assert "14" not in answer
    assert TEXT in answer and SOURCE in answer
    assert "Shanghai" in answer and "19" in answer and "°C" in answer
    assert "Springfield" in answer
    assert "28" not in answer


async def test_mixed_weather_matches_requested_country_to_receipt_and_keeps_other_work(tmp_path):
    store, user, thread = make_thread(tmp_path, tools=("github_readme", "weather"))
    remainder = "Check the weather in Shanghai, China. Translate cat into French."
    store.enqueue(user, "Use the saved README for startup. " + remainder, "mixed", thread=thread)
    replies = iter([request_tool("weather", {"city": "Shanghai"}),
                    {"content": "The French translation is chat. Shanghai: 19 °C."}])

    def respond(request):
        payload = json.loads(request.content)
        if decision := source_decision(payload, "saved", remaining=remainder, required=["weather"],
                                       weather_cities=["Shanghai, China"]):
            return decision
        message = {"content": json.dumps({"quotes": [TEXT]})} if payload.get("response_format") else next(replies)
        return httpx.Response(200, json={"choices": [{"message": message}]})

    async def weather(name, args):
        assert name == "weather" and args == {"city": "Shanghai"}
        return {"city": "Shanghai", "country": "China", "country_code": "CN",
                "current": {"temperature_2m": 19}, "units": {"temperature_2m": "°C"}}

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(store, ChatModel(http), weather).once()
    detail = store.thread(user, thread)
    assert detail["status"] == "completed"
    answer = detail["messages"][-1]["text"]
    assert TEXT in answer and SOURCE in answer and "19°C" in answer and "The French translation is chat." in answer


@pytest.mark.parametrize("tool_fails", [False, True])
async def test_mixed_followup_keeps_document_evidence_after_wait(tmp_path, tool_fails):
    store, user, thread = make_thread(tmp_path, tools=("github_readme", "weather"))
    store.enqueue(
        user, "Use the existing README for startup. Also check the weather.", "mixed", thread=thread
    )
    model_calls = []
    calls = []

    def respond(request):
        payload = json.loads(request.content)
        model_calls.append(payload)
        if decision := source_decision(
            payload, "saved", remaining="Check the weather.", required=["weather"]
        ):
            return decision
        if payload.get("response_format"):
            answer = {"content": json.dumps({"quotes": [TEXT]})}
        else:
            assert "github_readme" not in [tool["function"]["name"] for tool in payload["tools"]]
            if not any(
                m["role"] == "tool" and json.loads(m["content"])["data"] == "Shanghai" for m in payload["messages"]
            ):
                answer = request_tool("ask_user", {"text": "Which city?"})
            elif not calls:
                answer = request_tool("weather", {"city": "Shanghai"})
            else:
                answer = {"content": "Shanghai was 19 °C."}
        return httpx.Response(200, json={"choices": [{"message": answer}]})

    async def read(name, args):
        calls.append(name)
        assert name == "weather" and args["city"] == "Shanghai"
        if tool_fails:
            raise httpx.ConnectError("offline")
        return {"city": "Shanghai", "current": {"temperature_2m": 19}, "units": {"temperature_2m": "°C"}}

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(store, ChatModel(http), read).once()
        waiting = store.thread(user, thread)
        assert waiting["status"] == "waiting" and not calls
        store.enqueue(user, "Shanghai", "reply", thread=thread, question=waiting["question_id"])
        assert await Worker(store, ChatModel(http), read).once()
    detail = store.thread(user, thread)
    assert calls == ["weather"]
    if tool_fails:
        assert detail["status"] == "failed" and detail["messages"][-1]["text"] == "tool_failed"
        answer = detail["messages"][-2]["text"]
    else:
        assert detail["status"] == "completed"
        answer = detail["messages"][-1]["text"]
        assert "19°C" in answer.replace(" ", "")
    assert TEXT in answer and SOURCE in answer
    assert detail["usage"]["model_calls"] == len(model_calls) == (4 if tool_fails else 5)


async def test_mixed_delegation_keeps_the_chosen_readme_and_composes_only_once(tmp_path):
    store, user, thread = make_thread(tmp_path, tools=("github_readme", "weather"))
    store.enqueue(user, "Use the recorded README for startup and delegate the weather lookup.",
                  "mixed-delegate", thread=thread)
    turns = iter([
        request_tool("task", {"description": "Look up the weather in Shanghai.",
                              "subagent_type": "general-purpose"}),
        request_tool("weather", {"city": "Shanghai"}),
        {"content": "Shanghai 19°C."}, {"content": "Shanghai 19°C."},
    ])

    def respond(request):
        payload = json.loads(request.content)
        decision = source_decision(payload, "saved", remaining="Delegate the weather lookup.",
                                   required=["weather"])
        if decision:
            return decision
        if payload.get("response_format"):
            message = {"content": json.dumps({"quotes": [TEXT]})}
        else:
            names = {tool["function"]["name"] for tool in payload["tools"]}
            assert "weather" in names and "github_readme" not in names
            message = next(turns)
        return httpx.Response(200, json={"choices": [{"message": message}]})

    async def weather(name, args):
        assert name == "weather" and args["city"] == "Shanghai"
        return {"city": "Shanghai", "current": {"temperature_2m": 19}, "units": {"temperature_2m": "°C"}}

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(store, ChatModel(http), weather).once()
    detail = store.thread(user, thread)
    assert detail["status"] == "completed"
    answer = detail["messages"][-1]["text"]
    assert answer.count(TEXT) == answer.count(SOURCE) == 1 and "Shanghai" in answer and "19°C" in answer
    latest = detail["execution_log"][-1]["run"]
    assert [c["name"] for c in detail["calls"] if c["run"] == latest] == ["weather", "task"]


@pytest.mark.parametrize(
    "plan",
    [
        {"source": "old"},
        {"source": "saved", "document_question": "How do I start it?"},
        {
            "source": "fresh",
            "document_question": "Startup?",
            "remaining_request": "",
            "required_tools": ["weather"],
        },
    ],
)
async def test_invalid_source_decision_cannot_deliver_an_old_answer(tmp_path, plan):
    store, user, thread = make_thread(tmp_path)
    store.enqueue(user, "Get an updated README before answering.", "invalid", thread=thread)

    def respond(request):
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(plan)}}]})

    async def no_read(name, args):
        pytest.fail("An invalid source decision cannot authorize a new read")

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(store, ChatModel(http), no_read).once()
    detail = store.thread(user, thread)
    assert detail["status"] == "waiting" and detail["question_id"]
    assert detail["question_options"] == ["Use saved README", "Refresh from GitHub"]
    assert detail["usage"]["model_calls"] == 1 and len(detail["calls"]) == 1
    assert TEXT not in detail["messages"][-1]["text"]


@pytest.mark.parametrize(("refresh", "typed_reply"), [
    (False, None), (True, None),
    (False, "Please use the saved README."),
    (False, "请使用已保存的 README。"),
    (False, "Go ahead with the saved README, please"),
    (False, "就用已保存的 README 继续吧"),
    (False, "Use the saved README and continue."),
    (False, "用已保存的 README 回答原问题。"),
])
async def test_malformed_planner_resumes_original_mixed_request_with_user_source(
    tmp_path, refresh, typed_reply
):
    store, user, thread = make_thread(tmp_path, tools=("github_readme", "weather"))
    original = "Use the README to give the startup command and check the weather in Shanghai."
    store.enqueue(user, original, "mixed", thread=thread)
    requests = []
    calls = []
    expected = "new startup command" if refresh else TEXT
    source = SOURCE + "?new" if refresh else SOURCE

    def respond(request):
        payload = json.loads(request.content)
        requests.append(payload)
        if payload.get("response_format"):
            document = json.loads(payload["messages"][-1]["content"])
            if "request" in document:
                reply = {"content": "{broken decision"}
            else:
                assert document["question"] == original and document["readme"] == expected
                reply = {
                    "content": json.dumps(
                        {
                            "quotes": [expected],
                            "remaining_request": "Check the weather in Shanghai.",
                            "required_tools": ["weather"],
                        }
                    )
                }
        else:
            names = {t["function"]["name"] for t in payload["tools"]}
            assert "weather" in names and "github_readme" not in names
            if "weather" not in calls:
                reply = request_tool("weather", {"city": "Shanghai"})
            else:
                reply = {"content": "Shanghai: 19°C"}
        return httpx.Response(200, json={"choices": [{"message": reply}]})

    async def tool(name, args):
        calls.append(name)
        if name == "github_readme":
            return {"source": source, "text": expected, "truncated": False}
        assert name == "weather"
        return {"city": "Shanghai", "current": {"temperature_2m": 19}, "units": {"temperature_2m": "°C"}}

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(store, ChatModel(http), tool).once()
        waiting = store.thread(user, thread)
        assert waiting["status"] == "waiting" and calls == []
        answer = typed_reply or waiting["question_options"][int(refresh)]
        store.locale(user, "zh-CN")
        for _ in range(2):
            store.enqueue(user, answer, "choose", thread=thread, question=waiting["question_id"])
        assert await Worker(store, ChatModel(http), tool).once()
    detail = store.thread(user, thread)
    assert calls == (["github_readme", "weather"] if refresh else ["weather"])
    assert detail["status"] == "completed" and expected in detail["messages"][-1]["text"]
    assert source in detail["messages"][-1]["text"] and "19°C" in detail["messages"][-1]["text"]
    assert detail["usage"]["model_calls"] == len(requests) == 4
    decisions = [
        e["data"]["source"]
        for log in detail["execution_log"]
        for e in log["events"]
        if e["kind"] == "readme_source"
    ]
    assert decisions == ["clarify", "fresh" if refresh else "saved"]


@pytest.mark.parametrize(
    "reply,verified",
    [
        (
            {"quotes": [TEXT], "required_tools": ["unknown"], "remaining_request": "Check weather"},
            True,
        ),
        ({"quotes": ["invented"], "remaining_request": "", "required_tools": []}, False),
    ],
)
@pytest.mark.parametrize("unclear", [
    "which one?", "Please don't use the saved README.", "Use the saved README or refresh it?"
])
async def test_unusable_extraction_after_explicit_source_never_completes_mixed_request(
    tmp_path, reply, verified, unclear
):
    store, user, thread = make_thread(tmp_path)
    prompt = "Give me the saved README startup command and the current temperature."
    store.enqueue(user, prompt, "question", thread=thread)

    def respond(request):
        document = json.loads(json.loads(request.content)["messages"][-1]["content"])
        content = "broken" if "request" in document else json.dumps(reply)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    async def no_read(name, args):
        pytest.fail(name)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        worker = Worker(store, ChatModel(http), no_read)
        assert await worker.once()
        first = store.thread(user, thread)
        store.enqueue(user, unclear, "unsure", thread=thread, question=first["question_id"])
        assert await worker.once()
        second = store.thread(user, thread)
        assert second["status"] == "waiting" and second["question_id"] != first["question_id"]
        assert second["usage"]["model_calls"] == 1
        store.enqueue(user, "saved", "choose", thread=thread, question=second["question_id"])
        assert await worker.once()
    detail = store.thread(user, thread)
    assert (
        detail["status"] == "failed" and detail["messages"][-1]["text"] == "incomplete_tool_result"
    )
    assert detail["usage"]["model_calls"] == 2
    terminal = [
        m["text"] for m in detail["messages"] if m["run"] == detail["execution_log"][-1]["run"]
    ]
    assert any(TEXT in text and SOURCE in text for text in terminal) == verified
    assert not any("invented" in text for text in terminal)


@pytest.mark.parametrize(("failure", "error"), [
    ("omitted", "incomplete_tool_result"),
    ("weather", "tool_failed"),
    ("provider", "model_http_503"),
])
async def test_failed_remainder_publishes_only_verified_readme(tmp_path, failure, error):
    store, user, thread = make_thread(tmp_path, tools=("github_readme", "weather"))
    store.enqueue(user, "Get the latest README and check Shanghai weather.", "mixed", thread=thread)

    def respond(request):
        payload = json.loads(request.content)
        if decision := source_decision(
            payload, "fresh", remaining="Check Shanghai weather.", required=["weather"]
        ):
            return decision
        if payload.get("response_format"):
            message = {"content": json.dumps({"quotes": [TEXT]})}
        elif failure == "provider":
            return httpx.Response(503)
        elif failure == "weather":
            message = request_tool("weather", {"city": "Shanghai"})
        else:
            message = {"content": "It's sunny."}
        return httpx.Response(200, json={"choices": [{"message": message}]})

    async def read(name, args):
        if name == "github_readme":
            return {"source": SOURCE, "text": TEXT}
        assert name == "weather"
        raise httpx.ConnectError("weather unavailable")

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(store, ChatModel(http), read).once()
    detail = store.thread(user, thread)
    assert detail["status"] == "failed" and detail["execution_log"][-1]["error"] == error
    partial, reason = detail["messages"][-2:]
    assert partial["role"] == reason["role"] == "assistant"
    assert TEXT in partial["text"] and SOURCE in partial["text"] and "sunny" not in partial["text"]
    assert reason["text"] == error and partial["run"] == reason["run"]
    assert detail["usage"]["model_calls"] == (2 if failure == "provider" else 3)
    calls = [c for c in detail["calls"] if c["run"] == reason["run"]]
    assert [(c["name"], c["status"]) for c in calls] == [
        ("github_readme", "completed"),
        *([("weather", "failed")] if failure == "weather" else []),
    ]


async def test_explicit_refresh_after_prior_failed_read_fetches_the_known_repo(tmp_path):
    store, user, thread = make_thread(tmp_path)
    with store.connection(True) as db:
        db.execute(
            "UPDATE tool_calls SET status='failed', result=?",
            (json.dumps({"error": "tool_failed"}),),
        )
    store.enqueue(
        user,
        "Get a fresh copy from GitHub first, then give the startup command.",
        "retry-read",
        thread=thread,
    )
    reads = []

    def respond(request):
        payload = json.loads(request.content)
        if decision := source_decision(payload, "fresh"):
            return decision
        if payload.get("response_format"):
            content = json.dumps({"quotes": ["make launch"]})
        else:
            content = "I remember a command."
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    async def read(name, args):
        reads.append((name, args))
        return {"source": SOURCE, "text": "make launch", "truncated": False}

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(store, ChatModel(http), read).once()
    detail = store.thread(user, thread)
    assert reads == [("github_readme", {"repo": "example/service"})]
    assert detail["status"] == "completed" and SOURCE in detail["messages"][-1]["text"]


@pytest.mark.parametrize("needs_weather", [True, False])
async def test_mixed_followup_requires_evidence_only_for_tool_backed_work(tmp_path, needs_weather):
    store, user, thread = make_thread(tmp_path, tools=("github_readme", "weather"))
    remainder = "Check the weather in Springfield." if needs_weather else "Also translate 'cat'."
    store.enqueue(
        user, "Use the recorded README for startup. " + remainder, "independent-part", thread=thread
    )
    calls = []

    def respond(request):
        payload = json.loads(request.content)
        if decision := source_decision(
            payload, "saved", remaining=remainder, required=["weather"] if needs_weather else []
        ):
            return decision
        if payload.get("response_format"):
            reply = {"content": json.dumps({"quotes": [TEXT]})}
        elif needs_weather and not calls:
            reply = request_tool("weather", {"city": "Springfield"})
        else:
            reply = {"content": "Done." if needs_weather else "Chat."}
        return httpx.Response(200, json={"choices": [{"message": reply}]})

    async def weather(name, args):
        calls.append(name)
        return {
            "choices": [
                {"name": "Springfield", "admin1": "Illinois"},
                {"name": "Springfield", "admin1": "Missouri"},
            ]
        }

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await Worker(store, ChatModel(http), weather).once()
    detail = store.thread(user, thread)
    if needs_weather:
        assert calls == ["weather"] and detail["status"] == "failed"
        assert detail["execution_log"][-1]["error"] == "incomplete_tool_result"
    else:
        answer = detail["messages"][-1]["text"]
        assert not calls and detail["status"] == "completed"
        assert "Chat." in answer and SOURCE in answer and TEXT in answer
