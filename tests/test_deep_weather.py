import json

import httpx
import pytest
from demo_tools import Adapter
from test_deep_worker import instruction, reply

from agentos.runtime import ChatModel, Worker
from agentos.store import Settings, Store

pytestmark = pytest.mark.usefixtures("demo_tools")


def lookup(city, call_id):
    return instruction("weather", {"city": city}, call_id)


def observation(city, country="China", code="CN"):
    return {
        "city": city,
        "country": country,
        "country_code": code,
        "current": {"temperature_2m": 18},
        "source": "https://open-meteo.com/",
    }


async def test_weather_reused_across_model_turns_batch_and_delegate_until_next_run(tmp_path):
    store = Store(Settings(tmp_path / "weather.sqlite", password="test"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    thread = store.enqueue(owner, "Weather?", "start", agent="general")["thread_id"]
    queries = [("shanghai,CN", "same-batch"), ("Beijing", "other")]
    turns = iter(
        [
            instruction("ask_user", {"text": "Which city?"}, "ask"),
            {
                "tool_calls": [
                    lookup("Shanghai", ident)["tool_calls"][0] for ident in ("first", "again")
                ]
            },
            {"tool_calls": [lookup(city, ident)["tool_calls"][0] for city, ident in queries]},
            instruction(
                "task",
                {"description": "Confirm Shanghai weather", "subagent_type": "general-purpose"},
                "delegate",
            ),
            lookup("Shanghai, China", "child"),
            {"content": "Shanghai is 18 C."},
            {"content": "Both cities are 18 C."},
            lookup("Shanghai", "refresh"),
            {"content": "Updated."},
        ]
    )
    provider_inputs = []
    actual = []

    def model(request):
        provider_inputs.append(json.loads(request.content)["messages"])
        return reply(next(turns))

    async def weather(name, args):
        actual.append(args["city"])
        return observation("Beijing" if args["city"] == "Beijing" else "Shanghai")

    async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as http:
        worker = Worker(store, ChatModel(http), weather)
        assert await worker.once()
        question = store.thread(owner, thread)["question_id"]
        store.enqueue(owner, "上海和北京", "answer", thread=thread, question=question)
        assert await worker.once()
        store.enqueue(owner, "Refresh Shanghai", "refresh", thread=thread)
        assert await worker.once()

    assert actual == ["Shanghai", "Beijing", "Shanghai"]
    detail = store.thread(owner, thread)
    assert detail["status"] == "completed"
    assert [c["call_id"] for c in detail["calls"]] == ["first", "other", "delegate", "refresh"]
    assert detail["usage"]["tool_calls"] == 4
    assert detail["usage"]["model_calls"] == len(provider_inputs) == 9
    reuse_events = [
        e["data"] for e in detail["execution_log"][1]["events"]
        if e["kind"] == "tool_result" and e["data"].get("reused")
    ]
    assert [(e["id"], e["receipt"]) for e in reuse_events] == [
        (call_id, detail["calls"][0]["seq"]) for call_id in ("again", "same-batch", "child")
    ]
    for call_id in ("first", "again", "same-batch", "child", "refresh"):
        outputs = [
            m for messages in provider_inputs for m in messages if m.get("tool_call_id") == call_id
        ]
        assert outputs and all(json.loads(json.loads(m["content"])["data"]) == observation("Shanghai") for m in outputs)


@pytest.mark.parametrize(
    ("first", "first_result", "next_city"),
    [
        ("Paris, US", observation("Paris", "United States", "US"), "Paris"),
        ("Paris, France", observation("Paris", "France", "FR"), "Paris, US"),
        ("Springfield", {"choices": [{"name": "Springfield"}]}, "Springfield"),
    ],
)
async def test_weather_needs_new_lookup_for_ambiguous_or_different_places(
    tmp_path, first, first_result, next_city
):
    store = Store(Settings(tmp_path / "places.sqlite", password="test"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    thread = store.enqueue(owner, "Check both", "start", agent="general")["thread_id"]
    turns = iter([lookup(first, "first"), lookup(next_city, "second"), {"content": "Done."}])
    actual = []

    async def weather(name, args):
        actual.append(args["city"])
        return first_result if len(actual) == 1 else observation(next_city)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: reply(next(turns)))
    ) as http:
        assert await Worker(store, ChatModel(http), weather).once()
    assert store.thread(owner, thread)["status"] == "completed"
    assert actual == [first, next_city]


async def test_reclaimed_weather_run_reuses_only_accepted_observations(tmp_path):
    store = Store(Settings(tmp_path / "reclaim.sqlite", password="test"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    thread = store.enqueue(owner, "Shanghai and Beijing", "start", agent="general")["thread_id"]
    original = store.claim()
    assert store.tool_call(
        original, "weather", {"city": "Shanghai"}, observation("Shanghai"), "completed", "m1", "a"
    )
    with store.connection(write=True) as db:
        db.execute("UPDATE runs SET lease_until=0 WHERE id=?", (original["id"],))
    assert not store.tool_call(
        original, "weather", {"city": "Beijing"}, observation("Beijing"), "completed", "m2", "b"
    )
    turns = iter(
        [lookup("Shanghai", "confirmed"), lookup("Beijing", "fresh"), {"content": "Done."}]
    )
    fetched = []

    async def weather(name, args):
        fetched.append(args["city"])
        return observation(args["city"])

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: reply(next(turns)))
    ) as http:
        assert await Worker(store, ChatModel(http), weather).once()
    assert fetched == ["Beijing"]
    detail = store.thread(owner, thread)
    assert detail["status"] == "completed"
    assert [(c["call_id"], c["status"]) for c in detail["calls"]] == [
        ("a", "completed"),
        ("b", "superseded"),
        ("fresh", "completed"),
    ]


async def test_wrapped_weather_reuses_localized_city_after_confirming_place_with_provider(tmp_path):
    store = Store(Settings(tmp_path / "localized.sqlite", password="test"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    thread = store.enqueue(owner, "上海天气", "start", agent="general")["thread_id"]
    turns = iter(
        [
            lookup("上海，中国", "zh"),
            lookup("Shanghai", "en"),
            lookup("Beijing", "different"),
            {"content": "18 °C and 19 °C"},
            lookup("Shanghai", "refresh"),
            {"content": "20 °C"},
        ]
    )
    searches = []
    forecasts = []
    model_results = {}

    def provider(request):
        if request.url.path.endswith("/search"):
            city = request.url.params["name"]
            searches.append(city)
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": 1816670 if city == "Beijing" else 1796236,
                            "name": city,
                            "country_code": "CN",
                            "country": "中国" if city == "上海" else "China",
                            "longitude": 116.41 if city == "Beijing" else 121.47,
                            "latitude": 39.90 if city == "Beijing" else 31.22,
                        }
                    ]
                },
            )
        if request.url.path.endswith("/forecast"):
            forecasts.append(request.url)
            return httpx.Response(200, json={"current": {"temperature_2m": 17 + len(forecasts)}})
        for message in json.loads(request.content)["messages"]:
            if message["role"] == "tool":
                model_results[message["tool_call_id"]] = json.loads(json.loads(message["content"])["data"])
        return reply(next(turns))

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        adapter = Adapter(http)

        async def dispatch(name, args):
            return await adapter.call(name, args)

        async def lookup_weather(city, observations):
            return await adapter.weather(city, observations)

        worker = Worker(store, ChatModel(http), dispatch, weather_lookup=lookup_weather)
        assert await worker.once()
        store.enqueue(owner, "Refresh the weather", "new", thread=thread)
        assert await worker.once()
    assert searches == ["上海", "Shanghai", "Beijing", "Shanghai"]
    assert len(forecasts) == 3
    assert model_results["zh"] == model_results["en"]
    detail = store.thread(owner, thread)
    calls = detail["calls"]
    assert [(c["call_id"], c["result"]["current"]["temperature_2m"]) for c in calls] == [
        ("zh", 18),
        ("different", 19),
        ("refresh", 20),
    ]
    events = detail["execution_log"][0]["events"]
    assert [e["kind"] for e in events if e["data"].get("id") == "en"] == [
        "tool_request", "tool_result",
    ]
    reused = next(e["data"] for e in events if e["kind"] == "tool_result" and e["data"].get("reused"))
    assert reused["id"] == "en" and reused["receipt"] == calls[0]["seq"]
