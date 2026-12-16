import sqlite3
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from demo_tools import Adapter, WeatherObservation
from fastapi.testclient import TestClient

from agentos.api import create_app
from agentos.runtime import ModelReply, Worker
from agentos.store import Settings, Store

pytestmark = pytest.mark.usefixtures("demo_tools")


@pytest.fixture
def store(pg_dsn: str):
    cfg = Settings(
        database=pg_dsn,
        username="owner",
        password="testing-secret",
        default_model="test-model",
    )
    store = Store(cfg)
    store.initialize()
    return store


@pytest.fixture
def client(store):
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as client:
        yield client


def login(client, locale=None):
    return client.post(
        "/api/login", json={"username": "owner", "password": "testing-secret", "locale": locale}
    )


def test_bootstrap_auth_and_access(store, client):
    store.initialize()
    with store.connection() as db:
        for table in ["workspaces", "users", "agents"]:
            assert db.execute(f"select count(*) as cnt from {table}").fetchone()["cnt"] == 1
    assert client.get("/api/tasks").status_code == 401
    assert (
        client.post("/api/login", json={"username": "owner", "password": "wrong"}).status_code
        == 401
    )
    assert login(client, "zh-CN").json()["locale"] == "zh-CN"
    assert (
        client.post(
            "/api/preferences", json={"locale": "en"}, headers={"Origin": "https://other.invalid"}
        ).status_code
        == 403
    )
    assert client.get("/api/tasks?workspace_id=other").status_code == 403
    assert client.get("/api/threads/missing").status_code == 404
    assert client.post(
        "/api/tasks",
        json={"workspace_id": "other", "agent_id": "general", "text": "hi", "request_id": "one"},
    ).status_code in (403, 422)
    assert client.post("/api/preferences", json={"locale": "en"}).json()["locale"] == "en"
    cookie = client.cookies.get("agentos_session")
    assert client.post("/api/logout").is_success
    client.cookies.set("agentos_session", cookie)
    assert client.get("/api/me").status_code == 401
    assert login(client).json()["locale"] == "en"
    with store.connection(True) as db:
        db.execute("update sessions set expires=0")
    assert client.get("/api/me").status_code == 401


def make_agent(client, name="Repo reader"):
    res = client.post(
        "/api/agents",
        json={
            "name": name,
            "instructions": "Read the README",
            "tools": ["github_readme"],
            "model": "",
        },
    )
    assert res.is_success, res.text
    return res.json()


def submit(client, agent, text, key):
    res = client.post("/api/tasks", json={"agent_id": agent, "text": text, "request_id": key})
    assert res.is_success, res.text
    return res.json()


class ScriptModel:
    def __init__(self, actions):
        self.actions = iter(actions)
        self.inputs = []

    async def decide(self, model, instructions, history, tools):
        self.inputs.append((model, instructions, history, tools))
        return ModelReply(next(self.actions), model, 10, 3)


async def test_interleaving_and_pinned_version(store, client):
    login(client)
    reader = make_agent(client)
    a = submit(client, "general", "天气？", "a")
    assert submit(client, "general", "天气？", "a")["thread_id"] == a["thread_id"]
    model = ScriptModel(
        [
            {"action": "ask", "text": "Which city?"},
            {"action": "tool", "name": "github_readme", "arguments": {"repo": "octo/repo"}},
            {"action": "finish", "text": "Run make."},
            {"action": "tool", "name": "weather", "arguments": {"city": "Shanghai"}},
            {"action": "finish", "text": "Sunny at 12:00."},
        ]
    )

    async def tool(name, args):
        return (
            {"source": "https://github.com/octo/repo/blob/main/README.md", "text": "Run make."}
            if name == "github_readme"
            else {"city": "Shanghai", "time": "12:00", "temperature": 16}
        )

    worker = Worker(store, model, tool)
    assert await worker.once()
    assert not await worker.once()
    b = submit(client, reader["id"], "read octo/repo", "b")
    assert await worker.once()

    def detail(task):
        return client.get("/api/threads/" + task["thread_id"]).json()

    assert detail(b)["status"] == "completed"
    ad = detail(a)
    assert ad["status"] == "waiting" and ad["question_id"]
    update = client.put(
        "/api/agents/general",
        json={"name": "Weather v2", "instructions": "changed", "tools": [], "model": "other"},
    )
    assert update.json()["version"] == 2
    payload = {"text": "上海", "request_id": "reply1", "question_id": ad["question_id"]}
    url = "/api/threads/" + a["thread_id"] + "/messages"
    assert client.post(url, json=payload).is_success
    assert client.post(url, json=payload).is_success
    assert client.post(url, json={**payload, "request_id": "stale"}).status_code == 409
    assert await worker.once()
    assert not await worker.once()
    result = detail(a)
    assert result["status"] == "completed" and result["version"] == 1
    assert result["usage"]["total"] == 39
    assert len(result["calls"]) == 1 and result["calls"][0]["name"] == "weather"
    assert all("make." not in m["text"] for m in result["messages"])
    assert len(client.get("/api/tasks").json()) == 2
    assert model.inputs[-1][0] == "other"
    assert client.post("/api/logout").is_success
    login(client)
    assert detail(a)["usage"] == result["usage"]


async def test_forbidden_tool(store, client):
    login(client)
    task = submit(client, "general", "write repo", "x")
    model = ScriptModel([{"action": "tool", "name": "github_write", "arguments": {}}])

    async def forbidden(*args):
        pytest.fail("disallowed tool was called")

    await Worker(store, model, forbidden).once()
    assert client.get("/api/threads/" + task["thread_id"]).json()["status"] == "failed"


def test_question_after_queued_supplements_requires_its_own_answer(store, client):
    login(client)
    task = submit(client, "general", "Weather?", "weather")
    thread = "/api/threads/" + task["thread_id"]
    first = store.claim()

    def send(text, request_id, question_id=None):
        return client.post(
            thread + "/messages",
            json={"text": text, "request_id": request_id, "question_id": question_id},
        )

    assert send("Reply in English.", "lang").json()["status"] == "running"
    assert send("Use Celsius.", "units").json()["status"] == "running"
    assert store.claim() is None
    store.finish(first, "waiting", "Which city?")
    waiting = client.get(thread).json()
    question = waiting["question_id"]
    assert question and waiting["status"] == "waiting"
    assert waiting["execution_log"][0]["events"][-1]["data"]["question_id"] == question
    before = ["Weather?", "Reply in English.", "Use Celsius.", "Which city?"]
    assert [m["text"] for m in waiting["messages"]] == before
    assert store.claim() is None
    assert send("try again", "unrelated").status_code == 409

    other = submit(client, "general", "Independent task", "other")
    job = store.claim()
    assert job["thread_id"] == other["thread_id"]
    store.finish(job, "completed", "Done.")
    assert client.get(thread).json()["question_id"] == question

    assert send("Shanghai", "answer", question).is_success
    assert send("Shanghai", "answer", question).is_success
    assert send("Another city", "stale", question).status_code == 409
    assert send("What about tomorrow?", "later").is_success
    resumed = store.claim()
    assert resumed["input"] == "Shanghai"
    assert [m["text"] for m in resumed["history"]] == before + ["Shanghai"]
    assert resumed["task"] == task["id"]
    assert store.claim() is None
    store.finish(resumed, "completed", "Weather in Shanghai.")
    later = store.claim()
    assert later["input"] == "What about tomorrow?"
    assert [m["text"] for m in later["history"]] == before + [
        "Shanghai",
        "Weather in Shanghai.",
        "What about tomorrow?",
    ]
    store.finish(later, "completed", "Tomorrow's weather.")
    result = client.get(thread).json()
    assert result["status"] == "completed" and result["question_id"] is None
    assert len(result["execution_log"]) == 5
    for supplement in result["execution_log"][1:3]:
        assert supplement["state"] == "included"
        assert supplement["events"][-1]["data"] == {
            "answer_run": resumed["id"],
            "question_id": question,
        }
    assert result["execution_log"][3]["events"][0]["data"]["question_id"] == question
    assert result["usage"]["model_requests"] == result["usage"]["tool_calls"] == 0
    assert store.claim() is None


def test_leases_and_usage(store, client):
    login(client)
    task = submit(client, "general", "weather", "x")
    old = store.claim()
    assert old and store.claim() is None
    with store.connection(True) as db:
        db.execute("update runs set lease_until=0")
    new = store.claim()
    assert new and old["lease"] != new["lease"]
    store.finish(old, "completed", "stale")
    for call_id, inp, out in [("one", 5, 3), ("one", 5, 3), ("retry", 2, None)]:
        store.model_call(new, call_id, "model", inp, out)
    store.finish(new, "completed", "fresh")
    detail = client.get("/api/threads/" + task["thread_id"]).json()
    assert [m["text"] for m in detail["messages"]] == ["weather", "fresh"]
    assert detail["usage"]["total"] == 10 and detail["usage"]["partial"]
    assert not store.claim()


async def test_tools_real_contract():
    def handler(request):
        path = request.url.path
        if path.endswith("/readme"):
            return httpx.Response(
                200,
                json={
                    "content": "UnVuIG1ha2Uu",
                    "html_url": "https://github.com/octo/repo/blob/main/README.md",
                },
            )
        if path.endswith("/search"):
            records = [
                {"name": "Shanghai", "country": "China", "latitude": 31.2, "longitude": 121.4}
            ]
            if request.url.params["name"] == "ambiguous":
                records += [dict(records[0], country="USA")]
            return httpx.Response(200, json={"results": records})
        return httpx.Response(
            200,
            json={
                "current": {"time": "2026-01-01T12:00", "temperature_2m": 16, "weather_code": 0},
                "current_units": {"temperature_2m": "°C"},
                "timezone": "Asia/Shanghai",
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        tools = Adapter(http)
        assert "Run make." in str(
            await tools.call("github_readme", {"repo": "https://github.com/octo/repo"})
        )
        assert "16" in str(await tools.call("weather", {"city": "Shanghai"}))
        assert (await tools.call("weather", {"city": "ambiguous"}))["choices"]
        with pytest.raises(ValueError):
            await tools.call("github_readme", {"repo": "http://localhost/invalid"})
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(404))
    ) as http:
        with pytest.raises(httpx.HTTPStatusError):
            await Adapter(http).call("github_readme", {"repo": "octo/repo"})


@pytest.mark.parametrize(
    ("query", "city", "language", "country"),
    [
        ("上海", "上海", "zh", "中国"),
        ("上海，CN", "上海", "zh", "中国"),
        ("Shanghai, China", "Shanghai", "en", "China"),
    ],
)
async def test_weather_geocodes_the_supplied_city_name(query, city, language, country):
    requests = []

    def provider(request):
        requests.append(request)
        if request.url.path == "/v1/search":
            places = []
            if request.url.params["name"] == city and request.url.params["language"] == language:
                places = [
                    {
                        "name": city,
                        "country": country,
                        "country_code": "CN",
                        "latitude": 31.22,
                        "longitude": 121.46,
                    }
                ]
            return httpx.Response(200, json={"results": places})
        return httpx.Response(200, json={"current": {"temperature_2m": 18}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        result = await Adapter(http).call("weather", {"city": query})
    assert [r.url.path for r in requests] == ["/v1/search", "/v1/forecast"]
    assert result["city"] == city and result["country"] == country
    assert result["country_code"] == "CN" and result["current"]["temperature_2m"] == 18


async def test_weather_reuses_observation_for_the_resolved_place():
    forecasts = []

    def provider(request):
        if request.url.path == "/v1/search":
            chinese = request.url.params["language"] == "zh"
            name = "上海" if chinese else "Shanghai"
            places = [
                {
                    "id": 1796236, "name": name, "country_code": "CN",
                    "admin1": "上海市" if chinese else "Shanghai",
                    "population": 24874500, "latitude": 31.22, "longitude": 121.46,
                },
                {
                    "id": 7072498, "name": name, "country_code": "CN",
                    "admin1": "浙江" if chinese else "Zhejiang",
                    "population": 200, "latitude": 28.3, "longitude": 119.6,
                },
            ]
            return httpx.Response(200, json={"results": places})
        forecasts.append(request.url.params["latitude"])
        return httpx.Response(200, json={"current": {"temperature_2m": 18}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        adapter = Adapter(http)
        first = await adapter.call("weather", {"city": "上海"})
        observations = [WeatherObservation(7, "上海", first)]
        repeated, receipt = await adapter.weather("Shanghai, CN", observations)
        assert receipt == 7 and repeated == first
        other, receipt = await adapter.weather("上海，浙江", observations)
        assert receipt is None and other["place_id"] != first["place_id"]
        refreshed = await adapter.call("weather", {"city": "Shanghai"})
        assert refreshed["place_id"] == first["place_id"]
    assert forecasts == ["31.22", "28.3", "31.22"]


@pytest.mark.parametrize(
    ("text", "kind"), [("请告诉我您想查询哪个城市的天气？", "ask"), ("Result.", "finish")]
)
async def test_glm_text_action(text, kind):
    from agentos.runtime import ChatModel

    async def respond(request):
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": text}}],
                "model": "glm-5.4",
                "usage": {"prompt_tokens": 8, "completion_tokens": 2},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        reply = await ChatModel(http).decide(
            "glm-5.4", "help", [{"role": "user", "text": "天气"}], ["weather"]
        )
        assert reply.action == {"action": kind, "text": text}
        assert reply.input_tokens == 8


async def test_chat_adapter_tool_exchange_and_receipt():
    import json

    from agentos.runtime import ChatModel

    async def respond(request):
        payload = json.loads(request.content)
        functions = [tool["function"]["name"] for tool in payload["tools"]]
        assert functions == ["github_readme", "ask_user"]
        if payload["messages"][-1]["role"] == "tool":
            assert payload["messages"][-1]["tool_call_id"] == "read-1"
            msg = {"content": "Use flask run."}
        else:
            msg = {
                "tool_calls": [
                    {
                        "id": "read-1",
                        "function": {
                            "name": "github_readme",
                            "arguments": '{"repo":"pallets/flask"}',
                        },
                    }
                ]
            }
        return httpx.Response(
            200,
            json={
                "choices": [{"message": msg}],
                "id": "response-1",
                "model": "glm-5.4",
                "usage": {"prompt_tokens": 12, "completion_tokens": 4},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        adapter = ChatModel(http)
        history = [{"role": "user", "text": "Read pallets/flask"}]
        first = await adapter.decide("glm-5.4", "read only", history, ["github_readme"])
        assert first.action["name"] == "github_readme"
        assert first.action["arguments"] == {"repo": "pallets/flask"}
        history.append(
            {
                "role": "tool",
                "id": first.action["id"],
                "args": first.action["arguments"],
                "name": "github_readme",
                "text": "Use flask run.",
            }
        )
        final = await adapter.decide("glm-5.4", "read only", history, ["github_readme"])
        assert final.action == {"action": "finish", "text": "Use flask run."}
        assert (final.call_id, final.input_tokens, final.output_tokens) == ("response-1", 12, 4)


def test_usage_cost(store, client):
    login(client)
    task = submit(client, "general", "weather", "meter")
    run = store.claim()
    store.model_call(run, "a", "glm-5.4", 1000, 100, 200)
    store.model_call(run, "a", "glm-5.4", 1000, 100, 200)
    store.model_call(run, "b", "other", 2, None)
    store.tool_call(run, "weather", {}, {}, "completed")
    usage = client.get("/api/usage").json()
    assert usage["model_calls"] == 2 and usage["tool_calls"] == 1
    assert usage["estimated_usd"] is None
    assert usage["cached_input"] == 200 and usage["uncached_input"] == 800
    assert usage["priced_calls"] == 0
    assert client.get("/api/threads/" + task["thread_id"]).json()["usage"] == usage


def test_legacy_receipt_pricing_after_migration(store, client):
    assert client.get("/api/usage").status_code == 401
    login(client)
    assert client.get("/api/usage").json()["estimated_usd"] == 0
    task = submit(client, "general", "weather", "legacy")
    run = store.claim()
    store.model_call(run, "legacy", "glm-5.4", 1000, 100)
    with store.connection(write=True) as db:
        db.execute("UPDATE model_calls SET cached_input = NULL WHERE run = %s", (run["id"],))
    store.initialize()
    usage = client.get("/api/threads/" + task["thread_id"]).json()["usage"]
    assert usage["estimated_usd"] is None
    assert usage["models"][0]["cached_input"] is None


def test_explicit_agent_id_and_text_mention_resolve_independently(client):
    login(client)
    reader = make_agent(client, name="general")

    task = submit(client, "general", "@General Agent weather", "detail")
    assert task["agent_id"] == "general"
    replay = submit(client, "general", "@General Agent weather", "detail")
    assert replay["thread_id"] == task["thread_id"]
    assert len(client.get("/api/tasks").json()) == 1

    mention = {"text": "@general read the README", "request_id": "typed"}
    assert client.post("/api/tasks", json=mention).json()["agent_id"] == reader["id"]
    make_agent(client, name="general")
    ambiguous = client.post("/api/tasks", json={**mention, "request_id": "ambiguous"})
    assert ambiguous.status_code == 409
    assert ambiguous.json()["error"] == "ambiguous_agent"

    name_as_id = {"agent_id": "General Agent", "text": "weather", "request_id": "display-name"}
    assert client.post("/api/tasks", json=name_as_id).status_code == 404


async def test_router_inference_and_mention(store, client):
    login(client)
    reader = make_agent(client)

    def dispatch(text, key):
        return client.post("/api/tasks", json={"text": text, "request_id": key})

    first = dispatch("Read the Flask repository", "auto")
    assert first.status_code == 200
    task = first.json()

    class RoutingModel(ScriptModel):
        async def route(self, model, text, agents):
            assert reader["id"] in [a["id"] for a in agents]
            return ModelReply({"agent_id": reader["id"]}, model, 8, 1)

    model = RoutingModel([{"action": "finish", "text": "done"}])
    await Worker(store, model, None).once()
    result = client.get("/api/threads/" + task["thread_id"]).json()
    assert result["agent_id"] == reader["id"]
    assert result["usage"]["model_calls"] == 2
    assert model.inputs[0][-1] == ["github_readme"]
    assert dispatch("Read the Flask repository", "auto").json()["id"] == task["id"]
    assert dispatch("@" + reader["name"] + " hello", "direct").json()["agent_id"] == reader["id"]
    assert dispatch("@missing hello", "missing").status_code == 422


async def test_two_city_tool_batch(store, client):
    import json

    from agentos.runtime import ChatModel

    login(client)
    task = submit(client, "general", "查下上海和纽约的天气", "two-cities")
    cities = ["Shanghai", "New York"]

    async def respond(request):
        history = json.loads(request.content)["messages"]
        if history[-1]["role"] == "tool":
            assert [m["tool_call_id"] for m in history[-2:]] == cities
            assert [c["id"] for c in history[-3]["tool_calls"]] == cities
            msg = {"content": "上海和纽约的天气"}
        else:
            msg = {
                "tool_calls": [
                    {
                        "id": city,
                        "function": {"name": "weather", "arguments": json.dumps({"city": city})},
                    }
                    for city in cities
                ]
            }
        return httpx.Response(200, json={"choices": [{"message": msg}]})

    async def weather(name, args):
        assert name == "weather"
        return {"city": args["city"]}

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        await Worker(store, ChatModel(http), weather).once()
    detail = client.get("/api/threads/" + task["thread_id"]).json()
    assert detail["status"] == "completed"
    assert [c["args"]["city"] for c in detail["calls"]] == cities
    assert detail["usage"]["model_calls"] == 2


async def test_execution_log_rejected_model_request(store, client):
    import json

    from agentos.runtime import ChatModel

    login(client)
    task = submit(client, "general", "weather", "trace")

    async def provider(request):
        message = {
            "reasoning_content": "private-thinking-marker",
            "tool_calls": [
                {
                    "id": "c1",
                    "function": {
                        "name": "weather",
                        "arguments": json.dumps({"city": "Shanghai", "token": "secret-marker"}),
                    },
                },
                {"id": "c2", "function": {"name": "weather", "arguments": "{"}},
            ],
        }
        return httpx.Response(200, json={"choices": [{"message": message}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        await Worker(store, ChatModel(http), None).once()
    trace = client.get("/api/threads/" + task["thread_id"]).json()["execution_log"][0]
    assert [e["kind"] for e in trace["events"]] == [
        "queued",
        "started",
        "model_request",
        "model_response",
        "failed",
    ]
    response = trace["events"][-2]["data"]
    assert response["requests"][0]["arguments"] == {"city": "Shanghai"}
    assert response["requests"][1]["issue"] == "invalid_arguments"
    assert response["action"] == "invalid"
    assert "marker" not in json.dumps(trace)


def test_historical_execution_log(store, client):
    login(client)
    task = submit(client, "general", "weather", "old")
    run = store.claim()
    store.model_call(run, "old-response", "glm-5.4", 12, 3)
    store.finish(run, "failed", "invalid_tool")
    with store.connection(True) as db:
        db.execute("DELETE FROM run_events WHERE run=%s", (run["id"],))
    trace = client.get("/api/threads/" + task["thread_id"]).json()["execution_log"][0]
    assert trace["legacy"] and not trace["events"]
    assert trace["error"] == "invalid_tool"
    assert trace["model_receipts"][0]["id"] == "old-response"


def test_upgrade_agent_names_from_latest_version_once(tmp_path: Path, pg_dsn_factory):
    from agentos.sqlite_import import import_sqlite_workspace
    from agentos.store import salted_password

    old_db = tmp_path / "pre_display_name.db"
    agent_id = "agent-custom"
    task_id = "task-old"
    thread_id = "thread-old"
    with closing(sqlite3.connect(old_db)) as raw, raw:
        raw.executescript(
            """
            PRAGMA user_version=3;
            CREATE TABLE workspaces(id TEXT PRIMARY KEY);
            CREATE TABLE users(id TEXT PRIMARY KEY, ws TEXT NOT NULL, username TEXT UNIQUE NOT NULL, password TEXT NOT NULL, locale TEXT NOT NULL DEFAULT 'en');
            CREATE TABLE routers(id TEXT PRIMARY KEY, ws TEXT NOT NULL, owner TEXT NOT NULL);
            CREATE TABLE agents(id TEXT PRIMARY KEY, ws TEXT NOT NULL, owner TEXT NOT NULL);
            CREATE TABLE versions(agent TEXT NOT NULL, version INTEGER NOT NULL, name TEXT NOT NULL, instructions TEXT NOT NULL, tools TEXT NOT NULL, model TEXT NOT NULL, PRIMARY KEY(agent, version));
            CREATE TABLE tasks(id TEXT PRIMARY KEY, thread_id TEXT UNIQUE NOT NULL, router_id TEXT NOT NULL, ws TEXT NOT NULL, owner TEXT NOT NULL, agent_id TEXT NOT NULL, version INTEGER NOT NULL, model TEXT NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL, question_id TEXT, created REAL NOT NULL);
            CREATE TABLE task_members(member TEXT NOT NULL, task TEXT NOT NULL, PRIMARY KEY(member, task));
            CREATE TABLE runs(seq INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, task TEXT NOT NULL, ws TEXT NOT NULL, author TEXT NOT NULL, request_id TEXT NOT NULL, input TEXT NOT NULL, state TEXT NOT NULL, lease TEXT, lease_until REAL);
            CREATE TABLE messages(seq INTEGER PRIMARY KEY, task TEXT NOT NULL, run TEXT NOT NULL, role TEXT NOT NULL, text TEXT NOT NULL, created REAL, time_source TEXT NOT NULL DEFAULT 'sent');
            CREATE TABLE run_events(seq INTEGER PRIMARY KEY, run TEXT NOT NULL, created REAL NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL);
            INSERT INTO workspaces VALUES ('workspace');
            INSERT INTO routers VALUES ('main', 'workspace', 'owner');
            INSERT INTO agents VALUES ('general', 'workspace', 'owner');
            INSERT INTO agents VALUES ('agent-custom', 'workspace', 'owner');
            INSERT INTO versions VALUES ('general', 1, 'General Agent', 'Help the user with their request.', '["weather"]', 'test-model');
            INSERT INTO versions VALUES ('agent-custom', 1, 'First', 'Read the README', '["github_readme"]', '');
            INSERT INTO versions VALUES ('agent-custom', 2, 'Second', 'Second', '["github_readme"]', '');
            INSERT INTO versions VALUES ('agent-custom', 3, 'Third', 'Third', '["github_readme"]', '');
            INSERT INTO tasks VALUES ('task-old', 'thread-old', 'main', 'workspace', 'owner', 'agent-custom', 1, 'test-model', '@First hello', 'queued', NULL, 1700000000.0);
            INSERT INTO task_members VALUES ('owner', 'task-old');
            INSERT INTO runs VALUES (1, 'run-old', 'task-old', 'workspace', 'owner', 'old', '@First hello', 'queued', NULL, NULL);
            INSERT INTO messages VALUES (1, 'task-old', 'run-old', 'user', '@First hello', 1700000000.0, 'sent');
            INSERT INTO run_events VALUES (1, 'run-old', 1700000000.0, 'queued', '{"agent":"First","agent_id":"agent-custom","version":1}');
            """
        )
        raw.execute(
            "INSERT INTO users VALUES ('owner', 'workspace', 'owner', ?, 'en')",
            (salted_password("testing-secret"),),
        )

    store = Store(
        Settings(
            database=pg_dsn_factory(),
            username="owner",
            password="testing-secret",
            default_model="test-model",
        )
    )
    import_sqlite_workspace(store, old_db)
    with store.connection(True) as db:
        assert (
            db.execute("SELECT display_name FROM agents WHERE id=%s", (agent_id,)).fetchone()[
                "display_name"
            ]
            == "Third"
        )
        db.execute("UPDATE agents SET display_name='Renamed' WHERE id=%s", (agent_id,))
    store.initialize()
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as client:
        login(client)
        agents = client.get("/api/agents").json()
        assert [(a["name"], a["version"]) for a in agents] == [
            ("General Agent", 1),
            ("Renamed", 3),
        ]
        detail = client.get("/api/threads/" + thread_id).json()
        assert (detail["id"], detail["agent_id"], detail["version"]) == (task_id, agent_id, 1)
    with store.connection() as db:
        assert [
            r["name"]
            for r in db.execute(
                "SELECT name FROM versions WHERE agent=%s ORDER BY version", (agent_id,)
            )
        ] == ["First", "Second", "Third"]


def test_rename_by_id_is_scoped_and_idempotent(store, client):
    login(client)
    agent = make_agent(client)
    url = "/api/agents/" + agent["id"]
    for _ in range(2):
        saved = client.patch(url, json={"name": " General Agent "})
        assert saved.is_success, saved.text
        assert saved.json()["id"] == agent["id"] and saved.json()["version"] == 1
    for invalid in (" ", "x" * 181):
        assert client.patch(url, json={"name": invalid}).status_code == 422
    assert client.patch(url, json={"name": "bad", "model": "stale"}).status_code == 422
    with store.connection(True) as db:
        db.execute("INSERT INTO workspaces VALUES ('other')")
        db.execute("UPDATE agents SET ws='other' WHERE id='general'")
    assert client.patch("/api/agents/general", json={"name": "Denied"}).status_code == 404
    (row,) = client.get("/api/agents").json()
    assert row["name"] == "General Agent"
    assert all(row[k] == agent[k] for k in ("id", "version", "instructions", "model", "tools"))
    with store.connection() as db:
        assert (
            db.execute("SELECT count(*) AS cnt FROM versions WHERE agent=%s", (agent["id"],)).fetchone()["cnt"]
            == 1
        )


def test_full_definition_only_versions_execution_changes(client):
    login(client)
    body = {
        "name": "First",
        "instructions": "Help",
        "tools": ["weather", "github_readme"],
        "model": "",
    }
    agent = client.post("/api/agents", json=body).json()
    url = "/api/agents/" + agent["id"]
    equivalent = body | {"name": "Second", "tools": list(reversed(body["tools"]))}
    assert client.put(url, json=equivalent).json()["version"] == 1
    changed = body | {"name": "Third", "tools": [], "model": "new"}
    assert client.put(url, json=changed).json()["version"] == 2
    assert client.put(url, json=changed).json()["version"] == 2
    assert client.put(url, json=body | {"name": "Invalid", "tools": ["missing"]}).status_code == 422
    assert client.get("/api/agents").json()[-1]["name"] == "Third"
    assert client.patch(url, json={"name": "From stale form"}).is_success
    row = client.get("/api/agents").json()[-1]
    assert (row["name"], row["model"], row["tools"], row["version"]) == (
        "From stale form",
        "new",
        [],
        2,
    )


def test_rename_dispatch_and_historical_labels(store, client):
    login(client)
    first = make_agent(client, "Old")
    tid = submit(client, first["id"], "@Old original", "before")["thread_id"]
    thread_url = "/api/threads/" + tid
    before = client.get(thread_url).json()
    queued = before["execution_log"][0]["events"][0]["data"]
    assert (queued["agent"], queued["agent_id"], queued["version"]) == ("Old", first["id"], 1)
    client.patch("/api/agents/" + first["id"], json={"name": "Current"})

    def typed(name, request):
        return client.post(
            "/api/tasks", json={"text": "@" + name + " hello", "request_id": request}
        )

    assert typed("Old", "unknown").json()["error"] == "unknown_mention"
    assert typed("Current", "unique").json()["agent_id"] == first["id"]
    second = make_agent(client, "Old")
    assert typed("Old", "reused").json()["agent_id"] == second["id"]
    assert submit(client, first["id"], "@Old from draft", "chosen")["agent_id"] == first["id"]
    make_agent(client, "Current")
    assert typed("Current", "ambiguous").json()["error"] == "ambiguous_agent"
    after = client.get(thread_url).json()
    assert after["agent_name"] == "Current" and after["messages"] == before["messages"]
    assert after["execution_log"] == before["execution_log"]
    row = next(t for t in client.get("/api/tasks").json() if t["thread_id"] == tid)
    assert (row["agent_name"], row["version"]) == ("Current", 1)
