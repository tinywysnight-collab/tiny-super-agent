"""Local minikube operator. No credentials in arguments, values, logs or state."""

import base64
import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path
from uuid import UUID

import yaml
from cryptography.fernet import Fernet

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from deploy.minikube import checks, fixtures
from scripts.release import node_manifest, run

SLOTS = tuple(f"test-{i}" for i in range(1, 11))
DB = "agentos_test"
LABEL = "agentos.io/trial"
LOCK = "agentos-reservation"
READER = "agentos-traefik-reader"
CONTEXT = "minikube"
KUBE = ["kubectl", "--context", CONTEXT]
HERE = Path(__file__).resolve().parent


def require(ok, message):
    if not ok:
        raise ValueError(message)


def application_image(obj, role):
    containers = obj["spec"]["template"]["spec"]["containers"]
    images = [c["image"] for c in containers if c["name"] == role]
    require(len(images) == 1, "Missing or ambiguous application container")
    return images[0]


def validate_slot(ctx, ns, database):
    require(ctx == CONTEXT and ns in SLOTS and database == DB, "Unsafe test target")


def runtime_result(handler, success):
    if handler is None:
        return "skip"
    return "pass" if handler == "runsc" and success else "fail"


def profile():
    require(
        os.environ.get("PROFILE") == CONTEXT
        and run("kubectl", "config", "current-context") == CONTEXT,
        "Wrong context",
    )
    state = json.loads(run("minikube", "-p", CONTEXT, "status", "-o", "json"))
    require(
        state["Name"] == CONTEXT
        and state["APIServer"] == "Running"
        and state["Kubeconfig"] == "Configured",
        "Wrong profile or stale kubeconfig",
    )


def ensure_namespaces():
    for ns in (*SLOTS, "dev", "uat"):
        if not run(*KUBE, "get", "namespace", ns, "--ignore-not-found", "-o", "name"):
            run(*KUBE, "create", "namespace", ns)
        obj = json.loads(run(*KUBE, "get", "namespace", ns, "-o", "json"))
        require(obj["status"]["phase"] == "Active", "Inactive namespace")
        print(ns, obj["metadata"]["uid"])


def persistent_reader(ns: str) -> bool:
    """Only the operator's permanent Helm binding can coexist with an empty slot."""
    binding = json.loads(run(*KUBE, "-n", ns, "get", "rolebinding", READER, "-o", "json"))
    meta = binding["metadata"]
    labels = meta.get("labels", {})
    annotations = meta.get("annotations", {})
    return (
        meta.get("name") == READER
        and meta.get("namespace") == ns
        and not meta.get("ownerReferences")
        and not meta.get("deletionTimestamp")
        and LABEL not in labels
        and labels.get("app.kubernetes.io/managed-by") == "Helm"
        and annotations.get("meta.helm.sh/release-name") == "traefik"
        and annotations.get("meta.helm.sh/release-namespace") == "traefik"
        and binding.get("roleRef")
        == {"apiGroup": "rbac.authorization.k8s.io", "kind": "ClusterRole", "name": READER}
        and binding.get("subjects")
        == [{"kind": "ServiceAccount", "name": "traefik", "namespace": "traefik"}]
    )


def empty(ns: str) -> bool:
    validate_slot(CONTEXT, ns, DB)
    objects = run(
        *KUBE,
        "-n",
        ns,
        "get",
        "all,cm,secret,pvc,ingress,serviceaccount,role,rolebinding,networkpolicy,"
        "resourcequota,limitrange,pdb,lease,endpointslice",
        "-o",
        "name",
    )
    occupants = set(objects.splitlines()) - {"configmap/kube-root-ca.crt", "serviceaccount/default"}
    if not occupants:
        return True
    reader = f"rolebinding.rbac.authorization.k8s.io/{READER}"
    return occupants == {reader} and persistent_reader(ns)


def write(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n")


def send(args, payload):
    # Never replay the body of a rejected Secret.
    result = subprocess.run(
        args, check=False, input=json.dumps(payload), text=True, capture_output=True
    )
    if result.returncode:
        raise ValueError("Kubernetes operation refused for " + payload["kind"])
    return result.stdout


class Trial:
    def __init__(self):
        env = os.environ
        self.id = env["TRIAL"]
        require(
            str(UUID(self.id)) == self.id and env["REL"] == "agentos", "Invalid trial or release"
        )
        self.schema = "test_" + UUID(self.id).hex
        self.folder = Path(env["OUT"]) / "trials" / self.id
        self.state = self.folder / "state.json"
        self.bundle = Path(env["BUNDLE_A"]).resolve() / "release.json"
        self.image = env["IMAGE"]
        self.labels = {LABEL: self.id}
        self.ns = env.get("NS", "")

    def kube(self, *args):
        return run(*KUBE, "-n", self.ns, *args)

    def get(self, kind, name):
        obj = json.loads(self.kube("get", kind, name, "-o", "json"))
        require(obj["metadata"].get("labels", {}).get(LABEL) == self.id, "Foreign object")
        return obj

    def reserve(self, ns=None):
        require(not self.ns and not self.state.exists(), "Unset NS and use a new trial")
        self.folder.mkdir(parents=True, exist_ok=True)
        for target in [ns] if ns else SLOTS:
            validate_slot(CONTEXT, target, DB)
            if not empty(target):
                continue
            lock = {
                "apiVersion": "v1",
                "kind": "ConfigMap",
                "metadata": {"name": LOCK, "labels": self.labels},
                "data": {"trial": self.id},
            }
            result = subprocess.run(
                [*KUBE, "-n", target, "create", "-f", "-", "-o", "json"],
                check=False,
                input=json.dumps(lock),
                text=True,
                capture_output=True,
            )
            if result.returncode:
                if "AlreadyExists" in result.stderr:
                    continue
                raise ValueError("Reservation failed")
            self.ns = target
            self.info = {
                "namespace": target,
                "database": DB,
                "schema": self.schema,
                "uid": json.loads(result.stdout)["metadata"]["uid"],
                "image": self.image,
                "bundle": str(self.bundle),
                "owned": {},
            }
            write(self.state, self.info)
            (self.folder / "namespace").write_text(target + "\n")
            self.guard()
            print(target, self.info["uid"])
            return
        raise ValueError("Test slot busy or pool exhausted")

    def guard(self):
        self.info = json.loads(self.state.read_text())
        validate_slot(CONTEXT, self.ns, self.info["database"])
        require(
            self.ns == self.info["namespace"]
            and self.schema == self.info["schema"]
            and self.image == self.info["image"]
            and self.info["bundle"] == str(self.bundle),
            "Mismatched reservation inputs",
        )
        lock = self.get("configmap", LOCK)
        require(
            self.info["uid"] == lock["metadata"]["uid"] and lock["data"]["trial"] == self.id,
            "Stale reservation",
        )

    def create(self, kind, name, **fields):
        self.guard()
        obj = dict(
            apiVersion="v1",
            kind=kind,
            metadata={"name": name, "labels": {**self.labels, "app": name}},
            **fields,
        )
        uid = send(
            [*KUBE, "-n", self.ns, "create", "-f", "-", "-o", "jsonpath={.metadata.uid}"], obj
        )
        self.info["owned"][kind + "/" + name] = uid
        write(self.state, self.info)

    def secret(self, name):
        return {
            k: base64.b64decode(v).decode() for k, v in self.get("secret", name)["data"].items()
        }

    def service(self, name, port):
        self.create(
            "Service",
            name,
            spec={
                "selector": {**self.labels, "app": name},
                "ports": [{"port": port, "targetPort": port}],
            },
        )

    def sql(self, query):
        return self.kube(
            "exec",
            "qa-db",
            "--",
            "psql",
            "-X",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            "postgres",
            "-d",
            DB,
            "-Atc",
            query,
        )

    def prepare(self, *flags):
        require(flags in [(), ("--real-model",), ("--managed",)], "Select one trial type")
        self.preflight()
        require(not self.info["owned"], "Already provisioned or incomplete. Inspect and clean up.")
        real = "--real-model" in flags
        if real:
            key = Path(os.environ["AGENTOS_MODEL_KEY_FILE"]).read_text().strip()
            require(bool(key) and "\n" not in key, "Missing single-line model credential")
        else:
            key = secrets.token_hex(24)
        self.info["mode"] = "real" if real else ("managed" if flags else "fixture")
        write(self.state, self.info)
        password = secrets.token_hex(24)
        runtime = {
            "AGENTOS_DB": f"postgresql://postgres:{password}@qa-db:5432/{DB}",
            "AGENTOS_CREDENTIAL_KEY": Fernet.generate_key().decode(),
        }
        self.create("Secret", "qa-postgres", stringData={"POSTGRES_PASSWORD": password})
        self.create("Secret", "qa-runtime", stringData=runtime)
        self.create(
            "Secret",
            "qa-bootstrap",
            stringData={"AGENTOS_USER": "owner", "AGENTOS_PASSWORD": secrets.token_urlsafe(24)},
        )
        self.create("Secret", "qa-model", stringData={"AGENTOS_MODEL_KEY": key})
        self.create(
            "PersistentVolumeClaim",
            "qa-db",
            spec={
                "accessModes": ["ReadWriteOnce"],
                "storageClassName": "standard",
                "resources": {"requests": {"storage": "1Gi"}},
            },
        )
        self.service("qa-db", 5432)
        self.create("Pod", "qa-db", spec=yaml.safe_load((HERE / "postgres.yaml").read_text()))
        self.kube("wait", "--for=condition=Ready", "pod/qa-db", "--timeout=120s")
        require(self.sql("SELECT current_database()") == DB, "Unexpected database")
        base = {
            "image": {"ref": self.image},
            "db": {"database": DB, "schema": self.schema},
            "runtimeSecret": "qa-runtime",
            "trial": self.id,
            "model": {"existingSecret": "qa-model"},
        }
        if not real:
            fixtures.prepare(self, base, runtime)
        write(self.folder / "base.yaml", base)
        write(
            self.folder / "seed.yaml",
            {"bootstrap": {"enabled": True, "existingSecret": "qa-bootstrap"}},
        )
        self.info["prepared"] = True
        write(self.state, self.info)
        self.preflight()
        print("Prepared", self.ns, self.schema, self.info["mode"])

    def preflight(self):
        self.guard()
        selected = node_manifest(self.bundle)
        require(selected["image"] == self.image, "Unexpected build")
        if not self.info.get("prepared"):
            return
        base = json.loads((self.folder / "base.yaml").read_text())
        require(
            base["db"] == {"database": DB, "schema": self.schema}
            and base["trial"] == self.id
            and base["image"]["ref"] == self.image
            and base["runtimeSecret"] == "qa-runtime",
            "Wrong overlay",
        )
        password = self.secret("qa-postgres")["POSTGRES_PASSWORD"]
        require(
            self.secret("qa-runtime")["AGENTOS_DB"]
            == f"postgresql://postgres:{password}@qa-db:5432/{DB}",
            "Unsafe database URL",
        )
        for kind in ["Pod", "Service"]:
            obj = self.get(kind, "qa-db")
            require(
                obj["metadata"]["uid"] == self.info["owned"][kind + "/qa-db"], "Database changed"
            )
        require(self.sql("SELECT current_database()") == DB, "Unexpected database")
        if self.info["mode"] == "managed":
            fixtures.check_managed(self)
        if self.kube("get", "deployment", "agentos-api", "--ignore-not-found", "-o", "name"):
            self.compatibility()

    def status(self):
        self.guard()
        print(self.kube("get", "pod", "-l", LABEL + "=" + self.id, "-o", "wide"))
        if "Pod/qa-fixture" in self.info["owned"]:
            print(
                self.kube(
                    "exec",
                    "qa-fixture",
                    "--",
                    "python",
                    "-c",
                    "from pathlib import Path;p=Path('/tmp/events');print(''.join(p.read_text().splitlines(True)[-12:]) if p.exists() else '')",
                )
            )
        if not self.info.get("prepared") or self.info.get("offline"):
            return
        if self.sql(f"SELECT to_regclass('{self.schema}.agentos_schema_version')"):
            print(
                self.sql(
                    f"SELECT generation,state,origin FROM {self.schema}.agentos_schema_version"
                )
            )
            for table in ["workspaces", "users", "tasks", "runs", "model_calls"]:
                if self.sql(f"SELECT to_regclass('{self.schema}.{table}')"):
                    print(table, self.sql(f"SELECT count(*) FROM {self.schema}.{table}"))

    def helm(self, *args):
        return run("helm", *args, "--kube-context", CONTEXT, "-n", self.ns)

    def compatibility(self):
        live = self.get("deployment", "agentos-api")
        image = application_image(live, "api")
        manifests = [
            node_manifest(Path(path))
            for path in dict.fromkeys([str(self.bundle), self.info.get("other", str(self.bundle))])
        ]
        require(image in {item["image"] for item in manifests}, "Unknown live image")
        marker = self.sql(f"SELECT generation,state FROM {self.schema}.agentos_schema_version")
        for item in manifests:
            require(
                item["revision"] == manifests[0]["revision"]
                and item["supportedSchemaGenerations"] == [1]
                and item["schemaGeneration"] == 1
                and marker == "1|ready",
                "Incompatible release",
            )
        values = json.loads(self.helm("get", "values", "agentos", "-o", "json"))
        require(
            values["trial"] == self.id
            and values["db"] == {"schema": self.schema, "database": DB}
            and values["image"]["ref"] == image,
            "Foreign release",
        )

    def check_pair(self, path, revision=None):
        self.preflight()
        target = node_manifest(Path(path))
        if revision:
            require(revision.isdecimal(), "Invalid revision")
            stored = json.loads(
                self.helm("get", "values", "agentos", "--revision", revision, "-o", "json")
            )
            require(
                stored["image"]["ref"] == target["image"] and stored["trial"] == self.id,
                "Wrong rollback target",
            )
            rendered = self.helm("get", "hooks", "agentos", "--revision", revision)
            mode = "--check-only"
        else:
            chart = Path(path).parent / ("agentos-" + target["chartVersion"] + ".tgz")
            rendered = self.helm(
                "template",
                "agentos",
                str(chart),
                "-f",
                str(self.folder / "base.yaml"),
                "--set-string",
                "image.ref=" + target["image"],
                "--is-upgrade",
            )
            mode = "--require-ready"
        jobs = [obj for obj in yaml.safe_load_all(rendered) if obj and obj["kind"] == "Job"]
        require(
            any(
                c["args"] == ["init", mode]
                and c["image"] == target["image"]
                and "AGENTOS_PASSWORD" not in str(c)
                for job in jobs
                for c in job["spec"]["template"]["spec"]["containers"]
            ),
            "Missing compatibility hook",
        )
        if not revision:
            self.info["other"] = str(Path(path).resolve())
        self.compatibility()
        if not revision:
            write(self.folder / "b.yaml", {"image": {"ref": target["image"]}})
            write(self.state, self.info)
        print("Compatible", target["image"])

    def remove(self, kind, name, uid, *, wait=True):
        self.guard()
        obj = self.get(kind, name)
        require(obj["metadata"]["uid"] == uid, "UID changed")
        resource = {
            "Pod": "pods",
            "ConfigMap": "configmaps",
            "Secret": "secrets",
            "Service": "services",
            "PersistentVolumeClaim": "persistentvolumeclaims",
            "Job": "jobs",
        }[kind]
        api = "/apis/batch/v1" if kind == "Job" else "/api/v1"
        url = f"{api}/namespaces/{self.ns}/{resource}/{name}"
        send(
            [*KUBE, "delete", "--raw", url, "-f", "-"],
            {
                "apiVersion": "v1",
                "kind": "DeleteOptions",
                "preconditions": {"uid": uid},
                "propagationPolicy": "Foreground",
            },
        )
        if wait:
            self.kube("wait", "--for=delete", kind + "/" + name, "--timeout=100s")
        if kind + "/" + name in self.info["owned"]:
            del self.info["owned"][kind + "/" + name]
            write(self.state, self.info)

    def cleanup(self):
        self.guard()
        if self.info.get("prepared") and not self.info.get("cleaning"):
            self.preflight()
            self.info["cleaning"] = True
            write(self.state, self.info)
        if self.helm("list", "--all", "--filter", "^agentos$", "-q"):
            values = json.loads(self.helm("get", "values", "agentos", "-o", "json"))
            require(values["trial"] == self.id, "Foreign release")
            self.guard()
            self.helm("uninstall", "agentos", "--wait")
        self.clean_hooks()
        for key, uid in reversed(list(self.info["owned"].items())):
            kind, name = key.split("/")
            if self.kube("get", kind, name, "--ignore-not-found", "-o", "name"):
                self.remove(kind, name, uid)
        self.remove("ConfigMap", LOCK, self.info["uid"])
        print("Released", self.ns)

    def clean_hooks(self):
        self.guard()
        require(
            not self.helm("list", "--all", "--filter", "^agentos$", "-q"), "Release still present"
        )
        for job in json.loads(self.kube("get", "jobs", "-l", LABEL + "=" + self.id, "-o", "json"))[
            "items"
        ]:
            require(
                job["metadata"]["name"]
                in {"agentos-pre-install", "agentos-pre-upgrade", "agentos-pre-rollback"},
                "Unexpected hook",
            )
            self.remove("Job", job["metadata"]["name"], job["metadata"]["uid"])

    def retire(self):
        fixtures.controlled(self)
        self.preflight()
        self.remove("Secret", "qa-bootstrap", self.info["owned"]["Secret/qa-bootstrap"])

    def check_runtime(self, name, *flags):
        self.guard()
        require(
            flags in [(), ("--simulate-start-failure",)] and name in ("gvisor", "qa-no-such-class"),
            "Unknown runtime test",
        )
        obj = self.kube("get", "runtimeclass", name, "--ignore-not-found", "-o", "json")
        if not obj:
            print("skip", name, "unavailable")
            return
        handler = json.loads(obj)["handler"]
        require(handler == "runsc", "Refusing unexpected runtime")
        spec = {
            "runtimeClassName": name,
            "automountServiceAccountToken": False,
            "restartPolicy": "Never",
            "activeDeadlineSeconds": 45,
            "containers": [
                {
                    "name": "check",
                    "image": self.image,
                    "imagePullPolicy": "Never",
                    "command": ["/missing-qa-command"]
                    if flags
                    else ["python", "-c", "print('QA-RUNTIME-OK')"],
                }
            ],
        }
        self.create("Pod", "qa-runtime-check", spec=spec)
        try:
            for _ in range(50):
                pod = self.get("pod", "qa-runtime-check")
                phase = pod["status"]["phase"]
                if phase in ("Succeeded", "Failed"):
                    break
                time.sleep(1)
            ok = (
                phase == "Succeeded"
                and pod["spec"]["runtimeClassName"] == name
                and self.kube("logs", "qa-runtime-check") == "QA-RUNTIME-OK"
            )
            print(
                runtime_result(handler, ok),
                name,
                handler,
                phase,
                "QA-RUNTIME-OK" if ok else "no marker",
            )
            require(ok, "Runtime check failed")
        finally:
            self.remove("Pod", "qa-runtime-check", self.info["owned"]["Pod/qa-runtime-check"])

    def acceptance(self):
        self.preflight()
        require(self.info["mode"] == "real", "Use a clean real-model trial")
        env = {**os.environ, **self.secret("qa-bootstrap")}
        subprocess.run(
            ["uv", "run", "python", "tests/acceptance.py", "http://127.0.0.1:15184"],
            check=True,
            env=env,
        )


def main(action, *args):
    profile()
    if action == "ensure-namespaces":
        return ensure_namespaces()
    if action == "check-image":
        print(node_manifest(Path(args[0]))["imageID"])
        return
    if action == "check-reservations":
        require(args == ("--simulate-full",), "Use --simulate-full")
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "tests/test_kubernetes.py",
                "-k",
                "reservations or concurrent_slot",
            ],
            check=True,
        )
    trial = Trial()
    if action == "reserve":
        return trial.reserve(*args)
    trial.guard()
    commands = {
        "preflight": trial.preflight,
        "prepare": trial.prepare,
        "status": trial.status,
        "cleanup": trial.cleanup,
        "clean-failed-hooks": trial.clean_hooks,
        "retire-bootstrap": trial.retire,
        "check-runtime": trial.check_runtime,
        "check-upgrade": trial.check_pair,
        "check-rollback": trial.check_pair,
        "acceptance": trial.acceptance,
        "seed-members": lambda: fixtures.seed(trial),
        "attach": lambda: fixtures.attach(trial),
        "scenario": lambda mode: fixtures.control(trial, mode),
        "hold-plugin": lambda worker: fixtures.control(trial, "hold:" + worker),
        "check-managed-config": lambda *args: checks.managed_config(trial, *args),
        "check-managed-tls": lambda: checks.check_tls(trial),
        "check-managed-outage": lambda: checks.outage(trial),
        "check-redaction": lambda: checks.redaction(trial),
        "check-startup": lambda: checks.isolated(trial, "startup"),
        "check-incompatible": lambda a, b: checks.isolated(trial, "incompatible", a, b),
        "check-import": lambda: checks.isolated(trial, "import"),
        "check-access": lambda: checks.access(trial),
        "check-proxy": lambda: checks.proxy(trial),
        "stall-worker": lambda: checks.replace(trial, action="stall"),
        "interrupt-worker": lambda: checks.replace(trial, action="interrupt"),
        "terminate-worker": lambda: checks.replace(trial),
        "replace-managed": lambda worker: checks.replace(trial, worker),
        "drain-managed": lambda worker: checks.scale(trial, worker, 0),
        "db-online": lambda: checks.database(trial, True),
        "db-offline": lambda: checks.database(trial, False),
        "release": lambda: fixtures.control(trial),
    }
    require(action in commands, "Unknown operation")
    commands[action](*args)


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(
            str(error)
            if isinstance(error, ValueError)
            else "Preflight or command failed: " + type(error).__name__
        )
