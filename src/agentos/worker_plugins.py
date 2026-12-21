"""VM Worker wheel installation and the authenticated distribution client."""

import asyncio
import hashlib
import json
import logging
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

import httpx

from .deployment import deployed
from .store import RESERVED_TOOL_NAMES, WEB_SEARCH, Row, uid

LOG = logging.getLogger(__name__)
HOST = Path(__file__).with_name("plugin_host.py")
VENV_PYTHON = Path("venv/Scripts/python.exe" if sys.platform == "win32" else "venv/bin/python")


def run_host(python: Path, request: Row) -> Row:
    process = subprocess.run(
        [python, "-I", HOST], input=json.dumps(request), text=True, capture_output=True, check=False
    )
    if process.returncode:
        raise ValueError("Plugin interpreter exited before returning a result")
    response: Row = json.loads(process.stdout)
    if "error" in response:
        raise ValueError(response["error"])
    return response


def install_and_inspect(root: Path, filename: str, data: bytes, package: str) -> list[Row]:
    root.mkdir(parents=True, exist_ok=True)
    env = root / "venv"
    python = root / VENV_PYTHON
    # A replacement process with the same Worker ID can encounter its predecessor's install.
    with (root / "install.lock").open("a") as lock:
        if sys.platform == "win32":
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            fcntl.flock(lock, fcntl.LOCK_EX)
        marker = root / "installed"
        if not marker.exists():
            wheel = root / filename
            wheel.write_bytes(data)
            commands = [
                ("environment creation", [sys.executable, "-I", "-m", "venv", str(env)]),
                (
                    "wheel installation",
                    [
                        str(python),
                        "-I",
                        "-m",
                        "pip",
                        "--disable-pip-version-check",
                        "--no-input",
                        "install",
                        "--force-reinstall",
                        str(wheel),
                    ],
                ),
            ]
            for stage, command in commands:
                process = subprocess.run(command, capture_output=True, check=False)
                if process.returncode:
                    detail = f"exit {process.returncode}"
                    if b"not a supported wheel" in process.stderr:
                        detail = "incompatible wheel for this Python or platform"
                    elif b"No matching distribution" in process.stderr:
                        detail = "a required distribution is unavailable"
                    raise ValueError(f"Plugin {stage} failed ({detail})")
        try:
            tools: list[Row] = run_host(python, {"package": package})["result"]
        except (OSError, ValueError):
            marker.unlink(missing_ok=True)
            raise
        marker.touch()
    return tools


class WorkerPlugins:
    def __init__(self, root: Path, *, legacy_search_digest: str | None = None):
        self.root = root.resolve()
        self.legacy_search_digest = legacy_search_digest
        self.definitions: dict[str, Row] = {}
        self.locations: dict[str, tuple[str, str]] = {}

    async def load(self, digest: str, filename: str, data: bytes) -> list[Row]:
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("Wheel digest does not match release")
        if Path(filename).name != filename or not filename.endswith(".whl"):
            raise ValueError("Invalid wheel filename")
        package = filename.split("-", 1)[0]
        definitions = await asyncio.to_thread(
            install_and_inspect, self.root / digest, filename, data, package
        )
        for definition in definitions:
            name = definition["id"]
            legacy = name == WEB_SEARCH and digest == self.legacy_search_digest
            if (name in RESERVED_TOOL_NAMES and not legacy) or (
                name in self.locations and self.locations[name][0] != digest
            ):
                raise ValueError(f"Tool ID already registered: {name}")
        for definition in definitions:
            name = definition["id"]
            self.locations[name] = (digest, package)
            self.definitions[name] = definition
        return definitions

    def discard(self, digest: str) -> None:
        for name, (loaded, _) in self.locations.copy().items():
            if loaded == digest:
                del self.locations[name]
                del self.definitions[name]

    async def call(self, name: str, args: Row) -> object:
        digest, package = self.locations[name]
        reply = await asyncio.to_thread(
            run_host,
            self.root / digest / VENV_PYTHON,
            {"package": package, "tool": name, "args": args},
        )
        return reply["result"]


class WorkerService:
    def __init__(
        self, http: httpx.AsyncClient, plugins: WorkerPlugins, url: str, worker_id: str, token: str
    ):
        if not re.fullmatch(r"[a-zA-Z0-9_.-]+", worker_id) or worker_id in (".", "..") or not token:
            raise ValueError("Set a stable AGENTOS_WORKER_ID and AGENTOS_WORKER_TOKEN")
        self.http = http
        self.plugins = plugins
        self.base = f"{url.rstrip('/')}/api/worker/{quote(worker_id, safe='')}"
        self.headers = {"Authorization": f"Bearer {token}"}
        self.instance = uid()
        self.worker_id = worker_id
        self.eligible = False
        self.last_response = float("-inf")

    def can_work(self) -> bool:
        return self.eligible and time.monotonic() - self.last_response < 10

    async def post(self, action: str, **fields: object) -> Row:
        response = await self.http.post(
            f"{self.base}/{action}",
            headers=self.headers,
            json={"instance_id": self.instance, **fields},
        )
        response.raise_for_status()
        result: Row = response.json()
        return result

    async def install(self, release: Row) -> None:
        digest = release["digest"]
        report: Row = {"digest": digest, "attempt": release["attempt"], "tools": []}
        try:
            while True:
                try:
                    response = await self.http.get(
                        f"{self.base}/wheels/{digest}",
                        params={"instance_id": self.instance},
                        headers=self.headers,
                    )
                    response.raise_for_status()
                    break
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code < 500 or not deployed():
                        raise
                except httpx.TransportError:
                    if not deployed():
                        raise
                self.eligible = False
                await asyncio.sleep(1)
            report["tools"] = await self.plugins.load(digest, release["filename"], response.content)
        except httpx.HTTPError as exc:
            report["error"] = f"Wheel download failed ({type(exc).__name__})"
        except (ValueError, OSError) as exc:
            report["error"] = str(exc)
        # The API may publish before the response reaches us. Keep the verified mappings
        # callable, and settle this attempt before installing another package with the same IDs.
        while True:
            try:
                receipt = await self.post("report", **report)
                break
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code < 500:
                    raise
            except httpx.TransportError:
                pass
            self.eligible = False
            await asyncio.sleep(1)
        if report["tools"] and not receipt["accepted"]:
            self.plugins.discard(digest)

    async def serve(self, stop: asyncio.Event) -> None:
        registered = False
        installation: asyncio.Task[None] | None = None
        try:
            while not stop.is_set():
                try:
                    if installation is not None and installation.done():
                        completed, installation = installation, None
                        await completed
                    state = await self.post("heartbeat" if registered else "register")
                    registered = True
                    self.eligible = state["eligible"]
                    self.last_response = time.monotonic()
                    if installation is None and state["releases"]:
                        installation = asyncio.create_task(self.install(state["releases"][0]))
                except httpx.TransportError as exc:
                    self.eligible = False
                    LOG.warning("Worker distribution unavailable (%s)", type(exc).__name__)
                except httpx.HTTPStatusError as exc:
                    self.eligible = False
                    if exc.response.status_code == 409:
                        # A replacement process or a drain has revoked this instance.
                        self.eligible = False
                        registered = False
                        stop.set()
                        break
                    if exc.response.status_code < 500:
                        raise
                    LOG.warning("Worker distribution temporarily unavailable")
                try:
                    await asyncio.wait_for(stop.wait(), timeout=1.0)
                except TimeoutError:
                    pass
        finally:
            self.eligible = False
            try:
                if registered:
                    try:
                        await self.post("drain")
                    except httpx.HTTPError:
                        LOG.warning("Unable to report drain")
            finally:
                if installation is not None:
                    installation.cancel()
                    await asyncio.gather(installation, return_exceptions=True)
