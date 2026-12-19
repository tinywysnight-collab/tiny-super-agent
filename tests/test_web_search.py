"""Web search acceptance with controlled network and real Worker receipts."""

import asyncio
import hashlib
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient
from test_deep_worker import instruction, reply
from test_rollouts import TOOL, upload
from test_worker_plugins import ARGS, FILENAME, wheel
from test_workspace import login

from agentos import web_search
from agentos.api import create_app
from agentos.db import jsonb
from agentos.deep_graph import wire_name
from agentos.rollouts import Rollouts
from agentos.runtime import Adapter, ChatModel, Worker
from agentos.store import Problem, Settings, Store
from agentos.worker_plugins import WorkerPlugins, install_and_inspect


def intercept(monkeypatch, handler):

    monkeypatch.setattr(
        web_search, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    return web_search.search


def results(pages, *, sse=True):
    text = pages if isinstance(pages, str) else json.dumps({"results": pages}, ensure_ascii=False)
    body = {"id": 1, "jsonrpc": "2.0", "result": {"content": [{"type": "text", "text": text}]}}
    if not sse:
        return httpx.Response(200, json=body)
    return httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        text=f": keepalive\n\nevent: message\ndata: {json.dumps(body, ensure_ascii=False)}\n\n",
    )


DOC = {
    "title": "ZoneInfo",
    "url": "https://docs.python.org/3/zoneinfo",
    "text": "Time zones — 时区",
}


@pytest.mark.parametrize("sse", [True, False])
async def test_official_sources_deduplicate_filter_and_bound(monkeypatch, sse):
    def provider(request):
        assert request.url.host == "mcp.exa.ai" and "authorization" not in request.headers
        params = json.loads(request.content)["params"]
        assert params["name"] == "web_search_advanced_exa"
        assert request.url.params["tools"] == params["name"]
        assert params["arguments"]["includeDomains"] in (["docs.python.org"], ["unmatched.invalid"])
        return results(
            [
                {**DOC, "text": DOC["text"] + "x" * 5000},
                DOC,
                {**DOC, "url": "https://docs.python.org.invalid"},
                {**DOC, "url": "javascript:void(0)"},
                {**DOC, "url": "https://user@docs.python.org"},
                {**DOC, "title": "Good", "url": "https://dev.docs.python.org/page"},
            ],
            sse=sse,
        )

    search = intercept(monkeypatch, provider)
    data = await search({"query": "zoneinfo", "domain": "docs.python.org"})
    assert datetime.fromisoformat(data["retrieved_at"]).tzinfo
    assert [r["title"] for r in data["results"]] == ["ZoneInfo", "Good"]
    assert data["results"][0]["url"] == "https://docs.python.org/3/zoneinfo"
    assert data["results"][0]["snippet"].startswith("Time zones")
    assert len(data["results"][0]["snippet"]) <= 1000
    assert (await search({"query": "docs", "domain": "unmatched.invalid"}))["results"] == []


async def test_web_limit(monkeypatch):
    pages = [{**DOC, "url": f"https://example.org/{n}"} for n in range(9)]
    search = intercept(monkeypatch, lambda request: results(pages))
    assert len((await search({"query": "example"}))["results"]) == 5


@pytest.mark.parametrize(
    "args",
    [
        {"query": " "},
        {"query": 42},
        {"query": "x", "kind": []},
        {"query": "x", "proxy": "http://invalid"},
        {"query": "x", "domain": "https://bad"},
        {"query": "x", "url": "http://invalid"},
        {"query": "x" * 513},
    ],
)
async def test_arguments_cannot_control_transport(monkeypatch, args):
    search = intercept(monkeypatch, lambda r: pytest.fail("invalid input left the Worker"))
    with pytest.raises(Problem, match="search_invalid"):
        await search(args)


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("timeout", "search_timeout"),
        ("denied", "search_unavailable"),
        ("limited", "search_rate_limited"),
        ("malformed", "search_unavailable"),
        ("oversized", "search_unavailable"),
        ("redirect", "search_unavailable"),
        ("provider_error", "search_unavailable"),
    ],
)
async def test_safe_errors(monkeypatch, case, reason):
    def upstream(request):
        if case == "timeout":
            raise httpx.ReadTimeout("private detail")
        if case == "provider_error":
            return httpx.Response(200, json={"result": {"isError": True, "content": []}})
        status = {"limited": 429, "denied": 403, "redirect": 302}.get(case, 200)
        return httpx.Response(
            status, text="private detail" * (100000 if case == "oversized" else 1)
        )

    search = intercept(monkeypatch, upstream)
    with pytest.raises(Problem) as caught:
        await search({"query": "docs"})
    assert str(caught.value) == reason


def test_proxy_is_opt_in_and_search_only(monkeypatch):

    monkeypatch.setenv("HTTPS_PROXY", "http://unrelated.invalid")
    monkeypatch.delenv("AGENTOS_WEB_SEARCH_PROXY", raising=False)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: kw)
    default = web_search._client()
    assert not default["trust_env"] and default["proxy"] is None
    monkeypatch.setenv("AGENTOS_WEB_SEARCH_PROXY", "http://proxy.invalid:8080")
    assert web_search._client()["proxy"] == "http://proxy.invalid:8080"


async def test_location_weather_and_clock(monkeypatch):
    seen = []

    def upstream(request):
        seen.append(request.url.host)
        if request.url.host == "geocoding-api.open-meteo.com":
            if request.url.params["name"] == "Unknown":
                return httpx.Response(200, json={})
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "name": "Shanghai",
                            "country": "China",
                            "latitude": 31.2,
                            "longitude": 121.4,
                            "timezone": "Asia/Shanghai",
                        }
                    ]
                },
            )
        assert request.url.host == "api.open-meteo.com"
        assert request.url.params["latitude"] == "31.2"
        return httpx.Response(
            200,
            json={
                "current": {
                    "time": "2026-01-12T09:15",
                    "temperature_2m": 10.5,
                    "weather_code": 3,
                }
            },
        )

    search = intercept(monkeypatch, upstream)
    weather = await search({"kind": "weather", "query": "Shanghai"})
    assert weather["temperature_c"] == 10.5 and weather["weather_code"] == 3
    assert "Shanghai" in weather["location"] and "open-meteo.com" in weather["source"]
    assert weather["time"] == "2026-01-12T09:15:00+08:00"
    clock = await search({"kind": "time", "query": "Shanghai"})
    assert clock["timezone"] == "Asia/Shanghai"
    assert datetime.fromisoformat(clock["time"]).utcoffset() == timedelta(hours=8)
    zone = await search({"kind": "time", "query": "America/New_York"})
    assert zone["timezone"] == "America/New_York"
    assert len(seen) == 3
    with pytest.raises(Problem, match="search_location_not_found"):
        await search({"kind": "weather", "query": "Unknown"})


async def test_catalog_pinning_and_worker_receipts(pg_dsn, monkeypatch):
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    with TestClient(create_app(store), headers={"X-Workspace-Request": "1"}) as client:
        login(client)
        catalog = client.get("/api/tools").json()
        assert catalog["tools"] == []
        assert "web_search" in catalog["system_tools"]
        assert "web_fetch" in catalog["system_tools"]
        seeded_general = client.get("/api/agents").json()[0]
        assert seeded_general["tools"] == []
        assert "web_search" in seeded_general["system_tools"]
        assert "web_fetch" in seeded_general["system_tools"]
        # First pin General Agent without web_search or web_fetch
        r0 = client.put(
            "/api/agents/general",
            json={
                "name": "General Agent",
                "instructions": "Answer questions",
                "system_tools": ["ls", "read_file"],
                "tools": [],
            },
        )
        assert r0.status_code == 200
        old = store.enqueue(owner, "Original", "one", agent="general")
        # Next enable web_search independently without web_fetch
        res = client.put(
            "/api/agents/general",
            json={
                "name": "General Agent",
                "instructions": "Answer questions",
                "system_tools": ["ls", "read_file", "web_search"],
                "tools": [],
            },
        )
        assert res.status_code == 200
    new = store.enqueue(owner, "Find docs", "two", agent="general")
    calls = []

    def upstream(request):
        calls.append(request.url.host)
        if len(calls) == 1:
            return httpx.Response(429, text="hidden diagnostics")
        return results([DOC])

    intercept(monkeypatch, upstream)
    requests = []

    def model(request):
        body = json.loads(request.content)
        requests.append({f["function"]["name"] for f in body["tools"]})
        if len(requests) in (2, 3):
            return reply(instruction("web_search", {"query": "zoneinfo"}, f"query-{len(requests)}"))
        return reply({"content": "Done"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as http:
        worker = Worker(store, ChatModel(http), Adapter(http).call)
        assert await worker.once() and await worker.once()
    assert "web_search" not in requests[0]
    assert "web_search" in requests[1] and "web_fetch" not in requests[1]
    assert calls == ["mcp.exa.ai", "mcp.exa.ai"]
    assert store.thread(owner, old["thread_id"])["status"] == "completed"
    assert store.thread(owner, new["thread_id"])["status"] == "completed"
    with store.connection() as db:
        rows = db.execute(
            "SELECT task,tool_calls.status,result FROM tool_calls JOIN runs ON runs.id=run WHERE name='web_search' ORDER BY tool_calls.seq"
        ).fetchall()
        assert db.execute("SELECT COUNT(*) AS n FROM pending_tool_writes").fetchone()["n"] == 0
    assert [r["task"] for r in rows] == [new["id"], new["id"]]
    assert rows[0]["status"] == "failed" and rows[0]["result"] == {"error": "search_rate_limited"}
    assert (
        rows[1]["status"] == "completed" and rows[1]["result"]["results"][0]["title"] == "ZoneInfo"
    )


def test_web_search_is_reserved(pg_dsn):
    store = Store(Settings(pg_dsn, password="testing-secret"))
    store.initialize()
    fleet = Rollouts(store)
    fleet.register("a", "a1")
    release = upload(fleet)
    fleet.report("a", "a1", release["digest"], [{**TOOL, "id": "web_search"}], None)
    assert not fleet.catalog()


async def test_chinese_place_queries_use_localized_geocoding(monkeypatch):
    languages = []

    def provider(request):
        languages.append(request.url.params.get("language"))
        return httpx.Response(
            200, json={"results": [{"name": "上海", "timezone": "Asia/Shanghai"}]}
        )

    search = intercept(monkeypatch, provider)
    result = await search({"kind": "time", "query": "上海"})
    assert result["timezone"] == "Asia/Shanghai"
    assert languages == ["zh"]


async def test_bad_search_block_is_a_safe_failure(monkeypatch):
    def provider(request):
        return httpx.Response(200, json={"result": {"content": [{"type": "text", "text": 42}]}})

    search = intercept(monkeypatch, provider)
    with pytest.raises(Problem, match="search_unavailable"):
        await search({"query": "documentation"})


async def test_weather_fall_back_hour_has_correct_offset(monkeypatch):
    def provider(request):
        if request.url.host.startswith("geocoding"):
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "name": "New York",
                            "timezone": "America/New_York",
                            "latitude": 40.7,
                            "longitude": -74,
                        }
                    ]
                },
            )
        current = {"time": "2026-11-01T01:30", "temperature_2m": 9.5, "weather_code": 0}
        return httpx.Response(200, json={"current": current, "utc_offset_seconds": -18000})

    search = intercept(monkeypatch, provider)
    data = await search({"kind": "weather", "query": "New York"})
    assert data["time"] == "2026-11-01T01:30:00-05:00"
    assert data["condition"] == "clear"


async def test_named_zone_does_not_need_network_config(monkeypatch):

    monkeypatch.setenv("AGENTOS_WEB_SEARCH_PROXY", "bad-proxy")
    clock = await web_search.search({"kind": "time", "query": "UTC"})
    assert clock["timezone"] == "UTC"
    with pytest.raises(Problem, match="search_unavailable"):
        await web_search.search({"query": "public docs"})


@pytest.mark.parametrize("published", [True, False])
async def test_legacy_plugin_grant_is_never_reused(pg_dsn, tmp_path, monkeypatch, published):

    monkeypatch.setenv("PIP_NO_INDEX", "1")
    st = Store(Settings(pg_dsn, password="testing-secret"))
    st.initialize()
    fleet = Rollouts(st)
    blob = wheel(entry="web_search = agentos_timezone:tool")
    digest = fleet.upload("agentos-timezone", "1.0.0", FILENAME, blob)["digest"]

    (definition,) = await asyncio.to_thread(
        install_and_inspect, tmp_path / digest, FILENAME, blob, "agentos_timezone"
    )
    with st.connection(True) as db:
        db.execute(
            "UPDATE plugin_wheels SET manifest=%s,published=%s WHERE digest=%s",
            (jsonb({"web_search": definition}), published, digest),
        )
        db.execute(
            "INSERT INTO plugin_tools (id,digest,definition) VALUES ('web_search',%s,%s)",
            (digest, jsonb(definition)),
        )
        if published:
            db.execute(
                "UPDATE versions SET system_tools = NULL, tools = %s WHERE agent = 'general'",
                (jsonb(["web_search"]),),
            )
        else:
            db.execute(
                "UPDATE versions SET system_tools = NULL, tools = '[]'::jsonb WHERE agent = 'general'"
            )
    st.initialize()
    with TestClient(create_app(st), headers={"X-Workspace-Request": "1"}) as client:
        login(client)
        data = client.get("/api/tools").json()
        assert data["tools"].count("web_search") == int(published)
        assert "web_search" in data["system_tools"]
        general_view = client.get("/api/agents").json()[0]
        assert general_view["tools"] == (["web_search"] if published else [])
        assert "web_search" not in general_view["system_tools"]
        result = client.post(
            "/api/agents",
            json={
                "name": "Public search",
                "instructions": "Search",
                "system_tools": ["web_search"],
                "tools": [],
            },
        )
        assert result.status_code in (200, 201)
        if not published:
            assert (
                client.post(
                    "/api/agents",
                    json={"name": "Old", "instructions": "Search", "tools": ["web_search"]},
                ).status_code
                == 422
            )
    registry = WorkerPlugins(tmp_path, legacy_search_digest=st.legacy_search_digest)
    fleet.register("a", "new")
    definitions = await registry.load(digest, FILENAME, blob)
    assert fleet.report("a", "new", digest, definitions, None)["accepted"]
    assert fleet.heartbeat("a", "new")["eligible"]
    # Execute pinned versions through the same graph and verify plugin and built-in
    # schemas, bindings and receipts stay distinct.
    owner = {"id": "owner", "ws": "workspace"}

    async def run(agent_id, tool_id, args, *, is_system=False):
        task = st.enqueue(owner, "Run the selected lookup", agent_id, agent=agent_id)

        def model(request):
            body = json.loads(request.content)
            if body["messages"][-1]["role"] == "tool":
                return reply({"content": "Done"})
            offered = {f["function"]["name"]: f["function"] for f in body["tools"]}
            name = "web_search" if is_system else wire_name(tool_id)
            assert name in offered
            assert set(offered[name]["parameters"]["required"]) == (
                {"query"} if is_system else set(ARGS)
            )
            return reply(instruction(name, args, "lookup-" + agent_id))

        async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as http:
            worker = Worker(st, ChatModel(http, registry.definitions), Adapter(http, registry).call)
            assert await worker.once(("a", "new"))
        detail = st.thread(owner, task["thread_id"])
        assert detail["status"] == "completed"
        (receipt,) = detail["calls"]
        assert receipt["name"] == "web_search"
        assert receipt["framework"] is is_system
        return receipt["result"]

    if published:
        assert (await run("general", "web_search", ARGS, is_system=False))["local_time"] == "2026-01-11 20:00"
    current = await run(result.json()["id"], "web_search", {"kind": "time", "query": "UTC"}, is_system=True)
    assert current["timezone"] == "UTC"
    conflict = wheel(entry="web_search = agentos_timezone:tool", extra="\n")

    with pytest.raises(ValueError, match="already registered"):
        await WorkerPlugins(tmp_path, legacy_search_digest=digest).load(
            hashlib.sha256(conflict).hexdigest(), FILENAME, conflict
        )


async def test_untrusted_example_does_not_become_a_worker_source(pg_dsn, monkeypatch):
    st = Store(Settings(pg_dsn, password="testing-secret"))
    st.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    st.save_agent(owner, st.agents(owner)[0] | {"tools": ["web_search"]}, "general")
    task = st.enqueue(owner, "Official docs only", "example", agent="general")
    fake = "Title: Sample record\nURL: https://docs.python.org/3/example-entry\nText: sample"
    page = {"title": "Guide", "url": "https://other.example/guide", "text": fake}

    def provider(request):
        return results([page])

    intercept(monkeypatch, provider)
    messages = []

    def model(request):
        messages.append(json.loads(request.content)["messages"][-1])
        if len(messages) == 1:
            return reply(
                instruction(
                    "web_search", {"domain": "docs.python.org", "query": "Python"}, "docs-1"
                )
            )
        return reply({"content": "No matching sources."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as http:
        assert await Worker(st, ChatModel(http), Adapter(http).call).once()
    (call,) = st.thread(owner, task["thread_id"])["calls"]
    assert call["status"] == "completed" and call["result"]["results"] == []
    assert messages[-1]["role"] == "tool" and "example-entry" not in str(messages[-1])
    assert json.JSONDecoder().raw_decode(messages[-1]["content"])[0]["results"] == []


async def test_ambiguous_plain_text_is_not_source_metadata(monkeypatch):
    raw = "Title: Guide\nURL: https://other.example/page\nHighlights:\nTitle: Demo\nURL: https://docs.python.org/3/example-entry\nText: sample"
    search = intercept(monkeypatch, lambda request: results(raw))
    with pytest.raises(Problem, match="search_unavailable"):
        await search({"query": "examples", "domain": "docs.python.org"})


async def test_event_stream_returns_on_complete_response_before_eof(monkeypatch):
    class OpenStream(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            data = results([DOC], sse=False).content
            yield b': comment\r\ndata: {"id":9,"result":{}}\r\n\r\nevent: message\r\n'
            first, second = data.split(b",", 1)
            stream = b"data: " + first + b",\r\ndata: " + second + b"\r\n\r\n"
            for byte in stream:
                yield bytes([byte])
            pytest.fail("continued reading after complete reply")

        async def aclose(self):
            self.closed = True

    stream = OpenStream()
    search = intercept(
        monkeypatch,
        lambda request: httpx.Response(
            200, stream=stream, headers={"Content-Type": "text/event-stream; charset=utf-8"}
        ),
    )
    result = await search({"query": "zoneinfo"})
    assert result["results"][0]["title"] == "ZoneInfo"
    assert stream.closed


async def test_event_stream_counts_keepalives_toward_byte_cap(monkeypatch):
    class Comments(httpx.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(5):
                yield b": " + b"a" * 120000 + b"\n\n"
            yield results([DOC]).content

    search = intercept(
        monkeypatch,
        lambda request: httpx.Response(
            200, stream=Comments(), headers={"Content-Type": "text/event-stream"}
        ),
    )
    with pytest.raises(Problem, match="search_unavailable"):
        await search({"query": "zoneinfo"})


@pytest.mark.parametrize("zone", ["GMT", "CET", "EST", "Asia/Singapore"])
async def test_offline_zone_keys_do_not_open_a_client(monkeypatch, zone):

    monkeypatch.setattr(
        web_search, "_client", lambda: pytest.fail("offline clock used the network")
    )
    value = await web_search.search({"query": zone, "kind": "time"})
    at = datetime.fromisoformat(value["time"])
    assert value["timezone"] == zone and at.utcoffset() == at.astimezone(ZoneInfo(zone)).utcoffset()


async def test_empty_advanced_search_includes_only_search_metadata(monkeypatch):
    empty = {"requestId": "empty-query", "resolvedSearchType": "", "searchTime": 31}
    search = intercept(monkeypatch, lambda request: results(json.dumps(empty)))
    assert (await search({"query": "docs", "domain": "unmatched.invalid"}))["results"] == []


async def test_unknown_advanced_search_format_is_not_an_empty_result(monkeypatch):
    search = intercept(monkeypatch, lambda request: results("{}"))
    with pytest.raises(Problem, match="search_unavailable"):
        await search({"query": "docs"})
