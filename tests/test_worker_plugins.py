import hashlib
import io
import json
from pathlib import Path
from zipfile import ZipFile

import httpx
import pytest

from agentos.runtime import Adapter, ChatModel
from agentos.worker_plugins import WorkerPlugins, WorkerService

pytestmark = pytest.mark.usefixtures("demo_tools")


FILENAME = "agentos_timezone-1.0.0-py3-none-any.whl"
ARGS = {
    "time": "2026-01-12 09:00",
    "source_zone": "Asia/Shanghai",
    "target_zone": "America/New_York",
}


def wheel(entry="convert_timezone = agentos_timezone:tool", extra="", name="agentos-timezone"):
    package = Path(__file__).resolve().parents[1] / "examples/timezone_tool/src/agentos_timezone"
    info = name.replace("-", "_") + "-1.0.0.dist-info"
    files = {
        "agentos_timezone/__init__.py": (package / "__init__.py").read_text() + extra,
        f"{info}/WHEEL": "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        f"{info}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0.0\n",
        f"{info}/entry_points.txt": f"[agentos.tools]\n{entry}\n",
    }
    record = f"{info}/RECORD"
    files[record] = "".join(f"{name},,\n" for name in [*files, record])
    buf = io.BytesIO()
    with ZipFile(buf, "w") as archive:
        for path, data in files.items():
            archive.writestr(path, data)
    return buf.getvalue()


async def test_real_wheel_schema_dispatch_and_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("PIP_NO_INDEX", "1")
    registry = WorkerPlugins(tmp_path)
    data = wheel()
    digest = hashlib.sha256(data).hexdigest()
    definitions = await registry.load(digest, FILENAME, data)
    schema = definitions[0]["parameters"]
    assert definitions[0]["id"] == "convert_timezone" and set(schema["required"]) == set(ARGS)
    assert await WorkerPlugins(tmp_path).load(digest, FILENAME, data) == definitions

    def model(request):
        functions = [v["function"] for v in json.loads(request.content)["tools"]]
        assert [f["name"] for f in functions] == ["convert_timezone", "ask_user"]
        assert functions[0]["parameters"] == schema
        call = {
            "id": "timezone-1",
            "function": {"name": "convert_timezone", "arguments": json.dumps(ARGS)},
        }
        return httpx.Response(200, json={"choices": [{"message": {"tool_calls": [call]}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as http:
        reply = await ChatModel(http, registry.definitions).decide(
            "test", "", [], ["convert_timezone"]
        )
        assert reply.requests[0]["arguments"] == ARGS
        result = await Adapter(http, registry).call(reply.action["name"], reply.action["arguments"])
    assert result == {"local_time": "2026-01-11 20:00", "timezone": "America/New_York"}


@pytest.mark.parametrize(
    ("entry", "reason"),
    [
        ("weather = agentos_timezone:tool", "weather"),
        ("broken = agentos_timezone:missing", "broken"),
    ],
)
async def test_failed_package_does_not_register_any_tool(tmp_path, monkeypatch, entry, reason):
    monkeypatch.setenv("PIP_NO_INDEX", "1")
    registry = WorkerPlugins(tmp_path)
    data = wheel("clock = agentos_timezone:tool\n" + entry)
    with pytest.raises(ValueError, match=reason):
        await registry.load(hashlib.sha256(data).hexdigest(), FILENAME, data)
    assert not registry.definitions


async def test_arbitrary_json_result_is_preserved(tmp_path, monkeypatch):
    monkeypatch.setenv("PIP_NO_INDEX", "1")
    data = wheel(extra='\nasync def values(args):\n    return [1, 2]\ntool["call"] = values\n')
    plugins = WorkerPlugins(tmp_path)
    await plugins.load(hashlib.sha256(data).hexdigest(), FILENAME, data)
    assert await plugins.call("convert_timezone", ARGS) == [1, 2]


async def test_service_reports_only_verified_artifact(tmp_path):
    requests = []
    digest = "f" * 64

    def handle(req):
        assert req.headers["Authorization"] == "Bearer test-secret"
        requests.append(
            (req.url.path, json.loads(req.content) if req.content else dict(req.url.params))
        )
        if req.method == "GET":
            return httpx.Response(200, content=b"corrupt")
        return httpx.Response(200, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
        service = WorkerService(http, WorkerPlugins(tmp_path), "http://api", "one", "test-secret")
        await service.install({"filename": FILENAME, "digest": digest, "attempt": 1})
    assert requests[0] == (f"/api/worker/one/wheels/{digest}", {"instance_id": service.instance})
    report = requests[1][1]
    assert requests[1][0] == "/api/worker/one/report"
    assert report["instance_id"] == service.instance and report["digest"] == digest
    assert "digest" in report["error"] and not report["tools"]


@pytest.mark.parametrize("accepted", [True, False])
async def test_lost_report_response_reconciles_same_attempt(tmp_path, monkeypatch, accepted):
    artifact = b"wheel"
    digest = hashlib.sha256(artifact).hexdigest()
    definitions = [{"id": "demo"}]
    monkeypatch.setattr("agentos.worker_plugins.install_and_inspect", lambda *_: definitions)
    registry = WorkerPlugins(tmp_path)
    reports = []

    def handle(request):
        if request.method == "GET":
            return httpx.Response(200, content=artifact)
        reports.append(json.loads(request.content))
        # The API can publish as soon as it receives this report.
        assert registry.locations["demo"][0] == digest
        if len(reports) == 1:
            raise httpx.ReadError("response lost", request=request)
        return httpx.Response(200, json={"accepted": accepted})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
        worker = WorkerService(http, registry, "http://test", "a", "one")
        await worker.install({"filename": FILENAME, "digest": digest, "attempt": 3})
    assert len(reports) == 2 and reports[0] == reports[1]
    assert reports[0]["attempt"] == 3
    assert ("demo" in registry.locations) == accepted
    assert ("demo" in registry.definitions) == accepted


async def test_rejected_competing_wheel_does_not_block_original_retry(tmp_path, monkeypatch):
    from agentos.api import create_app
    from agentos.rollouts import Rollouts
    from agentos.store import Settings, Store

    monkeypatch.setenv("PIP_NO_INDEX", "1")
    monkeypatch.setenv("AGENTOS_WORKER_TOKENS", json.dumps({"a": "one", "b": "two"}))
    store = Store(Settings(tmp_path / "workspace.db", password="test"))
    store.initialize()
    fleet = Rollouts(store)
    api = httpx.ASGITransport(app=create_app(store))
    original = wheel()
    digest = hashlib.sha256(original).hexdigest()
    download_failed = False
    reports = []

    async def transport(request):
        nonlocal download_failed
        if request.url.path == f"/api/worker/b/wheels/{digest}" and not download_failed:
            download_failed = True
            return httpx.Response(503)
        response = await api.handle_async_request(request)
        if request.url.path == "/api/worker/b/report":
            reports.append(json.loads(request.content))
        return response

    async def install_next(worker):
        assignments = (await worker.post("heartbeat"))["releases"]
        await worker.install(assignments[0])

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        a = WorkerService(http, WorkerPlugins(tmp_path / "a"), "http://test", "a", "one")
        b = WorkerService(http, WorkerPlugins(tmp_path / "b"), "http://test", "b", "two")
        await a.post("register")
        await b.post("register")
        fleet.upload("agentos-timezone", "1.0.0", FILENAME, original)
        await install_next(a)
        await install_next(b)
        assert fleet.list()[0]["ready"] == 1
        other = wheel(
            extra='\nasync def other(args): return "other"\ntool["call"] = other\n',
            name="other-clock",
        )
        fleet.upload("other-clock", "1.0.0", "other_clock-1.0.0-py3-none-any.whl", other)
        await install_next(b)
        assert fleet.list()[0]["workers"][1]["status"] == "failed"
        assert "convert_timezone" not in b.plugins.definitions
        fleet.retry(digest, "b")
        await install_next(b)
        accepted = next(item for item in fleet.list() if item["digest"] == digest)
        assert (accepted["state"], accepted["ready"], accepted["total"]) == ("published", 2, 2)
        assert reports[-1]["attempt"] == reports[0]["attempt"] + 1
        assert (await b.plugins.call("convert_timezone", ARGS))["local_time"] == "2026-01-11 20:00"
        await install_next(a)
        assert (await a.plugins.call("convert_timezone", ARGS))["local_time"] == "2026-01-11 20:00"


async def test_invalid_async_signature_is_not_published(tmp_path, monkeypatch):
    from agentos.api import create_app
    from agentos.rollouts import Rollouts
    from agentos.store import Settings, Store

    monkeypatch.setenv("PIP_NO_INDEX", "1")
    monkeypatch.setenv("AGENTOS_WORKER_TOKENS", '{"a":"one"}')
    store = Store(Settings(tmp_path / "workspace.db", password="test"))
    store.initialize()
    fleet = Rollouts(store)
    data = wheel(extra='\nasync def wrong(): return "wrong"\ntool["call"] = wrong\n')
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(store))) as http:
        worker = WorkerService(http, WorkerPlugins(tmp_path / "a"), "http://test", "a", "one")
        await worker.post("register")
        fleet.upload("agentos-timezone", "1.0.0", FILENAME, data)
        (assignment,) = (await worker.post("heartbeat"))["releases"]
        await worker.install(assignment)
    (release,) = fleet.list()
    (member,) = release["workers"]
    assert member["status"] == "failed" and "convert_timezone" in member["error"]
    assert not fleet.catalog() and not worker.plugins.definitions


async def test_agent_version_controls_real_plugin_receipts(tmp_path, monkeypatch):
    from agentos.rollouts import Rollouts
    from agentos.runtime import Worker
    from agentos.store import Settings, Store

    monkeypatch.setenv("PIP_NO_INDEX", "1")
    store = Store(Settings(tmp_path / "workspace.db", password="test"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    config = {
        "name": "Assistant",
        "instructions": "Help with time.",
        "model": "",
        "tools": ["weather"],
    }
    agent = store.save_agent(owner, config)
    old = store.enqueue(owner, "Weather please", "first", agent=agent["id"])
    store.finish(store.claim(), "waiting", "Which city?")
    rollouts = Rollouts(store)
    identity = ("worker-a", "instance-a")
    rollouts.register(*identity)
    data = wheel()
    release = rollouts.upload("agentos-timezone", "1.0.0", FILENAME, data)
    plugins = WorkerPlugins(tmp_path / "plugins")
    definitions = await plugins.load(release["digest"], FILENAME, data)
    rollouts.report(*identity, release["digest"], definitions, None)
    store.save_agent(owner, config | {"tools": ["convert_timezone"]}, agent["id"])
    thread = store.enqueue(owner, "Convert between time zones", "new", agent=agent["id"])
    store.enqueue(
        owner,
        "Use the converter here too",
        "resume",
        thread=old["thread_id"],
        question=store.thread(owner, old["thread_id"])["question_id"],
    )

    declared = []

    def model(request):
        req = json.loads(request.content)
        declared.append([f["function"]["name"] for f in req["tools"]])
        if req["messages"][-1]["role"] == "tool":
            tool_json = req["messages"][-1]["content"].split("\n\n[Remaining budget:", 1)[0]
            message = {"content": json.loads(tool_json)["local_time"]}
        else:
            message = {
                "tool_calls": [
                    {
                        "id": "call-x",
                        "function": {"name": "convert_timezone", "arguments": json.dumps(ARGS)},
                    }
                ]
            }
        return httpx.Response(200, json={"choices": [{"message": message}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as http:
        worker = Worker(store, ChatModel(http, plugins.definitions), Adapter(http, plugins).call)
        assert await worker.once(identity)
        assert await worker.once(identity)
    receipt = store.thread(owner, thread["thread_id"])
    assert (
        receipt["status"] == "completed" and receipt["messages"][-1]["text"] == "2026-01-11 20:00"
    )
    assert receipt["usage"]["tool_calls"] == 1
    (call,) = receipt["calls"]
    assert (call["name"], call["args"], call["result"]["local_time"]) == (
        "convert_timezone",
        ARGS,
        "2026-01-11 20:00",
    )
    filesystem = {"ls", "read_file", "write_file", "edit_file", "delete", "glob", "grep"}
    assert set(declared[-1]) == filesystem | {
        "task",
        "weather",
        "ask_user",
        "track_pull_request",
        "write_todos",
    }
    assert not store.thread(owner, old["thread_id"])["calls"]


async def test_slow_install_continues_heartbeats_and_drains(tmp_path, monkeypatch):
    import asyncio

    stop = asyncio.Event()
    installing = asyncio.Event()
    keepalive = asyncio.Event()
    drained = asyncio.Event()

    async def install_release(self, release):
        installing.set()
        await keepalive.wait()

    def handle(request):
        action = request.url.path.rsplit("/", 1)[-1]
        if action == "register":
            return httpx.Response(200, json={"eligible": False, "releases": [{"digest": "test"}]})
        if action == "heartbeat":
            assert installing.is_set()
            keepalive.set()
            stop.set()
        if action == "drain":
            drained.set()
        return httpx.Response(200, json={"eligible": False, "releases": []})

    monkeypatch.setattr(WorkerService, "install", install_release)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
        service = WorkerService(http, WorkerPlugins(tmp_path), "http://api", "worker", "secret")
        await asyncio.wait_for(service.serve(stop), 5)
    assert keepalive.is_set() and drained.is_set() and not service.eligible
