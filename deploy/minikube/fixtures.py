"""Test-only provider, identity provisioning and managed TLS material."""

import ipaddress
import json
import secrets
import ssl
import subprocess
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zipfile import ZipFile

import httpx
import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

HERE = Path(__file__).resolve().parent
LABEL = "agentos.io/trial"


def certificate(name, issuer=None):
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, name)])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer[0].subject if issuer else subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=2))
        .add_extension(x509.BasicConstraints(ca=not issuer, path_length=None), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(
                issuer[0].public_key() if issuer else key.public_key()
            ),
            critical=False,
        )
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=not issuer,
                crl_sign=not issuer,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
    )
    if issuer:
        cert = cert.add_extension(
            x509.SubjectAlternativeName(
                [x509.DNSName(name), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            critical=False,
        )
    return cert.sign(issuer[1] if issuer else key, hashes.SHA256()), key


def wheel(folder):
    root = "qa_echo-1.0.dist-info/"
    files = {
        "qa_echo.py": (HERE / "qa_echo.py").read_text(),
        root + "METADATA": "Metadata-Version: 2.1\nName: qa-echo\nVersion: 1.0\n",
        root + "WHEEL": "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        root + "entry_points.txt": "[agentos.tools]\nqa_echo = qa_echo:tool\n",
    }
    files[root + "RECORD"] = "".join(f"{f},,\n" for f in [*files, root + "RECORD"])
    with ZipFile(folder / "qa_echo-1.0-py3-none-any.whl", "w") as archive:
        for path, value in files.items():
            archive.writestr(path, value)


def controlled(t):
    t.guard()
    if t.info.get("mode") not in ("managed", "fixture"):
        raise ValueError("This operation requires a disposable fixture")


def tls(t, spec):
    ca = certificate("trial-" + t.id)
    pem = ca[0].public_bytes(serialization.Encoding.PEM).decode()
    (t.folder / "ca.crt").write_text(pem)
    t.create("Secret", "qa-ca", stringData={"ca.crt": pem})
    for name, secret in [("agentos-api", "qa-api-tls"), ("qa-gate", "qa-gate-tls")]:
        cert, key = certificate(f"{name}.{t.ns}.svc", ca)
        t.create(
            "Secret",
            secret,
            type="kubernetes.io/tls",
            stringData={
                "tls.crt": cert.public_bytes(serialization.Encoding.PEM).decode(),
                "tls.key": key.private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8,
                    serialization.NoEncryption(),
                ).decode(),
                "ca.crt": pem,
            },
        )
    spec["volumes"].append({"name": "gate", "secret": {"secretName": "qa-gate-tls"}})
    container = spec["containers"][0]
    container["env"] = [{"name": "UPSTREAM", "value": f"agentos-api.{t.ns}.svc"}]
    container["volumeMounts"].append({"name": "gate", "mountPath": "/tls", "readOnly": True})
    t.create(
        "Service",
        "qa-gate",
        spec={
            "selector": {**t.labels, "app": "qa-fixture"},
            "ports": [{"port": 5184, "targetPort": 5184}],
        },
    )
    tokens = {name: secrets.token_hex(24) for name in ["qa-a", "qa-b"]}
    t.create("Secret", "qa-tokens", stringData={"AGENTOS_WORKER_TOKENS": json.dumps(tokens)})
    for name, value in tokens.items():
        t.create("Secret", name, stringData={"AGENTOS_WORKER_TOKEN": value})
    (t.folder / "managed.yaml").write_bytes((HERE / "managed.yaml").read_bytes())
    wheel(t.folder)
    for name, fields in {
        "duplicate-worker": {
            "workers": [{"id": "qa-a", "secret": "qa-a"}, {"id": "qa-a", "secret": "qa-b"}]
        },
        "missing-tls": {"tlsSecret": ""},
        "cleartext-api": {"apiServiceName": "http://qa-gate"},
        "ip-api": {"apiServiceName": "127.0.0.1"},
        "wildcard-api": {"apiServiceName": "*"},
        "external-api": {"apiServiceName": "example.net"},
        "other-namespace-api": {"apiServiceName": "qa-gate.elsewhere.svc"},
        "mismatched-token": {
            "workers": [{"id": "qa-a", "secret": "qa-b"}, {"id": "qa-b", "secret": "qa-a"}]
        },
    }.items():
        (t.folder / (name + ".yaml")).write_text(json.dumps({"managed": fields}))


def check_managed(t, extra=None):
    controlled(t)
    cfg = yaml.safe_load((t.folder / "managed.yaml").read_text())["managed"]
    if extra:
        cfg.update(yaml.safe_load(Path(extra).read_text())["managed"])
    if (
        cfg["apiServiceName"] != "qa-gate"
        or cfg["tlsSecret"] != "qa-api-tls"
        or cfg["caSecret"] != "qa-ca"
    ):
        raise ValueError("Unexpected TLS endpoint")
    service = t.get("service", "qa-gate")["spec"]
    if service["type"] != "ClusterIP" or service["selector"] != {**t.labels, "app": "qa-fixture"}:
        raise ValueError("Wrong gate service")
    pod = t.get("pod", "qa-fixture")
    if pod["metadata"]["uid"] != t.info["owned"]["Pod/qa-fixture"]:
        raise ValueError("Wrong gate pod")
    tokens = json.loads(t.secret(cfg["tokensSecret"])["AGENTOS_WORKER_TOKENS"])
    expected = {w["id"]: t.secret(w["secret"])["AGENTOS_WORKER_TOKEN"] for w in cfg["workers"]}
    if (
        tokens != expected
        or len(expected) != len(cfg["workers"])
        or len(set(tokens.values())) != len(tokens)
    ):
        raise ValueError("Mismatched managed credentials")
    authority = x509.load_pem_x509_certificate(t.secret("qa-ca")["ca.crt"].encode())
    for name, svc in [("qa-api-tls", "agentos-api"), ("qa-gate-tls", "qa-gate")]:
        data = t.secret(name)
        cert = x509.load_pem_x509_certificate(data["tls.crt"].encode())
        cert.verify_directly_issued_by(authority)
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        if f"{svc}.{t.ns}.svc" not in san.get_values_for_type(x509.DNSName):
            raise ValueError("Wrong certificate name")


def prepare(t, base, runtime):
    controlled(t)
    base["model"].update(name="fixture", url="http://127.0.0.1:8090/v1")
    t.create(
        "Secret",
        "qa-alice",
        stringData={"AGENTOS_USER": "alice", "AGENTOS_PASSWORD": secrets.token_urlsafe(24)},
    )
    t.create("Secret", "qa-owner", stringData=t.secret("qa-bootstrap"))
    t.create(
        "ConfigMap",
        "qa-scripts",
        data={f: (HERE / f).read_text() for f in ["fixture.py", "loopback.py"]},
    )
    t.service("qa-fixture", 8090)
    spec = {
        "automountServiceAccountToken": False,
        "volumes": [{"name": "scripts", "configMap": {"name": "qa-scripts"}}],
        "containers": [
            {
                "name": "fixture",
                "image": t.image,
                "imagePullPolicy": "Never",
                "command": ["python", "/qa/fixture.py"],
                "readinessProbe": {"tcpSocket": {"port": 8090}, "periodSeconds": 2},
                "volumeMounts": [{"name": "scripts", "mountPath": "/qa", "readOnly": True}],
            }
        ],
    }
    if t.info["mode"] == "managed":
        tls(t, spec)
    t.create("Pod", "qa-fixture", spec=spec)
    t.kube("wait", "--for=condition=Ready", "pod/qa-fixture", "--timeout=60s")
    faults(t, runtime)


def faults(t, runtime):
    for name, overrides in {
        "empty-db": {"AGENTOS_DB": ""},
        "empty-key": {"AGENTOS_CREDENTIAL_KEY": ""},
        "invalid-key": {"AGENTOS_CREDENTIAL_KEY": secrets.token_hex(12)},
        "missing-key": {"AGENTOS_CREDENTIAL_KEY": None},
        "db-offline": {"AGENTOS_DB": runtime["AGENTOS_DB"].replace(":5432/", ":1/")},
        "conflicting-path": {
            "AGENTOS_DB": runtime["AGENTOS_DB"] + "?options=-csearch_path%3Dtest_other"
        },
    }.items():
        secret = "qa-" + name
        t.create(
            "Secret",
            secret,
            stringData={k: v for k, v in (runtime | overrides).items() if v is not None},
        )
        (t.folder / (name + ".yaml")).write_text(json.dumps({"runtimeSecret": secret}))
    t.create(
        "Secret", "qa-empty-password", stringData={"AGENTOS_USER": "owner", "AGENTOS_PASSWORD": ""}
    )
    for name, obj in {
        "empty-password": {"bootstrap": {"existingSecret": "qa-empty-password"}},
        "public-schema": {"db": {"schema": "public"}},
        "fail-after-seed": {"model": {"existingSecret": "qa-absent"}, "metricsSecret": "qa-absent"},
        "ingress": {
            "ingress": {
                "enabled": True,
                "host": t.ns + ".agentos.test",
                "tlsSecret": "qa-ingress",
                "trustedProxyCIDRs": [],
            }
        },
    }.items():
        (t.folder / (name + ".yaml")).write_text(json.dumps(obj))


# PID 1 ignores SIGSTOP and SIGKILL from its own namespace. Keep the real CLI
# and SIGTERM path, with two explicit signals only in the synthetic standalone Pod.
FAULT_ENTRYPOINT = """import os, signal, time
from agentos.main import main
signal.signal(signal.SIGUSR1, lambda *_: time.sleep(110))
signal.signal(signal.SIGUSR2, lambda *_: os._exit(137))
main()
"""


def attach(t):
    """Add the loopback relay only to owned synthetic workloads. Keep the chart clean."""
    controlled(t)
    patch = {
        "spec": {
            "template": {
                "spec": {
                    "volumes": [{"name": "fixture", "configMap": {"name": "qa-scripts"}}],
                    "containers": [
                        {
                            "name": "relay",
                            "image": t.image,
                            "imagePullPolicy": "Never",
                            "command": ["python", "/qa/loopback.py"],
                            "securityContext": {
                                "allowPrivilegeEscalation": False,
                                "capabilities": {"drop": ["ALL"]},
                            },
                            "volumeMounts": [
                                {"name": "fixture", "mountPath": "/qa", "readOnly": True}
                            ],
                        }
                    ],
                }
            }
        }
    }
    for name in [
        "agentos-api",
        *(
            ["agentos-worker-qa-a", "agentos-worker-qa-b"]
            if t.info["mode"] == "managed"
            else ["agentos-worker"]
        ),
    ]:
        t.guard()
        obj = t.get("deployment", name)
        existing = obj["spec"]["template"]["spec"]["containers"]
        standalone = name == "agentos-worker"
        app_container_name = "api" if name == "agentos-api" else "worker"
        relay_env = [
            {"name": "AGENTOS_MODEL_ALLOWED_HOSTS", "value": "127.0.0.1:8090"},
            {"name": "AGENTOS_MCP_ALLOWED_HOSTS", "value": "127.0.0.1:8090"},
        ]
        app_patch = {"name": app_container_name, "env": relay_env}
        if standalone:
            app_patch["command"] = ["python", "-c", FAULT_ENTRYPOINT]
        containers_patch = [patch["spec"]["template"]["spec"]["containers"][0], app_patch]
        cur_patch = {
            "metadata": {"resourceVersion": obj["metadata"]["resourceVersion"]},
            "spec": {
                "template": {
                    "spec": {
                        "volumes": patch["spec"]["template"]["spec"]["volumes"],
                        "containers": containers_patch,
                    }
                }
            },
        }
        has_allowlist = any(
            c["name"] == app_container_name
            and any(e.get("name") == "AGENTOS_MODEL_ALLOWED_HOSTS" for e in c.get("env", []))
            for c in existing
        )
        if (
            not any(c["name"] == "relay" for c in existing)
            or not has_allowlist
            or (standalone and not any(FAULT_ENTRYPOINT in c.get("command", []) for c in existing))
        ):
            t.kube("patch", "deployment", name, "--type=strategic", "-p", json.dumps(cur_patch))
        t.kube("rollout", "status", "deployment/" + name, "--timeout=100s")


@contextmanager
def connection(t, user="owner"):
    controlled(t)
    managed = t.info["mode"] == "managed"
    scheme = "https" if managed else "http"
    ca = ssl.create_default_context(cafile=str(t.folder / "ca.crt")) if managed else True
    with subprocess.Popen(
        [
            "kubectl",
            "--context",
            "minikube",
            "-n",
            t.ns,
            "port-forward",
            "--address",
            "127.0.0.1",
            "service/agentos-api",
            ":5184",
        ],
        text=True,
        stdout=subprocess.PIPE,
    ) as port:
        try:
            port_id = int(port.stdout.readline().split("127.0.0.1:")[1].split()[0])
            with httpx.Client(
                base_url=f"{scheme}://127.0.0.1:{port_id}",
                trust_env=False,
                verify=ca,
                headers={"X-Workspace-Request": "1"},
                timeout=30,
            ) as client:
                if user:
                    auth = t.secret("qa-" + user)
                    client.post(
                        "/api/login", json={"username": user, "password": auth["AGENTOS_PASSWORD"]}
                    ).raise_for_status()
                yield client
        finally:
            port.terminate()


def seed(t):
    controlled(t)
    t.preflight()
    attach(t)
    if "alice" not in t.sql(f"SELECT username FROM {t.schema}.users").splitlines():
        t.guard()
        program = "import os,sys;os.environ['AGENTOS_MEMBER_PASSWORD']=sys.stdin.read();os.execlp('agentos','agentos','add-member','alice')"
        subprocess.run(
            [
                "kubectl",
                "--context",
                "minikube",
                "-n",
                t.ns,
                "exec",
                "-i",
                "deployment/agentos-api",
                "-c",
                "api",
                "--",
                "python",
                "-c",
                program,
            ],
            input=t.secret("qa-alice")["AGENTOS_PASSWORD"],
            text=True,
            check=True,
        )
    with connection(t) as client:
        if t.sql(f"SELECT count(*) FROM {t.schema}.model_connections") != "1":
            client.post(
                "/api/model-connections",
                json={
                    "name": "Fixture",
                    "base_url": "http://127.0.0.1:8090/v1",
                    "model": "fixture",
                    "api_key": secrets.token_hex(24),
                    "default": True,
                },
            ).raise_for_status()
        servers = client.get("/api/mcp/servers").raise_for_status().json()
        if not servers:
            server = (
                client.post(
                    "/api/mcp/servers",
                    json={
                        "name": "QA Marker",
                        "url": "http://127.0.0.1:8090/mcp",
                        "auth": "anonymous",
                    },
                )
                .raise_for_status()
                .json()
            )
        else:
            server = servers[0]
        client.post("/api/mcp/servers/" + server["id"] + "/refresh").raise_for_status()
        marker = next(
            tool
            for tool in client.get("/api/tools").json()["definitions"]
            if tool["name"] == "record_marker"
        )
        existing = {a["name"] for a in client.get("/api/agents").json()}
        for role in ("Architect", "Security Reviewer", "Perf Reviewer"):
            if role not in existing:
                client.post(
                    "/api/agents",
                    json={
                        "name": role,
                        "instructions": role + " for isolated QA.",
                        "tools": [marker["id"]] if role == "Perf Reviewer" else [],
                    },
                ).raise_for_status()
    print("Created member, model and role-specific tool binding")


def control(t, mode=""):
    controlled(t)
    if mode not in {
        "",
        "slow",
        "drain",
        "parallel",
        "unknown-write",
        "pending",
        "export",
        "checkpoint",
        "hold:qa-a",
        "hold:qa-b",
        *(f"qa-a:{op}:{status}" for op in ("register", "heartbeat") for status in (500, 503)),
    }:
        raise ValueError("Invalid scenario")
    t.get("pod", "qa-fixture")
    t.kube(
        "exec",
        "qa-fixture",
        "--",
        "python",
        "-c",
        "from pathlib import Path;import sys;p=Path('/tmp/next');p.write_text(sys.argv[1]);p.replace('/tmp/control')",
        mode,
    )
