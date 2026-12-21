"""Acceptance controls for owned disposable fixtures only."""

import base64
import json
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import yaml

from deploy.minikube import fixtures
from scripts.release import node_manifest


def require(ok, message):
    if not ok:
        raise ValueError(message)


def wait_for(fn, timeout=90):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if result := fn():
            return result
        time.sleep(1)
    raise ValueError("Trial condition timed out")


def worker_pods(t, worker=None):
    fixtures.controlled(t)
    name = "agentos-worker"
    if worker:
        require(
            t.info["mode"] == "managed" and worker in ("qa-a", "qa-b"), "Unknown managed Worker"
        )
        name += "-" + worker
    t.get("deployment", name)
    return json.loads(
        t.kube("get", "pods", "-l", f"app={name},agentos.io/trial={t.id}", "-o", "json")
    )["items"]


def target(t, worker=None):
    pods = [p for p in worker_pods(t, worker) if not p["metadata"].get("deletionTimestamp")]
    require(len(pods) == 1, "Expected a single Worker")
    return pods[0]["metadata"]


def replace(t, worker=None, action="terminate"):
    fixtures.controlled(t)
    t.preflight()
    pod = target(t, worker)
    if action == "terminate":
        t.remove("Pod", pod["name"], pod["uid"], wait=False)
    else:
        require(action in ("stall", "interrupt"), "Unknown operation")
        if not any(
            fixtures.FAULT_ENTRYPOINT in c.get("command", [])
            for c in t.get("pod", pod["name"])["spec"]["containers"]
        ):
            raise ValueError("Attach the standalone fault fixture before injecting signals")
        signal = "USR1" if action == "stall" else "USR2"
        t.guard()
        t.kube("exec", pod["name"], "-c", "worker", "--", "sh", "-c", "kill -" + signal + " 1")


def scale(t, worker, count):
    fixtures.controlled(t)
    require(t.info["mode"] == "managed" and worker in ("qa-a", "qa-b"), "Unknown managed Worker")
    name = "agentos-worker-" + worker
    obj = t.get("deployment", name)
    t.kube(
        "scale",
        "deployment/" + name,
        "--replicas=" + str(count),
        "--resource-version=" + obj["metadata"]["resourceVersion"],
    )
    if count == 0:
        wait_for(lambda: not worker_pods(t, worker))
    else:
        t.kube("rollout", "status", "deployment/" + name, "--timeout=90s")


def database(t, online):
    fixtures.controlled(t)
    if not online:
        t.preflight()
    obj = t.get("pod", "qa-db")
    require(obj["metadata"]["uid"] == t.info["owned"]["Pod/qa-db"], "Database changed")
    if not online:
        require(obj["spec"].get("shareProcessNamespace"), "Test database must not be PID 1")
    # Suspend only PostgreSQL processes inside this fixture Pod's PID namespace.
    signal = "CONT" if online else "STOP"
    command = (
        'for p in /proc/[0-9]*; do if [ "$(cat "$p/comm" 2>/dev/null)" = postgres ]; then kill -'
        + signal
        + ' "${p##*/}"; fi; done'
    )
    t.kube("exec", "qa-db", "--", "sh", "-c", command)
    t.info["offline"] = not online
    t.state.write_text(json.dumps(t.info, indent=2) + "\n")
    if online:
        wait_for(lambda: t.sql("SELECT current_database()") == "agentos_test", 20)


def check_tls(t):
    fixtures.check_managed(t)
    script = """
import socket,ssl,sys
host=sys.argv[1]
assert ssl.create_default_context().get_ca_certs()
for cafile,name in [('/tls/ca.crt',host),('/tls/ca.crt','invalid.test'),(None,host)]:
    ctx=ssl.create_default_context(cafile=cafile)
    try:
        with socket.create_connection((host,5184),timeout=4) as conn:
            with ctx.wrap_socket(conn,server_hostname=name):
                assert cafile and name==host
    except ssl.SSLCertVerificationError:
        assert not cafile or name!=host
"""
    for pod, container, service in [
        (target(t, "qa-a")["name"], "worker", "qa-gate"),
        ("qa-fixture", "fixture", "agentos-api"),
    ]:
        t.kube("exec", pod, "-c", container, "--", "python", "-c", script, f"{service}.{t.ns}.svc")
        print(service, "verified, bad CA and hostname refused")


def outage(t):
    fixtures.check_managed(t)
    t.preflight()

    def events():
        return t.kube("exec", "qa-fixture", "--", "cat", "/tmp/events").splitlines()

    try:
        scale(t, "qa-b", 0)
        with fixtures.connection(t, "alice") as client:
            arch = next(
                a["id"] for a in client.get("/api/agents").json() if a["name"] == "Architect"
            )
            for op in ["register", "heartbeat"]:
                for status in [500, 503]:
                    start = len(events())
                    fixtures.control(t, f"qa-a:{op}:{status}")
                    if op == "register":
                        replace(t, "qa-a")
                    wait_for(
                        lambda op=op, status=status, start=start: any(
                            f"qa-a {op} {status}" in line for line in events()[start:]
                        )
                    )
                    name = target(t, "qa-a")["name"]

                    def probe(kind, name=name):
                        return t.kube(
                            "exec",
                            name,
                            "-c",
                            "worker",
                            "--",
                            "python",
                            "-c",
                            "from agentos.health import probe_status,STATUS;print(probe_status(STATUS,'"
                            + kind
                            + "'))",
                        )

                    wait_for(lambda: probe("ready") == "False" and probe("live") == "True")
                    task = (
                        client.post(
                            "/api/tasks",
                            json={
                                "agent_id": arch,
                                "request_id": uuid4().hex,
                                "text": "Reply GATE-95.",
                            },
                        )
                        .raise_for_status()
                        .json()
                    )
                    thread = task["thread_id"]
                    require(thread.isalnum(), "Invalid trial thread ID")

                    def result(thread=thread):
                        return t.sql(
                            f"SELECT state,attempts FROM {t.schema}.runs WHERE task IN (SELECT id FROM {t.schema}.tasks WHERE thread_id='{thread}')"
                        )

                    time.sleep(3)
                    require(
                        result() == "queued|0" and probe("live") == "True",
                        "Unexpected claim or stall",
                    )
                    fixtures.control(t)
                    wait_for(lambda: result() == "completed|1")
                    require(target(t, "qa-a")["name"] == name, "Unexpected Worker replacement")
                    print(op, status, thread, "queued, zero claims during fault, completed once")
    finally:
        try:
            fixtures.control(t)
        finally:
            scale(t, "qa-b", 1)


def has_endpoint(deployment):
    return deployment["status"].get("readyReplicas", 0) > 0


def redaction(t):
    fixtures.controlled(t)
    reports = [t.kube("get", "deploy,job,po,events", "-o", "json")]
    for obj in json.loads(t.kube("get", "pods", "-l", "agentos.io/trial=" + t.id, "-o", "json"))[
        "items"
    ]:
        for c in obj["status"].get("containerStatuses", []):
            if "waiting" not in c["state"]:
                reports.append(t.kube("logs", obj["metadata"]["name"], "-c", c["name"]))
    if t.helm("list", "--all", "--filter", "^agentos$", "-q"):
        reports.extend([t.helm("history", "agentos"), t.helm("get", "all", "agentos")])
    if t.kube(
        "get", "deployment", "agentos-api", "--ignore-not-found", "-o", "name"
    ) and has_endpoint(t.get("deployment", "agentos-api")):
        with fixtures.connection(t, None) as client:
            reports.extend(client.get("/health/" + part).text for part in ["live", "ready"])
    for item in t.info["owned"]:
        if item.startswith("Secret/"):
            for value in t.secret(item.split("/")[1]).values():
                if len(value) < 12:
                    continue
                for marker in (value, base64.b64encode(value.encode()).decode()):
                    require(
                        not any(marker in report for report in reports), "Secret in diagnostics"
                    )
    print("No fixture markers in collected diagnostics")


def isolated(t, action, *paths):
    fixtures.controlled(t)
    t.preflight()
    require(action in ("startup", "incompatible", "import"), "Invalid isolated check")
    images = [node_manifest(Path(path))["image"] for path in paths] or [t.image]
    require(len(images) == (2 if action == "incompatible" else 1), "Incorrect release count")
    for image in images:
        name = "qa-" + action + "-" + uuid4().hex[:10]
        env = [
            {"name": "AGENTOS_DEPLOYMENT_MODE", "value": "kubernetes"},
            {"name": "AGENTOS_DATABASE_NAME", "value": "agentos_test"},
            {"name": "AGENTOS_DB_SCHEMA", "value": "test_" + uuid4().hex},
        ]
        for key in ["AGENTOS_DB", "AGENTOS_CREDENTIAL_KEY"]:
            env.append(
                {"name": key, "valueFrom": {"secretKeyRef": {"name": "qa-runtime", "key": key}}}
            )
        program = Path(__file__).with_name("isolated.py").read_text()
        spec = {
            "automountServiceAccountToken": False,
            "restartPolicy": "Never",
            "activeDeadlineSeconds": 180,
            "containers": [
                {
                    "name": "check",
                    "image": image,
                    "imagePullPolicy": "Never",
                    "env": env,
                    "command": ["python", "-c", program, action],
                }
            ],
        }
        t.create("Pod", name, spec=spec)
        try:
            wait_for(
                lambda name=name: t.get("pod", name)["status"]["phase"] in ("Failed", "Succeeded"),
                195,
            )
            require(t.get("pod", name)["status"]["phase"] == "Succeeded", "Isolated check failed")
            print(action, image, "passed")
        finally:
            t.remove("Pod", name, t.info["owned"]["Pod/" + name])


def access(t):
    fixtures.controlled(t)
    with fixtures.connection(t, "alice") as alice, fixtures.connection(t, None) as guest:
        import websockets.sync.client
        from websockets.exceptions import InvalidStatus

        for task in alice.get("/api/tasks").raise_for_status().json():
            url = "/api/threads/" + task["thread_id"]
            detail = alice.get(url).raise_for_status().json()
            files = detail.get("exports") or [
                f for f in detail.get("files", []) if f["role"] == "export"
            ]
            if files:
                download = url + "/files/" + files[0]["id"]
                require("North,7" in alice.get(download).raise_for_status().text, "Wrong export")
                for path in (url, download):
                    require(
                        guest.get(path).status_code in (401, 403), "Unexpected anonymous access"
                    )
                break
        else:
            raise ValueError("Export as Alice first")
        origin = str(guest.base_url).rstrip("/")
        options = {}
        if origin.startswith("https"):
            import ssl

            options["ssl"] = ssl.create_default_context(cafile=str(t.folder / "ca.crt"))
        try:
            with websockets.sync.client.connect(
                origin.replace("http", "ws", 1) + "/api/events", origin=origin, **options
            ):
                raise ValueError("Signed-out WebSocket allowed")
        except InvalidStatus as error:
            require(error.response.status_code == 403, "Unexpected socket response")
    print("CSV verified, signed-out HTTP and WebSocket denied")


def proxy(t):
    fixtures.controlled(t)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "tests/test_kubernetes.py",
            "-q",
            "-k",
            "proxy_origin or chart_jobs_and_isolation",
        ],
        check=True,
    )


def managed_config(t, *files):
    fixtures.controlled(t)
    chart = t.bundle.parent / ("agentos-" + node_manifest(t.bundle)["chartVersion"] + ".tgz")
    values = [t.folder / "base.yaml", t.folder / "managed.yaml", *map(Path, files)]
    flags = [part for path in values for part in ["-f", str(path)]]
    rendered = t.helm("template", "agentos", str(chart), *flags)
    services = [o for o in yaml.safe_load_all(rendered) if o and o["kind"] == "Service"]
    require(
        len(services) == 1 and services[0]["spec"]["selector"] == {"app": "agentos-api"},
        "Unexpected Service selector",
    )
    fixtures.check_managed(t, files[-1] if files else None)
