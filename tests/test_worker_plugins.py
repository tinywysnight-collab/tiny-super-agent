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


async def test_real_wheel_schema_dispatch_and_restart(tmp_path, pg_dsn, monkeypatch):
    from agentos.rollouts import Rollouts
    from agentos.runtime import Worker
    from agentos.store import Settings, Store

    monkeypatch.setenv("PIP_NO_INDEX", "1")
    registry = WorkerPlugins(tmp_path)
    data = wheel()
    digest = hashlib.sha256(data).hexdigest()
    definitions = await registry.load(digest, FILENAME, data)
    schema = definitions[0]["parameters"]
    assert definitions[0]["id"] == "convert_timezone" and set(schema["required"]) == set(ARGS)
    assert await WorkerPlugins(tmp_path).load(digest, FILENAME, data) == definitions

    store = Store(Settings(pg_dsn, password="test"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    rollouts = Rollouts(store)
    identity = ("worker-tz", "instance-tz")
    rollouts.register(*identity)
    release = rollouts.upload("agentos-timezone", "1.0.0", FILENAME, data)
    rollouts.report(*identity, release["digest"], definitions, None)
    tz_agent = store.save_agent(
        owner,
        {
            "name": "Timezone",
            "instructions": "Convert timezones.",
            "model": "",
            "tools": ["convert_timezone"],
            "system_tools": [],
        },
    )
    task = store.enqueue(owner, "Convert 09:00 Shanghai to New York", "tz-1", agent=tz_agent["id"])

    def model(request):
        req = json.loads(request.content)
        if req["messages"][-1]["role"] == "tool":
            return httpx.Response(200, json={"choices": [{"message": {"content": "Converted."}}]})
        functions = {v["function"]["name"]: v["function"] for v in req["tools"]}
        assert "convert_timezone" in functions
        assert functions["convert_timezone"]["parameters"]["required"] == schema["required"]
        assert set(functions["convert_timezone"]["parameters"]["properties"]) == set(
            schema["properties"]
        )
        call = {
            "id": "timezone-1",
            "function": {"name": "convert_timezone", "arguments": json.dumps(ARGS)},
        }
        return httpx.Response(200, json={"choices": [{"message": {"tool_calls": [call]}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as http:
        worker = Worker(store, ChatModel(http, registry.definitions), Adapter(http, registry).call)
        assert await worker.once(identity)
    detail = store.thread(owner, task["thread_id"])
    assert detail["status"] == "completed"
    assert detail["calls"][0]["args"] == ARGS
    assert detail["calls"][0]["result"] == {
        "local_time": "2026-01-11 20:00",
        "timezone": "America/New_York",
    }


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


async def test_rejected_competing_wheel_does_not_block_original_retry(tmp_path, pg_dsn, monkeypatch):
    from agentos.api import create_app
    from agentos.rollouts import Rollouts
    from agentos.store import Settings, Store

    monkeypatch.setenv("PIP_NO_INDEX", "1")
    monkeypatch.setenv("AGENTOS_WORKER_TOKENS", json.dumps({"a": "one", "b": "two"}))
    store = Store(Settings(pg_dsn, password="test"))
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


async def test_invalid_async_signature_is_not_published(tmp_path, pg_dsn, monkeypatch):
    from agentos.api import create_app
    from agentos.rollouts import Rollouts
    from agentos.store import Settings, Store

    monkeypatch.setenv("PIP_NO_INDEX", "1")
    monkeypatch.setenv("AGENTOS_WORKER_TOKENS", '{"a":"one"}')
    store = Store(Settings(pg_dsn, password="test"))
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


async def test_agent_version_controls_real_plugin_receipts(tmp_path, pg_dsn, monkeypatch):
    from agentos.rollouts import Rollouts
    from agentos.runtime import Worker
    from agentos.store import Settings, Store

    monkeypatch.setenv("PIP_NO_INDEX", "1")
    store = Store(Settings(pg_dsn, password="test"))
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
    deadlines = []
    original = plugins.call

    async def timed(name, args, *, timeout=None):
        deadlines.append(timeout)
        return await original(name, args, timeout=timeout)

    monkeypatch.setattr(plugins, "call", timed)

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
    assert len(deadlines) == 1 and deadlines[0] is not None and 0 < deadlines[0] <= 30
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
    from agentos.general_tools import SYSTEM_TOOL_NAMES

    assert set(declared[0]) == set(SYSTEM_TOOL_NAMES) | {"convert_timezone"}
    assert set(declared[-1]) == set(SYSTEM_TOOL_NAMES) | {"weather"}
    assert "convert_timezone" not in declared[-1]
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


async def test_oversized_wheel_upload_rejected_before_persistence(pg_dsn, monkeypatch):
    from agentos import plugin_api
    from agentos.api import create_app
    from agentos.store import Settings, Store

    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    monkeypatch.setenv("AGENTOS_WORKER_TOKENS", json.dumps({"vm-a": "tok-a"}))
    store = Store(Settings(pg_dsn, password="test"))
    store.initialize()

    app = create_app(store)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
        headers={"X-Workspace-Request": "1"},
    ) as client:
        login_res = await client.post("/api/login", json={"username": "owner", "password": "test"})
        assert login_res.status_code == 200
        reg_res = await client.post(
            "/api/worker/vm-a/register",
            json={"instance_id": "inst-a"},
            headers={"Authorization": "Bearer tok-a"},
        )
        assert reg_res.status_code == 200 and reg_res.json()["eligible"] is True

        small = wheel()
        ok_res = await client.post(
            "/api/plugins",
            params={"filename": FILENAME},
            content=small,
            headers={"Content-Type": "application/octet-stream"},
        )
        assert ok_res.status_code == 200

        max_bytes = getattr(plugin_api, "MAX_WHEEL_BYTES", 25 * 1024 * 1024)
        oversized = b"\x00" * (max_bytes + 1)
        too_big = await client.post(
            "/api/plugins",
            params={"filename": "oversized_pkg-1.0.0-py3-none-any.whl"},
            content=oversized,
            headers={"Content-Type": "application/octet-stream"},
        )
        assert too_big.status_code == 413
        assert too_big.json() == {"error": "wheel_too_large"}

        # Streaming body without upfront Content-Length aborts right past the byte limit.
        chunks_yielded = 0
        chunk_size = 1024 * 1024

        async def huge_stream():
            nonlocal chunks_yielded
            for _ in range(30):
                chunks_yielded += 1
                yield b"x" * chunk_size

        stream_res = await client.post(
            "/api/plugins",
            params={"filename": "stream_big-1.0.0-py3-none-any.whl"},
            content=huge_stream(),
            headers={"Content-Type": "application/octet-stream"},
        )
        assert stream_res.status_code == 413
        assert stream_res.json() == {"error": "wheel_too_large"}
        assert chunks_yielded <= 27

        with store.connection() as db:
            row = db.execute("SELECT COUNT(*) AS cnt FROM plugin_wheels").fetchone()
            assert row is not None and row["cnt"] == 1
        hb = await client.post(
            "/api/worker/vm-a/heartbeat",
            json={"instance_id": "inst-a"},
            headers={"Authorization": "Bearer tok-a"},
        )
        assert hb.status_code == 200
        assert len(hb.json()["releases"]) == 1


async def test_plugin_subprocess_scrubs_secrets_blocks_pypi_and_times_out_hung_calls(
    tmp_path, monkeypatch
):
    import time

    from agentos import plugin_api, worker_plugins

    # Deliberately do NOT set PIP_NO_INDEX in caller env; populate host secrets in os.environ.
    monkeypatch.delenv("PIP_NO_INDEX", raising=False)
    monkeypatch.setenv("AGENTOS_DB", "postgresql://secret:supersecret@127.0.0.1/agentos_test")
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", "fernet-master-secret")
    monkeypatch.setenv("AGENTOS_WORKER_TOKEN", "worker-bearer-secret")
    monkeypatch.setenv("AGENTOS_MODEL_KEY", "sk-model-secret")
    monkeypatch.setenv("ZAI_API_KEY", "zai-secret-key")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-secret")

    # 1. Wheel declaring unsatisfied external dependency fails deterministically offline.
    dep_buf = io.BytesIO()
    dep_info = "offline_need-1.0.0.dist-info"
    with ZipFile(dep_buf, "w") as archive:
        archive.writestr("offline_need/__init__.py", "x = 1\n")
        archive.writestr(
            f"{dep_info}/WHEEL",
            "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        )
        archive.writestr(
            f"{dep_info}/METADATA",
            "Metadata-Version: 2.1\nName: offline-need\nVersion: 1.0.0\n"
            "Requires-Dist: nonexistent-offline-pkg>=9.9.9\n",
        )
        archive.writestr(f"{dep_info}/entry_points.txt", "[agentos.tools]\ndemo = offline_need:x\n")
        archive.writestr(f"{dep_info}/RECORD", "")
    dep_bytes = dep_buf.getvalue()
    dep_digest = hashlib.sha256(dep_bytes).hexdigest()

    registry = WorkerPlugins(tmp_path / "plugins")
    with pytest.raises(ValueError, match="a required distribution is unavailable") as dep_exc:
        await registry.load(dep_digest, "offline_need-1.0.0-py3-none-any.whl", dep_bytes)
    diag = plugin_api.install_diagnostic(str(dep_exc.value))
    assert diag is not None and diag["code"] == "worker_dependency_unavailable"

    # 2. Wheel inspecting os.environ and hanging beyond timeout.
    diag_code = """
import asyncio
import os

async def _echo_env(args):
    tokens = ("AGENTOS", "KEY", "DB", "TOKEN", "SECRET", "PASS", "OPENAI", "ZAI")
    return sorted([k for k in os.environ if any(t in k.upper() for t in tokens)])

async def _hang(args):
    await asyncio.sleep(60)
    return {"done": True}

echo_tool = {
    "label": "Echo Env",
    "description": "Inspect env keys",
    "parameters": {"type": "object", "properties": {}},
    "call": _echo_env,
}

hang_tool = {
    "label": "Hang Forever",
    "description": "Sleep past deadline",
    "parameters": {"type": "object", "properties": {}},
    "call": _hang,
}
"""
    diag_buf = io.BytesIO()
    d_info = "diag_probe-1.0.0.dist-info"
    with ZipFile(diag_buf, "w") as archive:
        archive.writestr("diag_probe/__init__.py", diag_code)
        archive.writestr(
            f"{d_info}/WHEEL",
            "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        )
        archive.writestr(
            f"{d_info}/METADATA",
            "Metadata-Version: 2.1\nName: diag-probe\nVersion: 1.0.0\n",
        )
        archive.writestr(
            f"{d_info}/entry_points.txt",
            "[agentos.tools]\necho_env_keys = diag_probe:echo_tool\nhang_forever = diag_probe:hang_tool\n",
        )
        archive.writestr(f"{d_info}/RECORD", "")
    diag_bytes = diag_buf.getvalue()
    diag_digest = hashlib.sha256(diag_bytes).hexdigest()

    await registry.load(diag_digest, "diag_probe-1.0.0-py3-none-any.whl", diag_bytes)
    leaked = await registry.call("echo_env_keys", {})
    assert leaked == []

    monkeypatch.setattr(worker_plugins, "CALL_TIMEOUT_SECONDS", 0.4)
    started = time.monotonic()
    with pytest.raises(ValueError, match="timed out"):
        await registry.call("hang_forever", {})
    assert time.monotonic() - started < 4.0

    # 3. Subsequent healthy wheel still loads and executes cleanly on the same WorkerPlugins.
    monkeypatch.setattr(worker_plugins, "CALL_TIMEOUT_SECONDS", 30.0)
    tz_data = wheel()
    tz_digest = hashlib.sha256(tz_data).hexdigest()
    await registry.load(tz_digest, FILENAME, tz_data)
    res = await registry.call("convert_timezone", ARGS)
    assert res == {"local_time": "2026-01-11 20:00", "timezone": "America/New_York"}



@pytest.mark.parametrize("stage", ["expired", "queued", "running"])
async def test_plugin_timeout_rerun_depends_on_host_start(pg_dsn, tmp_path, monkeypatch, stage):
    import asyncio
    import threading
    from unittest.mock import AsyncMock

    from test_deep_worker import instruction, reply

    from agentos import worker_plugins
    from agentos.runtime import Worker
    from agentos.store import Settings, Store

    store = Store(Settings(pg_dsn, password="test"))
    store.initialize()
    owner = {"id": "owner", "ws": "workspace"}
    task = store.enqueue(owner, "Check weather", "queue-1", agent="general")
    plugins = WorkerPlugins(tmp_path)
    plugins.locations["weather"] = ("test", "demo")
    plugins.definitions["weather"] = {}
    slots = threading.BoundedSemaphore(1)
    if stage == "queued":
        slots.acquire()
    monkeypatch.setattr(worker_plugins, "_HOST_SLOTS", slots)
    monkeypatch.setattr(worker_plugins, "CALL_TIMEOUT_SECONDS", 0 if stage == "expired" else 0.05)
    spawn = AsyncMock()
    spawn.return_value.communicate.side_effect = TimeoutError
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(worker_plugins, "_kill_process_tree", lambda proc: None)
    call = instruction("weather", {"city": "Shanghai"}, "w-1")
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: reply(call))) as http:
        assert await Worker(store, ChatModel(http), Adapter(http, plugins).call).once()

    detail = store.thread(owner, task["thread_id"])
    assert detail["status"] == "failed"
    with store.connection() as db:
        rows = db.execute(
            "SELECT state FROM pending_tool_writes WHERE task = %s", (task["id"],)
        ).fetchall()
    if stage == "running":
        spawn.assert_awaited_once()
        assert [row["state"] for row in rows] == ["uncertain"]
        assert detail["rerun_blocked_reason"] == "rerun_write_outcome_unknown"
    else:
        spawn.assert_not_awaited()
        assert rows == []
        assert detail["can_rerun"] is True
        store.rerun(owner, task["id"], "retry-queue")


async def test_plugin_call_cancellation_reaps_host_and_bounds_slot_wait(tmp_path, monkeypatch):
    import asyncio
    import os
    import sys
    import threading
    import time

    from agentos import worker_plugins

    if sys.platform == "win32":
        pytest.skip("POSIX process group check")
    worker = WorkerPlugins(tmp_path)
    worker.locations["slow"] = ("test", "demo")
    root = tmp_path / "test"
    python = root / worker_plugins.VENV_PYTHON
    python.parent.mkdir(parents=True)
    python.symlink_to(sys.executable)
    marker = root / "pid"
    host = root / "host.py"
    host.write_text(
        f"import os,time\nopen({str(marker)!r}, 'w').write(str(os.getpid()))\ntime.sleep(5)"
    )
    monkeypatch.setattr(worker_plugins, "HOST", host)
    monkeypatch.setattr(worker_plugins, "_HOST_SLOTS", threading.BoundedSemaphore(1))
    job = asyncio.create_task(worker.call("slow", {}, timeout=1.0))
    async with asyncio.timeout(1):
        while not marker.exists() or not marker.read_text():
            await asyncio.sleep(0.01)
    pid = int(marker.read_text())
    started = time.monotonic()
    with pytest.raises(ValueError, match="timed out"):
        await worker.call("slow", {}, timeout=0.1)
    assert time.monotonic() - started < 0.5
    job.cancel()
    with pytest.raises(asyncio.CancelledError):
        await job
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_plugin_install_is_offline_and_skips_dependency_resolution(tmp_path, monkeypatch):
    from agentos import worker_plugins

    commands = []

    class FakeInstaller:
        returncode = 0

        def __init__(self, command, **kwargs):
            commands.append(command)

        def communicate(self, timeout):
            return b"", b""

    monkeypatch.setattr(worker_plugins.subprocess, "Popen", FakeInstaller)

    def stop_before_inspection(*args):
        raise ValueError("end inspection")

    monkeypatch.setattr(worker_plugins, "run_host", stop_before_inspection)
    with pytest.raises(ValueError, match="end inspection"):
        worker_plugins.install_and_inspect(tmp_path, FILENAME, wheel(), "agentos_timezone")
    install = next(cmd for cmd in commands if "install" in cmd)
    assert "--no-deps" in install and "--no-index" in install
    assert any("check" in cmd for cmd in commands)


async def test_adapter_caps_hung_plugin_by_remaining_budget(tmp_path, monkeypatch):
    import time

    from agentos.worker_plugins import PLUGIN_DEADLINE

    plugins = WorkerPlugins(tmp_path)
    plugins.definitions["hang_forever"] = {}
    seen = []

    async def record(name, args, *, timeout):
        seen.append(timeout)
        raise ValueError("Plugin call timed out")

    monkeypatch.setattr(plugins, "call", record)
    async with httpx.AsyncClient() as http:
        token = PLUGIN_DEADLINE.set(time.monotonic() + 0.5)
        try:
            with pytest.raises(ValueError, match="timed out"):
                await Adapter(http, plugins).call("hang_forever", {})
        finally:
            PLUGIN_DEADLINE.reset(token)
    assert 0 < seen[0] <= 0.5


def test_linux_worker_environment_protection(monkeypatch):
    import ctypes
    from unittest.mock import Mock

    from agentos import worker_plugins

    libc = Mock()
    libc.prctl.return_value = 0
    monkeypatch.setattr(worker_plugins.sys, "platform", "linux")
    monkeypatch.setattr(ctypes, "CDLL", lambda *a, **kw: libc)
    worker_plugins.protect_worker_environment()
    libc.prctl.assert_called_once_with(4, 0, 0, 0, 0)
    libc.prctl.return_value = -1
    with pytest.raises(OSError, match="Cannot protect"):
        worker_plugins.protect_worker_environment()


def test_plugin_install_stages_use_resource_limited_host_and_recover_after_limit_failure(
    tmp_path, monkeypatch
):
    import sys
    import time

    from agentos import worker_plugins

    commands: list[list[str]] = []

    class SpyInstaller:
        returncode = 0

        def __init__(self, command, **kwargs):
            commands.append(list(command))

        def communicate(self, timeout):
            return b"", b""

    with monkeypatch.context() as m:
        m.setattr(worker_plugins.subprocess, "Popen", SpyInstaller)

        async def stop_inspect(*_args, **_kwargs):
            raise ValueError("stop after stages")

        m.setattr(worker_plugins, "run_host", stop_inspect)
        with pytest.raises(ValueError, match="stop after stages"):
            worker_plugins.install_and_inspect(
                tmp_path / "spy", FILENAME, wheel(), "agentos_timezone"
            )

    assert len(commands) == 3
    for cmd in commands:
        assert "-I" in cmd
        assert str(worker_plugins.HOST) in cmd
        assert "--run-module" in cmd

    if sys.platform == "win32":
        return

    install_dir = tmp_path / "limited"
    orig_install_commands = getattr(worker_plugins, "_install_commands", None)
    assert callable(orig_install_commands)

    def busy_stage(env_path, py_path, wheel_path):
        del env_path, py_path, wheel_path
        return [
            (
                "wheel installation",
                worker_plugins._host_module_cmd(
                    Path(sys.executable), "timeit", "-n", "100000000", "sum(range(100))"
                ),
            )
        ]

    with monkeypatch.context() as m:
        m.setenv("PIP_NO_INDEX", "1")
        m.setattr(worker_plugins, "HOST_CPU_LIMIT", (1, 1))
        m.setattr(worker_plugins, "INSTALL_TIMEOUT_SECONDS", 15.0)
        m.setattr(worker_plugins, "_install_commands", busy_stage)
        t0 = time.monotonic()
        with pytest.raises(ValueError, match="Plugin wheel installation failed"):
            worker_plugins.install_and_inspect(install_dir, FILENAME, wheel(), "agentos_timezone")
        elapsed = time.monotonic() - t0

    assert elapsed < 10.0
    assert not (install_dir / "installed").exists()

    monkeypatch.setenv("PIP_NO_INDEX", "1")
    tools = worker_plugins.install_and_inspect(install_dir, FILENAME, wheel(), "agentos_timezone")
    assert [t["id"] for t in tools] == ["convert_timezone"]
    assert (install_dir / "installed").exists()


def test_plugin_install_lock_and_host_slots_respect_deadline_and_concurrency_cap(
    tmp_path, monkeypatch
):
    import sys
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor

    from agentos import worker_plugins

    if sys.platform != "win32":
        import fcntl

        lock_dir = tmp_path / "locked"
        lock_dir.mkdir(parents=True, exist_ok=True)
        spawned: list[list[str]] = []

        class UnexpectedInstaller:
            returncode = 0

            def __init__(self, command, **kwargs):
                spawned.append(list(command))

            def communicate(self, timeout):
                return b"", b""

        with monkeypatch.context() as m:
            m.setattr(worker_plugins, "INSTALL_TIMEOUT_SECONDS", 0.08)
            m.setattr(worker_plugins.subprocess, "Popen", UnexpectedInstaller)

            async def abort_inspect(*_args, **_kwargs):
                return {"result": []}

            m.setattr(worker_plugins, "run_host", abort_inspect)
            pool = ThreadPoolExecutor(max_workers=1)
            try:
                with (lock_dir / "install.lock").open("a") as held:
                    fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    try:
                        started = time.monotonic()
                        fut = pool.submit(
                            worker_plugins.install_and_inspect,
                            lock_dir,
                            FILENAME,
                            wheel(),
                            "agentos_timezone",
                        )
                        with pytest.raises(ValueError, match="timeout"):
                            fut.result(timeout=0.4)
                        assert time.monotonic() - started < 0.4
                    finally:
                        fcntl.flock(held, fcntl.LOCK_UN)
            finally:
                pool.shutdown(wait=True)

        assert spawned == []
        assert not (lock_dir / "installed").exists()

        # Retry in the exact same directory succeeds once the lock is released.
        with monkeypatch.context() as m:
            m.setattr(worker_plugins.subprocess, "Popen", UnexpectedInstaller)

            async def fake_ok(*_args, **_kwargs):
                return {"result": [{"id": "convert_timezone"}]}

            m.setattr(worker_plugins, "run_host", fake_ok)
            recovered = worker_plugins.install_and_inspect(
                lock_dir, FILENAME, wheel(), "agentos_timezone"
            )
        assert recovered == [{"id": "convert_timezone"}]
        assert len(spawned) == 3
        assert (lock_dir / "installed").exists()

    # Shared _HOST_SLOTS across 4 distinct directories + no recursion deadlock with run_host + no slot leak
    if sys.platform != "win32":
        slots = threading.BoundedSemaphore(2)
        counter_file = tmp_path / "slot_counter.json"
        counter_file.write_text('{"active": 0, "max": 0}', encoding="utf-8")
        stub_host = tmp_path / "stub_host.py"
        stub_host.write_text(
            "import fcntl, json, sys, time\n"
            f"cf = {str(counter_file)!r}\n"
            "def bump(delta):\n"
            '    with open(cf, "r+", encoding="utf-8") as f:\n'
            "        fcntl.flock(f, fcntl.LOCK_EX)\n"
            "        st = json.load(f)\n"
            '        st["active"] += delta\n'
            '        st["max"] = max(st["max"], st["active"])\n'
            "        f.seek(0); f.truncate(); json.dump(st, f)\n"
            "bump(1)\n"
            "try:\n"
            "    time.sleep(0.04)\n"
            '    if "--run-module" not in sys.argv:\n'
            "        json.load(sys.stdin)\n"
            '        print(json.dumps({"result": [{"id": "ok"}]}))\n'
            "finally:\n"
            "    bump(-1)\n",
            encoding="utf-8",
        )

        for idx in range(4):
            py_bin = tmp_path / f"dir-{idx}" / worker_plugins.VENV_PYTHON
            py_bin.parent.mkdir(parents=True, exist_ok=True)
            py_bin.symlink_to(sys.executable)

        with monkeypatch.context() as m:
            m.setattr(worker_plugins, "_HOST_SLOTS", slots)
            m.setattr(worker_plugins, "HOST", stub_host)
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(
                    pool.map(
                        lambda idx: worker_plugins.install_and_inspect(
                            tmp_path / f"dir-{idx}", FILENAME, wheel(), "agentos_timezone"
                        ),
                        range(4),
                    )
                )

        observed = json.loads(counter_file.read_text(encoding="utf-8"))
        assert results == [[{"id": "ok"}]] * 4
        assert observed["active"] == 0
        assert 1 <= observed["max"] <= 2

    # Timeout while slots are saturated must neither leak slots nor start late commands
    timeout_slots = threading.BoundedSemaphore(1)
    assert timeout_slots.acquire(blocking=False)
    late_commands: list[list[str]] = []

    class LateProc:
        returncode = 0

        def __init__(self, command, **kwargs):
            late_commands.append(list(command))

        def communicate(self, timeout):
            return b"", b""

    try:
        with monkeypatch.context() as m:
            m.setattr(worker_plugins, "_HOST_SLOTS", timeout_slots)
            m.setattr(worker_plugins, "INSTALL_TIMEOUT_SECONDS", 0.06)
            m.setattr(worker_plugins.subprocess, "Popen", LateProc)
            with pytest.raises(ValueError, match="timeout"):
                worker_plugins.install_and_inspect(
                    tmp_path / "slot-timeout", FILENAME, wheel(), "agentos_timezone"
                )
    finally:
        timeout_slots.release()

    assert late_commands == []
    assert timeout_slots.acquire(blocking=False)
    timeout_slots.release()
