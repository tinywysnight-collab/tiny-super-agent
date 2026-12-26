"""The deployment boundary must fail closed before serving or claiming."""

import asyncio
import json
import shutil
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
import yaml
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from agentos.api import create_app
from agentos.db import extract_primary_schema
from agentos.main import main
from agentos.store import Settings, Store
from agentos.worker_plugins import WorkerPlugins, WorkerService


@pytest.fixture(autouse=True)
def _operator_imports(monkeypatch):
    # Operator helpers live outside the application wheel.
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))


def test_image_contract():
    docker = Path("Dockerfile").read_text()
    assert "uv sync --locked --no-dev" in docker
    assert 'ENTRYPOINT ["agentos"]' in docker
    assert "USER 10001" in docker and "COPY . " not in docker
    assert Path(".dockerignore").read_text().startswith("*\n")
    assert Path("scripts/build-release.sh").is_file()


def render(*flags, invalid=False):
    if not shutil.which("helm"):
        pytest.fail("Install Helm 3 (`helm` binary not found in PATH) for chart tests")
    result = subprocess.run(
        [
            "helm",
            "template",
            "agentos",
            "deploy/helm/agentos",
            "-n",
            "test-1",
            "-f",
            "deploy/minikube/render.yaml",
            *flags,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if invalid:
        assert result.returncode, flags
        return []
    assert not result.returncode, result.stderr
    return [obj for obj in yaml.safe_load_all(result.stdout) if obj]


def container(obj):
    return obj["spec"]["template"]["spec"]["containers"][0]


def test_chart_jobs_and_isolation():
    for flags, mode in [
        ([], "--require-ready"),
        (["--set", "bootstrap.enabled=true,bootstrap.existingSecret=seed"], "--bootstrap"),
        (
            ["--is-upgrade", "--set", "bootstrap.enabled=true,bootstrap.existingSecret=seed"],
            "--require-ready",
        ),
    ]:
        docs = render(*flags)
        pods = [d for d in docs if d["kind"] in ("Deployment", "Job")]
        assert {d["metadata"]["name"] for d in pods if d["kind"] == "Deployment"} == {
            "agentos-api",
            "agentos-worker",
        }
        assert [d["kind"] for d in docs].count("Service") == 1
        assert not any(d["kind"] in ("Namespace", "Secret", "Role") for d in docs)
        assert {tuple(container(d)["args"]) for d in pods if d["kind"] == "Job"} == {
            ("init", mode),
            ("init", "--check-only"),
        }
        for d in pods:
            c = container(d)
            assert ("AGENTOS_PASSWORD" in str(c)) == ("--bootstrap" in c["args"])
            assert not d["spec"]["template"]["spec"]["automountServiceAccountToken"]
            assert c["imagePullPolicy"] == "Never"
            assert c["securityContext"]["allowPrivilegeEscalation"] is False
            if c["args"][0] == "serve":
                assert "127.0.0.1,::1" in str(c)
    assert "10.1.2.3/32" in str(
        render(
            "--set",
            "ingress.enabled=true,ingress.host=test-1.agentos.test,ingress.tlsSecret=ingress,ingress.trustedProxyCIDRs[0]=10.1.2.3/32",
        )
    )
    for value in [
        "db.schema=public",
        "bootstrap.enabled=true",
        "ingress.enabled=true",
        "runtimeSecret=",
        "worker.replicas=-1",
        "managed.enabled=true",
        "env.AGENTOS_PASSWORD=bad",
    ]:
        render("--set", value, invalid=True)
    for host in ["*", "0.0.0.0/0", "::/0", "oops", "999.2.3.4"]:
        render(
            "--set",
            "ingress.enabled=true,ingress.host=a.test,ingress.tlsSecret=tls,ingress.trustedProxyCIDRs[0]="
            + host,
            invalid=True,
        )


def test_dev_worker_count():
    dev = ["-f", "deploy/values/dev.yaml"]
    deployments = [d for d in render(*dev) if d["kind"] == "Deployment"]
    assert {d["metadata"]["name"]: d["spec"]["replicas"] for d in deployments} == {
        "agentos-api": 1,
        "agentos-worker": 3,
    }
    managed = render("-f", "deploy/minikube/managed.yaml", *dev)
    workers = [
        d for d in managed if d["kind"] == "Deployment" and container(d)["name"] == "worker"
    ]
    assert len(workers) == 3
    assert all(d["spec"]["replicas"] == 1 for d in workers)
    assert len({d["metadata"]["name"] for d in workers}) == 3


def test_managed_chart():
    flags = ["-f", "deploy/minikube/managed.yaml"]
    pods = [d for d in render(*flags) if d["kind"] == "Deployment"]
    assert len(pods) == 3
    for d in pods:
        c = container(d)
        if c["args"][0] == "worker":
            assert "https://qa-gate.test-1.svc:5184" in str(c)
            assert "AGENTOS_WORKER_TOKENS" not in str(c)
            assert d["spec"]["strategy"]["type"] == "Recreate"
            assert d["spec"]["replicas"] == 1
        else:
            assert "AGENTOS_WORKER_TOKENS" in str(c)
            assert c["readinessProbe"]["httpGet"]["scheme"] == "HTTPS"
    for value in [
        "workers[1].id=qa-a",
        "workers[1].secret=qa-a",
        "apiServiceName=other.test-2.svc",
        "apiServiceName=127.0.0.1",
        "apiServiceName=*",
        "tlsSecret=",
        "apiUrl=http://bad",
    ]:
        render(*flags, "--set", "managed." + value, invalid=True)


@pytest.fixture
def deployment(monkeypatch, pg_dsn):
    for key, value in {
        "AGENTOS_DEPLOYMENT_MODE": "kubernetes",
        "AGENTOS_DB": pg_dsn,
        "AGENTOS_DB_SCHEMA": extract_primary_schema(pg_dsn),
        "AGENTOS_CREDENTIAL_KEY": Fernet.generate_key().decode(),
        "AGENTOS_USER": "owner",
        "AGENTOS_PASSWORD": "test-only",
    }.items():
        monkeypatch.setenv(key, value)
    return Store(Settings.environment())


def invoke(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["agentos", *args])
    main()


def test_deployment_init_modes(deployment, monkeypatch):
    store = deployment
    for flags in [(), ("--check-only",), ("--require-ready",), ("--bootstrap", "--check-only")]:
        with pytest.raises(SystemExit):
            invoke(monkeypatch, "init", *flags)
    with store.connection() as db:
        assert (
            db.execute("SELECT to_regclass('agentos_schema_version') AS name").fetchone()["name"]
            is None
        )
    invoke(monkeypatch, "init", "--bootstrap")
    monkeypatch.delenv("AGENTOS_PASSWORD")
    invoke(monkeypatch, "init", "--require-ready")
    invoke(monkeypatch, "init", "--check-only")
    store.login("owner", "test-only", None)
    with store.connection(True) as db:
        m = db.execute("SELECT * FROM agentos_schema_version").fetchone()
        assert (m["generation"], m["state"], m["origin"]) == (2, "ready", "bootstrap")
        db.execute("UPDATE agentos_schema_version SET generation=1")
    for flags in [("--check-only",), ("--require-ready",)]:
        with pytest.raises(SystemExit):
            invoke(monkeypatch, "init", *flags)
    with pytest.raises(RuntimeError):
        store.initialize()


@pytest.mark.parametrize(
    "key,value",
    [
        ("AGENTOS_DB", ""),
        ("AGENTOS_DB", None),
        ("AGENTOS_DB_SCHEMA", "public"),
        ("AGENTOS_DB_SCHEMA", "test_other"),
        ("AGENTOS_CREDENTIAL_KEY", "invalid"),
        ("AGENTOS_CREDENTIAL_KEY", ""),
        ("AGENTOS_PASSWORD", ""),
    ],
)
def test_invalid_config(deployment, monkeypatch, key, value, capsys):
    if value is None:
        monkeypatch.delenv(key)
    else:
        monkeypatch.setenv(key, value)

    def forbidden(*args, **kwargs):
        pytest.fail("Settings created before validation")

    monkeypatch.setattr(Settings, "environment", forbidden)
    with pytest.raises(SystemExit):
        invoke(monkeypatch, "init", "--bootstrap")
    error = capsys.readouterr().err
    assert key in error and "postgresql:" not in error and "test-only" not in error


def test_health_routes(pg_dsn):
    store = Store(Settings(pg_dsn, password="test-only"))
    store.initialize()
    with TestClient(create_app(store)) as client:
        for path in ("/health/live", "/health/ready"):
            response = client.get(path)
            assert response.status_code == 200 and response.json() == {"status": "ok"}


async def test_registration_recovers(tmp_path):
    calls = []
    stop = asyncio.Event()

    def reply(request):
        calls.append(request.url.path)
        if len(calls) == 1:
            return httpx.Response(503)
        stop.set()
        return httpx.Response(200, json={"eligible": True, "releases": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        worker = WorkerService(
            client, WorkerPlugins(tmp_path), "https://api.test-1.svc:5184", "qa", "fixture"
        )
        await asyncio.wait_for(worker.serve(stop), 5)
    assert calls[:2] == ["/api/worker/qa/register"] * 2


def test_historical_import_generation_admitted(deployment):
    from agentos.store import salted_password

    deployment.initialize_schema()
    with deployment.connection(True) as db:
        db.execute(
            """CREATE TABLE IF NOT EXISTS agentos_schema_version (
                   singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
                   generation integer NOT NULL, state text NOT NULL, origin text NOT NULL
               )"""
        )
        db.execute("DELETE FROM agentos_schema_version")
        db.execute("INSERT INTO agentos_schema_version VALUES (true, 2, 'initializing', 'import')")
    with pytest.raises(RuntimeError):
        deployment.initialize(bootstrap=True)
    with deployment.connection(True) as db:
        db.execute("INSERT INTO workspaces (id) VALUES ('workspace') ON CONFLICT DO NOTHING")
        db.execute(
            """INSERT INTO users (id, ws, username, password, locale)
               VALUES ('owner', 'workspace', 'imported', %s, 'en')""",
            (salted_password("fixture"),),
        )
        db.execute("UPDATE agentos_schema_version SET state = 'ready' WHERE origin = 'import'")
    deployment.initialize()
    with deployment.connection() as db:
        assert db.execute("SELECT state,origin FROM agentos_schema_version").fetchone() == {
            "state": "ready",
            "origin": "import",
        }
        assert db.execute("SELECT username FROM users").fetchall() == [{"username": "imported"}]


async def test_readiness_bounds_and_worker_state(tmp_path):
    import threading

    from agentos.health import Readiness, probe_status

    busy = threading.Event()
    calls = []

    def check():
        calls.append(1)
        busy.wait(2)

    ready = Readiness(check, timeout=0.03)
    try:
        assert not await ready.check()
        assert not await ready.check()
        assert len(calls) == 1
    finally:
        busy.set()
    await asyncio.sleep(0.05)
    assert await ready.check()
    target = tmp_path / "status"
    assert not probe_status(target, "live")
    target.write_text('{"tick":0,"ready":true,"process":"old"}')
    assert not probe_status(target, "ready")


async def test_first_heartbeat_survives_transient(monkeypatch):
    from unittest.mock import Mock

    import psycopg

    from agentos.runtime import WorkerHeartbeatDaemon

    store = Mock()
    store.upsert_worker_heartbeat.side_effect = [psycopg.OperationalError(), None, None]
    daemon = WorkerHeartbeatDaemon(store, interval_seconds=0.05)
    stop = asyncio.Event()
    asyncio.get_running_loop().call_later(0.09, stop.set)
    await daemon.serve(stop)
    assert store.upsert_worker_heartbeat.call_count >= 2


async def test_worker_distribution_retries_same_attempt(tmp_path, monkeypatch):
    import hashlib

    monkeypatch.setenv("AGENTOS_DEPLOYMENT_MODE", "kubernetes")
    content = b"trial"
    digest = hashlib.sha256(content).hexdigest()
    events = []

    def respond(request):
        events.append(request.method)
        if events.count(request.method) == 1:
            return httpx.Response(503)
        if request.method == "GET":
            return httpx.Response(200, content=content)
        return httpx.Response(200, json={"accepted": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        from unittest.mock import AsyncMock

        registry = WorkerPlugins(tmp_path)
        registry.load = AsyncMock(return_value=[{"id": "trial"}])
        service = WorkerService(client, registry, "https://api.test-1.svc:5184", "qa", "fixture")
        await service.install({"attempt": 1, "digest": digest, "filename": "trial.whl"})
        assert events == ["GET", "GET", "POST", "POST"]
        registry.load.assert_awaited_once()


def test_database_name_guard(deployment, monkeypatch):
    from agentos.deployment import validate

    monkeypatch.setenv("AGENTOS_DATABASE_NAME", "other_test")
    with pytest.raises(ValueError, match="AGENTOS_DB"):
        validate("worker", None)


def test_release_checks(tmp_path):
    import runpy

    checks = runpy.run_path("scripts/release.py")
    file = tmp_path / "archive.tar"
    file.write_bytes(b"first")
    checks["checksums"](tmp_path, [file])
    checks["verify"](tmp_path)
    file.write_bytes(b"other")
    with pytest.raises(ValueError):
        checks["verify"](tmp_path)
    for arch, images in [("amd64", {"qa": "a"}), ("arm64", {}), ("arm64", {"qa": "other"})]:
        with pytest.raises(ValueError):
            checks["check_node"](
                {"platform": "linux/arm64", "image": "qa", "imageID": "a"}, arch, images
            )


def test_traefik_reader_scope_matches_local_environments():
    from deploy.minikube import qa

    values = yaml.safe_load(Path("deploy/minikube/traefik.yaml").read_text())
    provider = values["providers"]["kubernetesIngress"]
    expected = ["traefik", "dev", "uat", *qa.SLOTS]
    assert provider["enabled"] and provider["ingressClass"] == "traefik"
    assert provider["namespaces"] == expected
    assert not values["rbac"]["enabled"]
    objects = values["extraObjects"]
    readers = [item for item in objects if item["kind"] == "RoleBinding"]
    assert [obj["metadata"]["namespace"] for obj in readers] == expected
    for item in readers:
        assert item["metadata"] == {"name": qa.READER, "namespace": item["metadata"]["namespace"]}
        assert item["roleRef"] == {
            "apiGroup": "rbac.authorization.k8s.io",
            "kind": "ClusterRole",
            "name": qa.READER,
        }
        assert item["subjects"] == [
            {"kind": "ServiceAccount", "name": "traefik", "namespace": "traefik"}
        ]
    for item in objects:
        if item["kind"] == "ClusterRoleBinding":
            assert item["roleRef"]["name"] == "agentos-traefik-discovery"
        if item["kind"] == "ClusterRole":
            assert all(set(r["verbs"]) <= {"get", "list", "watch"} for r in item["rules"])


def test_reservations_only_accept_permanent_traefik_reader(monkeypatch):
    from deploy.minikube import qa

    name = "agentos-traefik-reader"
    namespace = "test-10"
    subject = {"kind": "ServiceAccount", "name": "traefik", "namespace": "traefik"}
    role = {"apiGroup": "rbac.authorization.k8s.io", "kind": "ClusterRole", "name": name}
    metadata = {
        "name": name,
        "namespace": namespace,
        "labels": {"app.kubernetes.io/managed-by": "Helm"},
        "annotations": {
            "meta.helm.sh/release-name": "traefik",
            "meta.helm.sh/release-namespace": "traefik",
        },
    }
    binding = {"metadata": metadata, "roleRef": role, "subjects": [subject]}
    defaults = ["configmap/kube-root-ca.crt", "serviceaccount/default"]
    objects = defaults.copy()

    def read(*args):
        assert args[:6] == (*qa.KUBE, "-n", namespace, "get")
        if args[-1] == "name":
            return "\n".join(objects)
        assert args[6:] == ("rolebinding", name, "-o", "json")
        return json.dumps(binding)

    monkeypatch.setattr(qa, "run", read)
    assert qa.empty(namespace)
    objects.append("rolebinding.rbac.authorization.k8s.io/" + name)
    assert qa.empty(namespace)
    for extra in [
        "configmap/agentos-reservation",
        "rolebinding.rbac.authorization.k8s.io/other",
        "pod/foreign",
        "secret/unrelated",
    ]:
        objects.append(extra)
        assert not qa.empty(namespace)
        objects.pop()
    for changes in [
        {"namespace": "dev"},
        {"name": "other"},
        {"deletionTimestamp": "2026-12-21T00:00:00Z"},
        {"ownerReferences": [{"name": "agentos-reservation"}]},
        {"labels": {}},
        {"labels": {**metadata["labels"], qa.LABEL: "old-trial"}},
        {"annotations": {**metadata["annotations"], "meta.helm.sh/release-name": "other"}},
        {"annotations": {**metadata["annotations"], "meta.helm.sh/release-namespace": "dev"}},
    ]:
        binding["metadata"] = {**metadata, **changes}
        assert not qa.empty(namespace)
    binding["metadata"] = metadata
    for subjects in [[], [subject, subject], [{**subject, "namespace": "other"}]]:
        binding["subjects"] = subjects
        assert not qa.empty(namespace)
    binding["subjects"] = [subject]
    for changes in [{"name": "other"}, {"kind": "Role"}, {"apiGroup": "other"}]:
        binding["roleRef"] = {**role, **changes}
        assert not qa.empty(namespace)


def test_reservations_and_runtime():
    import runpy

    qa = runpy.run_path("deploy/minikube/qa.py")
    for bad in ["dev", "uat", "test-0", "test-11", "test-1x"]:
        with pytest.raises(ValueError):
            qa["validate_slot"]("minikube", bad, "agentos_test")
    for ctx, db in [("other", "agentos_test"), ("minikube", "agentos_dev")]:
        with pytest.raises(ValueError):
            qa["validate_slot"](ctx, "test-1", db)
    qa["validate_slot"]("minikube", "test-10", "agentos_test")
    assert qa["runtime_result"](None, False) == "skip"
    assert qa["runtime_result"]("runsc", False) == "fail"
    assert qa["runtime_result"]("runsc", True) == "pass"
    assert qa["runtime_result"]("runc", True) == "fail"


def test_managed_target_and_tokens(monkeypatch, deployment):
    from agentos.deployment import validate

    docs = render("-f", "deploy/minikube/managed.yaml", "--set-string", "managed.apiServiceName=")
    for item in docs:
        if item["kind"] != "Deployment":
            continue
        c = container(item)
        if c["args"] != ["worker"]:
            continue
        assert "https://agentos-api.test-1.svc:5184" in str(c)
        env_vals = {e["name"]: e.get("value") for e in c["env"] if "value" in e}
        assert "AGENTOS_PLUGIN_ADMIN" in env_vals
        worker = item["metadata"]["name"].removeprefix("agentos-worker-")
        refs = {
            e["name"]: e["valueFrom"]["secretKeyRef"]["name"]
            for e in c["env"]
            if "secretKeyRef" in e.get("valueFrom", {})
        }
        assert refs["AGENTOS_WORKER_TOKEN"] == worker
    for key, value in {
        "AGENTOS_API_SERVICE": "qa-gate",
        "AGENTOS_NAMESPACE": "test-1",
        "AGENTOS_WORKER_ID": "qa-a",
        "AGENTOS_WORKER_TOKEN": "example",
        "AGENTOS_API_CA_FILE": "/tls/ca.crt",
    }.items():
        monkeypatch.setenv(key, value)
    for target in [
        "http://qa-gate.test-1.svc:5184",
        "https://qa-gate.test-2.svc:5184",
        "https://qa-gate.test-1.svc:5184/path",
    ]:
        monkeypatch.setenv("AGENTOS_API_URL", target)
        with pytest.raises(ValueError, match="AGENTOS_API_URL"):
            validate("worker", None)
    monkeypatch.setenv("AGENTOS_API_URL", "https://qa-gate.test-1.svc:5184")
    validate("worker", None)


def test_strict_before_settings_all_roles(monkeypatch, deployment, capsys):
    def forbidden():
        pytest.fail("Unexpected settings resolution")

    monkeypatch.setattr(Settings, "environment", forbidden)
    for key, value in [
        ("AGENTOS_DB", None),
        ("AGENTOS_DB", ""),
        ("AGENTOS_CREDENTIAL_KEY", ""),
        ("AGENTOS_CREDENTIAL_KEY", "malformed"),
        ("AGENTOS_DB_SCHEMA", "public"),
        ("AGENTOS_DB_SCHEMA", "wrong"),
    ]:
        with monkeypatch.context() as patch:
            if value is None:
                patch.delenv(key)
            else:
                patch.setenv(key, value)
            for args in [("init", "--require-ready"), ("serve",), ("worker",)]:
                with pytest.raises(SystemExit):
                    invoke(monkeypatch, *args)
                message = capsys.readouterr().err
                assert (
                    key in message and "postgresql:" not in message and "malformed" not in message
                )


@pytest.mark.parametrize("trusted", [True, False])
def test_proxy_origin_and_socket(pg_dsn, trusted):
    from starlette.websockets import WebSocketDisconnect
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    store = Store(Settings(pg_dsn, password="test-only", secure_cookie=True))
    store.initialize()
    app = ProxyHeadersMiddleware(create_app(store), trusted_hosts="10.99.0.0/24")
    peer = ("10.99.0.9" if trusted else "10.98.0.7", 5221)
    with TestClient(app, base_url="http://qa.test", client=peer) as client:
        headers = {
            "origin": "https://qa.test",
            "X-Workspace-Request": "1",
            "X-Forwarded-Proto": "https",
        }
        signed = client.post(
            "/api/login", json={"username": "owner", "password": "test-only"}, headers=headers
        )
        assert signed.status_code == (200 if trusted else 403)
        if trusted:
            assert "secure" in signed.headers["set-cookie"].lower()
        token = store.login("owner", "test-only", None)[0]
        headers["cookie"] = "agentos_session=" + token
        created = client.post(
            "/api/tasks",
            headers=headers,
            json={"agent_id": "general", "text": "QA", "request_id": "trial-origin-test"},
        )
        assert created.status_code == (200 if trusted else 403)
        if trusted:
            with client.websocket_connect("ws://qa.test/api/events", headers=headers) as ws:
                assert ws.receive_json()
        else:
            with (
                pytest.raises(WebSocketDisconnect),
                client.websocket_connect("ws://qa.test/api/events", headers=headers),
            ):
                pytest.fail("Untrusted forwarded scheme accepted")


@pytest.mark.parametrize("sample", ["session", "catalog"])
async def test_poll_resumes_after_transient(monkeypatch, sample):
    from unittest.mock import Mock

    import psycopg

    from agentos.workspace_events import ClientSubscription, WorkspaceEvents

    events = WorkspaceEvents(Mock())
    events.store.session_revisions.side_effect = (
        [psycopg.OperationalError(), {"s": 2}] if sample == "session" else [{"s": 1}, {"s": 2}]
    )
    events.rollouts = Mock()
    events.rollouts.revision.side_effect = (
        [psycopg.OperationalError(), 3] if sample == "catalog" else [3]
    )
    client = ClientSubscription("s", "workspace")
    events.clients.add(client)
    task = asyncio.create_task(events.poll_commits())
    try:
        assert await asyncio.wait_for(client.updates.get(), 4) == (2, 3)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("fault", [500, 503, None, 409])
async def test_managed_heartbeat_recovery_or_revocation(tmp_path, fault):
    calls = []
    stop = asyncio.Event()

    def handler(request):
        calls.append(request.url.path.split("/")[-1])
        if len(calls) == 2:
            if fault is None:
                raise httpx.ConnectError("offline", request=request)
            return httpx.Response(fault)
        if len(calls) == 3:
            assert not service.can_work()
            stop.set()
        return httpx.Response(200, json={"eligible": True, "releases": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        service = WorkerService(
            client, WorkerPlugins(tmp_path), "https://qa.test", "qa", "test-only"
        )
        await asyncio.wait_for(service.serve(stop), 5)
    assert calls[:2] == ["register", "heartbeat"]
    assert not service.can_work()
    assert calls[2:] == ([] if fault == 409 else ["heartbeat", "drain"])


def test_failed_reservations_never_write(tmp_path, monkeypatch):
    import runpy
    from uuid import uuid4

    qa = runpy.run_path("deploy/minikube/qa.py")
    for key, value in {
        "TRIAL": str(uuid4()),
        "REL": "agentos",
        "OUT": str(tmp_path),
        "BUNDLE_A": "a",
        "IMAGE": "a",
        "NS": "",
    }.items():
        monkeypatch.setenv(key, value)
    trial = qa["Trial"]()
    seen = []
    monkeypatch.setitem(trial.reserve.__globals__, "empty", lambda ns: seen.append(ns) or False)
    with pytest.raises(ValueError, match="exhausted"):
        trial.reserve()
    assert seen == list(qa["SLOTS"]) and not trial.state.exists()
    trial.ns = "test-2"
    qa["write"](
        trial.state,
        {
            "namespace": trial.ns,
            "schema": trial.schema,
            "database": qa["DB"],
            "uid": "old",
            "image": trial.image,
            "bundle": str(trial.bundle),
        },
    )
    monkeypatch.setattr(trial, "get", lambda *args: {"metadata": {"uid": "changed"}})
    with pytest.raises(ValueError, match="Stale"):
        trial.cleanup()


def test_fixture_scripts_are_bounded_and_separate(tmp_path, monkeypatch):
    import runpy

    monkeypatch.chdir(Path.cwd())
    fixture = runpy.run_path("deploy/minikube/fixture.py")
    body = {"messages": [{"role": "user", "content": "Save CHECK-71"}]}
    msg = fixture["answer"](body, "checkpoint")
    assert msg["tool_calls"][0]["function"]["name"] == "write_file"
    body["tools"] = [{"function": {"name": "record_marker", "parameters": {"properties": {"marker": {}}}}}]
    assert (
        fixture["answer"](body, "unknown-write")["tool_calls"][0]["function"]["name"]
        == "record_marker"
    )
    assert fixture["answer"](body, "export")["tool_calls"][0]["function"]["name"] == "write_file"
    assert fixture["gate_fault"]("qa-a", "register", "qa-a:register:500") == 500
    assert fixture["gate_fault"]("qa-b", "register", "qa-a:register:500") is None
    assert fixture["gate_fault"]("qa-a", "heartbeat", "qa-a:heartbeat:503") == 503


def test_concurrent_slot_conflict_and_ownership(monkeypatch, tmp_path):
    import json
    import runpy
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from uuid import uuid4

    qa = runpy.run_path("deploy/minikube/qa.py")
    for key, value in {
        "REL": "agentos",
        "OUT": str(tmp_path),
        "NS": "",
        "BUNDLE_A": "a",
        "IMAGE": "a",
    }.items():
        monkeypatch.setenv(key, value)
    trials = []
    for _ in range(2):
        monkeypatch.setenv("TRIAL", str(uuid4()))
        trials.append(qa["Trial"]())
    locks = {}
    barrier = threading.Barrier(2)
    mutex = threading.Lock()

    def create(args, *, input, **kwargs):
        ns = args[4]
        if ns == "test-1" and not locks.get("test-1"):
            barrier.wait(timeout=5)
        with mutex:
            if ns in locks:
                return subprocess.CompletedProcess(args, 1, "", "AlreadyExists")
            obj = json.loads(input)
            obj["metadata"]["uid"] = str(uuid4())
            locks[ns] = obj
            return subprocess.CompletedProcess(args, 0, json.dumps(obj), "")

    def claim(t):
        try:
            t.reserve("test-1")
        except ValueError as exc:
            assert "busy" in str(exc)
            return False
        return True

    monkeypatch.setattr(subprocess, "run", create)
    monkeypatch.setitem(trials[0].reserve.__globals__, "empty", lambda ns: ns not in locks)
    for t in trials:
        monkeypatch.setattr(t, "get", lambda *args, t=t: locks[t.ns])
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(claim, trials))
    assert sum(results) == 1
    loser = trials[results.index(False)]
    loser.reserve()
    assert loser.ns == "test-2"
    assert len({t.info["uid"] for t in trials}) == 2
    loser.ns = "test-1"
    with pytest.raises(ValueError, match="Mismatched"):
        loser.cleanup()


def test_trial_gate_certificates_and_wheel(tmp_path):
    import runpy
    import zipfile

    from cryptography import x509

    fixtures = runpy.run_path("deploy/minikube/fixtures.py")
    ca = fixtures["certificate"]("trial-ca")
    leaf, _ = fixtures["certificate"]("agentos-api.test-1.svc", ca)
    leaf.verify_directly_issued_by(ca[0])
    names = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert names.get_values_for_type(x509.DNSName) == ["agentos-api.test-1.svc"]
    fixtures["wheel"](tmp_path)
    with zipfile.ZipFile(next(tmp_path.glob("*.whl"))) as wheel:
        assert "qa_echo.py" in wheel.namelist()


def test_unmarked_and_interrupted_target(deployment):
    with deployment.connection(True) as db:
        db.execute("CREATE TABLE unmarked (id integer)")
    for bootstrap in (False, True):
        with pytest.raises(RuntimeError, match="Missing schema"):
            deployment.initialize(bootstrap=bootstrap)
    with deployment.connection(True) as db:
        db.execute("DROP TABLE unmarked")
        db.execute("CREATE TABLE agentos_schema_version (generation int, state text, origin text)")
        db.execute("INSERT INTO agentos_schema_version VALUES (2, 'initializing', 'bootstrap')")
    with pytest.raises(RuntimeError, match="Incomplete"):
        deployment.initialize()
    with deployment.db.schema_init_lock() as lock_conn, pytest.raises(
        RuntimeError, match="Conflicting"
    ):
        from agentos.deployment import admit

        admit(lock_conn, "import")
    deployment.initialize(bootstrap=True)
    deployment.initialize(bootstrap=True)
    with deployment.connection() as db:
        assert db.execute("SELECT count(*) AS n FROM users").fetchone()["n"] == 1
        assert db.execute("SELECT state FROM agentos_schema_version").fetchone()["state"] == "ready"


async def test_fixture_export_and_denial(deployment, monkeypatch):
    import json
    import runpy

    from starlette.websockets import WebSocketDisconnect

    from agentos.runtime import Adapter, ChatModel, Worker

    monkeypatch.setenv("AGENTOS_MODEL_ALLOWED_HOSTS", "127.0.0.1:8090")
    fixture = runpy.run_path("deploy/minikube/fixture.py")
    store = deployment
    store.initialize(bootstrap=True)
    store.add_member("alice", "test-alice")
    app = create_app(store)
    headers = {"X-Workspace-Request": "1"}
    with (
        TestClient(app, headers=headers) as owner,
        TestClient(app, headers=headers) as alice,
        TestClient(app) as guest,
    ):
        for client, user, password in [
            (owner, "owner", "test-only"),
            (alice, "alice", "test-alice"),
        ]:
            client.post(
                "/api/login", json={"username": user, "password": password}
            ).raise_for_status()
        owner.post(
            "/api/model-connections",
            json={
                "name": "Fixture",
                "model": "fixture",
                "base_url": "http://127.0.0.1:8090/v1",
                "api_key": "fixture-only",
                "default": True,
            },
        ).raise_for_status()
        arch = (
            owner.post(
                "/api/agents",
                json={"name": "Architect", "instructions": "Export CSVs.", "tools": []},
            )
            .raise_for_status()
            .json()
        )
        task = (
            alice.post(
                "/api/tasks",
                json={
                    "agent_id": arch["id"],
                    "text": "Export a CSV containing North,7.",
                    "request_id": "trial-export",
                },
            )
            .raise_for_status()
            .json()
        )

        def respond(request):
            assert (
                request.url.host == "127.0.0.1"
                and request.headers["authorization"] == "Bearer fixture-only"
            )
            msg = fixture["answer"](json.loads(request.content), "export")
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": msg,
                            "finish_reason": "tool_calls" if "tool_calls" in msg else "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            worker = Worker(store, ChatModel(http), Adapter(http).call)
            assert await worker.once()
        url = "/api/threads/" + task["thread_id"]
        detail = alice.get(url).raise_for_status().json()
        assert detail["status"] == "completed"
        exports = detail.get("exports") or [f for f in detail["files"] if f.get("role") == "export"]
        download = url + "/files/" + exports[0]["id"]
        assert alice.get(download).text.strip() == "Region,Total\nNorth,7"
        for path in [url, download]:
            assert guest.get(path).status_code in (401, 403)
            assert owner.get(path).status_code == 404
        with (
            pytest.raises(WebSocketDisconnect),
            guest.websocket_connect("/api/events", headers={"origin": "http://testserver"}),
        ):
            pytest.fail("Signed-out WebSocket accepted")


def test_plugin_gate_deadline_and_expiry(monkeypatch, tmp_path):
    from deploy.minikube import fixture

    control = tmp_path / "control"
    control.write_text("hold:qa-a")
    monkeypatch.setattr(fixture, "CONTROL", control)
    monkeypatch.setattr(fixture, "EVIDENCE", tmp_path / "events")
    clock = [0.0]
    monkeypatch.setattr(fixture.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(fixture.time, "sleep", lambda _: clock.__setitem__(0, clock[0] + 1))
    assert not fixture.hold("hold:qa-a", 60)
    assert not fixture.scenario()
    assert clock[0] == 60


def test_active_image_ignores_fixture_relay():
    from deploy.minikube.qa import application_image

    containers = [{"name": "relay", "image": "A"}, {"name": "api", "image": "B"}]
    obj = {"spec": {"template": {"spec": {"containers": containers}}}}
    assert application_image(obj, "api") == "B"
    with pytest.raises(ValueError):
        application_image(obj, "worker")


def test_failed_install_has_no_endpoint():
    from deploy.minikube.checks import has_endpoint

    assert not has_endpoint({"status": {}})
    assert not has_endpoint({"status": {"readyReplicas": 0}})
    assert has_endpoint({"status": {"readyReplicas": 1}})


def test_trial_ca_and_leaf_support_strict_tls():
    from cryptography import x509

    from deploy.minikube.fixtures import certificate

    ca = certificate("trial-root")
    leaf, _ = certificate("qa-gate.test-2.svc", ca)
    leaf.verify_directly_issued_by(ca[0])
    assert ca[0].extensions.get_extension_for_class(x509.KeyUsage).value.key_cert_sign
    issuer_id = ca[0].extensions.get_extension_for_class(x509.SubjectKeyIdentifier)
    leaf_id = leaf.extensions.get_extension_for_class(x509.AuthorityKeyIdentifier)
    assert leaf_id.value.key_identifier == issuer_id.value.digest


def test_fixture_signals_reach_non_init_database_and_standalone_worker():
    from deploy.minikube import fixtures

    postgres = yaml.safe_load(Path("deploy/minikube/postgres.yaml").read_text())
    assert postgres.get("shareProcessNamespace") is True
    assert "SIGUSR1" in fixtures.FAULT_ENTRYPOINT
    assert "SIGUSR2" in fixtures.FAULT_ENTRYPOINT
    assert "from agentos.main import main" in fixtures.FAULT_ENTRYPOINT
    assert "SIGTERM" not in fixtures.FAULT_ENTRYPOINT
    assert "SIGUSR" not in str(render())


def test_checkpoint_fixture_waits_for_lease_takeover():
    from deploy.minikube import fixture

    assert fixture.RECOVERY_HOLD_SECONDS > 120


def test_trial_marker_uses_the_catalog_id():
    from deploy.minikube.fixture import answer

    tool = {"name": "mcp_example", "parameters": {"properties": {"marker": {}}}}
    body = {"messages": [{"content": "WRITE-99"}], "tools": [{"function": tool}]}
    assert answer(body, "unknown-write")["tool_calls"][0]["function"]["name"] == "mcp_example"


def test_post_seed_fault_blocks_both_roles(tmp_path):
    from unittest.mock import Mock

    from deploy.minikube.fixtures import faults

    faults(Mock(folder=tmp_path, ns="test-2"), {"AGENTOS_DB": "postgresql://qa:5432/agentos_test"})
    override = yaml.safe_load((tmp_path / "fail-after-seed.yaml").read_text())
    assert override["model"]["existingSecret"] == "qa-absent"
    assert override["metricsSecret"] == "qa-absent"


def test_managed_target_during_replacement(monkeypatch):
    from deploy.minikube import checks

    old = {"metadata": {"name": "old", "deletionTimestamp": "2026-12-21T00:00:00Z"}}
    new = {"metadata": {"name": "new"}}
    monkeypatch.setattr(checks, "worker_pods", lambda *_: [old, new])
    assert checks.target(None, "qa-a")["name"] == "new"
    monkeypatch.setattr(checks, "worker_pods", lambda *_: [new, new])
    with pytest.raises(ValueError):
        checks.target(None, "qa-a")


@pytest.mark.parametrize("later", [False, True])
async def test_blocked_worker_write_and_failed_retry(later):
    import threading
    from unittest.mock import Mock

    import psycopg

    from agentos.runtime import WorkerHeartbeatDaemon

    entered = threading.Event()
    release = threading.Event()
    store = Mock()
    heartbeat = WorkerHeartbeatDaemon(store, interval_seconds=0.05)
    if later:
        await heartbeat._publish()
        assert heartbeat.fresh

    def blocked(**kwargs):
        entered.set()
        release.wait(3)

    store.upsert_worker_heartbeat.side_effect = blocked
    publishing = asyncio.create_task(heartbeat._publish())
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        await asyncio.sleep(0.2)
        assert not heartbeat.fresh and not publishing.done()
    finally:
        release.set()
        await publishing
    assert not heartbeat.fresh
    store.upsert_worker_heartbeat.side_effect = [None, psycopg.OperationalError(), None]
    for expected in (True, False, True):
        await heartbeat._publish()
        assert heartbeat.fresh is expected


def test_sandbox_helm_modes():
    render("--set","sandbox.enabled=true",invalid=True)
    flags="sandbox.enabled=true,sandbox.endpoint=http://server,sandbox.inventory=http://inventory,sandbox.namespace=trial-boxes,sandbox.cacheIP=10.106.1.2,sandbox.existingSecret=control,sandbox.image=repo@sha256:"+"a"*64+",sandbox.certificate="+"b"*64
    docs=render("--set",flags)
    for item in docs:
        if item["kind"] not in {"Job","Deployment"}:
            continue
        c=container(item)
        env={v["name"]:v for v in c["env"]}
        assert not item["spec"]["template"]["spec"]["automountServiceAccountToken"]
        if item["kind"]=="Job":
            assert "--migrate-generation-2" not in c["args"] and "AGENTOS_SANDBOX_ENABLED" not in env
        else:
            assert env["AGENTOS_SANDBOX_ENABLED"]["value"]=="1"
            if c["name"]=="worker":
                assert env["AGENTOS_SANDBOX_API_KEY"]["valueFrom"]["secretKeyRef"]["name"]=="control"
            else:
                assert "AGENTOS_SANDBOX_API_KEY" not in env
    render("--set",flags.replace("repo@sha256:"+"a"*64,"mutable:latest"),invalid=True)


def test_worker_web_dns_mode_helm_and_startup(monkeypatch):
    from agentos import deployment

    for extra_flags in ([], ["-f", "deploy/minikube/managed.yaml"]):
        baseline = render(*extra_flags)
        explicit_system = render(*extra_flags, "--set-string", "worker.webDnsMode=system")
        assert baseline == explicit_system

        doh = render(*extra_flags, "--set-string", "worker.webDnsMode=google_doh")
        assert len(doh) == len(baseline)
        worker_count = 0
        for base_doc, doh_doc in zip(baseline, doh, strict=True):
            if base_doc["kind"] != "Deployment":
                assert doh_doc == base_doc
                continue
            c_base = container(base_doc)
            c_doh = container(doh_doc)
            if c_base["name"] == "worker":
                worker_count += 1
                env_base = {e["name"]: e.get("value") for e in c_base["env"]}
                env_doh = {e["name"]: e.get("value") for e in c_doh["env"]}
                assert env_base["AGENTOS_WEB_DNS_MODE"] == "system"
                assert env_doh["AGENTOS_WEB_DNS_MODE"] == "google_doh"
            else:
                assert doh_doc == base_doc
                assert "AGENTOS_WEB_DNS_MODE" not in {e["name"] for e in c_doh["env"]}
        assert worker_count >= 1

        for bad_flag in (
            ("--set-string", "worker.webDnsMode="),
            ("--set-string", "worker.webDnsMode= "),
            ("--set-string", "worker.webDnsMode=invalid"),
            ("--set-string", "worker.webDnsMode=https://example.com"),
            ("--set", "worker.webDnsMode=true"),
        ):
            render(*extra_flags, *bad_flag, invalid=True)

    # Non-Helm and Kubernetes startup validation reject invalid/blank AGENTOS_WEB_DNS_MODE.
    monkeypatch.setenv("AGENTOS_DEPLOYMENT_MODE", "kubernetes")
    monkeypatch.setenv("AGENTOS_DB_SCHEMA", "agentos")
    monkeypatch.setenv("AGENTOS_DB", "postgresql://user:pass@localhost/agentos_test")
    monkeypatch.setenv("AGENTOS_DATABASE_NAME", "agentos_test")
    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("AGENTOS_WEB_DNS_MODE", "google_doh")
    deployment.validate("worker", None)
    for bad in ("", " ", "invalid", "https://dns.google/resolve"):
        monkeypatch.setenv("AGENTOS_WEB_DNS_MODE", bad)
        with pytest.raises(ValueError, match="AGENTOS_WEB_DNS_MODE"):
            deployment.validate("worker", None)

    # Missing Helm binary fails loudly instead of silently skipping.
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    with pytest.raises(pytest.fail.Exception, match="Install Helm 3"):
        render()
