"""VM Worker wheel installation and the authenticated distribution client."""

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from contextlib import suppress
from contextvars import ContextVar
from pathlib import Path
from typing import Any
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
INSTALL_TIMEOUT_SECONDS = 60.0
CALL_TIMEOUT_SECONDS = 30.0
MAX_HOST_CONCURRENCY = 4
DEFAULT_HOST_CPU_LIMIT: tuple[int, int] = (25, 30)
DEFAULT_HOST_MEMORY_LIMIT_BYTES = 512 * 1024 * 1024
HOST_CPU_LIMIT: tuple[int, int] = DEFAULT_HOST_CPU_LIMIT
HOST_MEMORY_LIMIT_BYTES = DEFAULT_HOST_MEMORY_LIMIT_BYTES
_HOST_SLOTS = threading.BoundedSemaphore(MAX_HOST_CONCURRENCY)
PLUGIN_DEADLINE: ContextVar[float | None] = ContextVar("plugin_deadline", default=None)


def protect_worker_environment() -> None:
    """Disallow same-UID ptrace and parent environment access on Linux plugin Workers."""
    if sys.platform == "linux":
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        pr_set_dumpable = 4
        if libc.prctl(pr_set_dumpable, 0, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), "Cannot protect plugin Worker environment")


def _scrubbed_env(*, include_system_path: bool = False) -> dict[str, str]:
    clean: dict[str, str] = {
        "PATH": os.environ.get("PATH", os.defpath) if include_system_path else os.defpath,
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
        "PYTHONUTF8": "1",
        "PYTHONNOUSERSITE": "1",
        "PIP_NO_INDEX": "1",
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
    }
    if sys.platform == "win32":
        for key in ("SYSTEMROOT", "TEMP", "TMP"):
            if val := os.environ.get(key):
                clean[key] = val
    else:
        clean["TMPDIR"] = "/tmp"
    return clean


def _kill_process_tree(proc: subprocess.Popen[Any] | asyncio.subprocess.Process) -> None:
    if sys.platform != "win32":
        with suppress(ProcessLookupError, PermissionError, OSError):
            os.killpg(proc.pid, signal.SIGKILL)
    with suppress(ProcessLookupError, OSError):
        proc.kill()


class PluginQueueTimeout(ValueError):
    """The deadline expired before the host could start any plugin code."""


async def run_host(python: Path, request: Row, *, timeout: float | None = None) -> Row:
    if timeout is None:
        dl = PLUGIN_DEADLINE.get()
        limit = (
            CALL_TIMEOUT_SECONDS
            if dl is None
            else min(CALL_TIMEOUT_SECONDS, dl - time.monotonic())
        )
    else:
        limit = min(CALL_TIMEOUT_SECONDS, timeout)
    if limit <= 0:
        raise PluginQueueTimeout("Plugin call timed out")
    acquired = False
    try:
        async with asyncio.timeout(limit):
            # Keep one process-wide cap across event loops, including wheel inspection.
            while not _HOST_SLOTS.acquire(blocking=False):
                await asyncio.sleep(0.02)
            acquired = True
            try:
                proc = await asyncio.create_subprocess_exec(
                    str(python.absolute()), "-I", str(HOST),
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                    cwd=python.parent,
                    env=_scrubbed_env(),
                    start_new_session=(sys.platform != "win32"),
                )
                try:
                    max_stdout = 4 * 1024 * 1024
                    payload = json.dumps(request).encode()
                    if not isinstance(getattr(proc, "stdout", None), asyncio.StreamReader):
                        raw_out, _ = await proc.communicate(payload)
                        stdout = bytes(raw_out) if isinstance(raw_out, (bytes, bytearray)) else b""
                        if len(stdout) > max_stdout:
                            raise ValueError("Plugin subprocess output exceeded 4 MiB limit")
                    else:
                        assert proc.stdin is not None and proc.stdout is not None
                        proc.stdin.write(payload)
                        await proc.stdin.drain()
                        proc.stdin.close()
                        chunks: list[bytes] = []
                        total_out = 0
                        while True:
                            piece = await proc.stdout.read(65536)
                            if not piece:
                                break
                            total_out += len(piece)
                            if total_out > max_stdout:
                                _kill_process_tree(proc)
                                with suppress(Exception):
                                    await asyncio.wait_for(asyncio.shield(proc.wait()), timeout=0.5)
                                raise ValueError("Plugin subprocess output exceeded 4 MiB limit")
                            chunks.append(piece)
                        await proc.wait()
                        stdout = b"".join(chunks)
                except BaseException:
                    _kill_process_tree(proc)
                    if isinstance(getattr(proc, "stdout", None), asyncio.StreamReader):
                        with suppress(Exception):
                            await asyncio.wait_for(asyncio.shield(proc.wait()), timeout=0.5)
                    raise
            finally:
                _HOST_SLOTS.release()
    except TimeoutError:
        if not acquired:
            raise PluginQueueTimeout("Plugin call timed out") from None
        raise ValueError("Plugin call timed out") from None
    if proc.returncode:
        raise ValueError("Plugin interpreter exited before returning a result")
    response: Row = json.loads(stdout)
    if "error" in response:
        raise ValueError(response["error"])
    return response


def _host_module_cmd(interpreter: Path, module: str, *args: str) -> list[str]:
    cmd = [str(interpreter), "-I", str(HOST)]
    if HOST_CPU_LIMIT != DEFAULT_HOST_CPU_LIMIT:
        cmd.extend(["--cpu-limit", f"{HOST_CPU_LIMIT[0]},{HOST_CPU_LIMIT[1]}"])
    if HOST_MEMORY_LIMIT_BYTES != DEFAULT_HOST_MEMORY_LIMIT_BYTES:
        cmd.extend(["--memory-limit", str(HOST_MEMORY_LIMIT_BYTES)])
    cmd.extend(["--run-module", module, *args])
    return cmd


def _install_commands(env: Path, python: Path, wheel: Path) -> list[tuple[str, list[str]]]:
    return [
        ("environment creation", _host_module_cmd(Path(sys.executable), "venv", str(env))),
        (
            "wheel installation",
            _host_module_cmd(
                python,
                "pip",
                "--disable-pip-version-check",
                "--no-input",
                "--no-cache-dir",
                "install",
                "--no-deps",
                "--no-index",
                "--force-reinstall",
                str(wheel),
            ),
        ),
        ("dependency check", _host_module_cmd(python, "pip", "check")),
    ]


def _acquire_install_lock(lock_file: Any, deadline: float) -> None:
    while True:
        try:
            if sys.platform == "win32":
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ValueError("Plugin installation failed (timeout)") from None
            time.sleep(min(0.02, remaining))


def _release_install_lock(lock_file: Any) -> None:
    with suppress(OSError):
        if sys.platform == "win32":
            lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(lock_file, fcntl.LOCK_UN)


def _acquire_host_slot_sync(deadline: float, label: str) -> None:
    while not _HOST_SLOTS.acquire(blocking=False):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ValueError(f"Plugin {label} failed (timeout)")
        time.sleep(min(0.02, remaining))


def install_and_inspect(root: Path, filename: str, data: bytes, package: str) -> list[Row]:
    deadline = time.monotonic() + INSTALL_TIMEOUT_SECONDS
    root.mkdir(parents=True, exist_ok=True)
    env = root / "venv"
    python = root / VENV_PYTHON
    # A replacement process with the same Worker ID can encounter its predecessor's install.
    with (root / "install.lock").open("a") as lock:
        _acquire_install_lock(lock, deadline)
        try:
            marker = root / "installed"
            if not marker.exists():
                wheel = root / filename
                wheel.write_bytes(data)
                commands = _install_commands(env, python, wheel)
                install_env = _scrubbed_env(include_system_path=True)
                try:
                    for stage, command in commands:
                        label = "wheel installation" if stage == "dependency check" else stage
                        if deadline - time.monotonic() <= 0:
                            raise ValueError(f"Plugin {label} failed (timeout)")
                        _acquire_host_slot_sync(deadline, label)
                        try:
                            remaining = deadline - time.monotonic()
                            if remaining <= 0:
                                raise ValueError(f"Plugin {label} failed (timeout)")
                            proc = subprocess.Popen(
                                command,
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.PIPE,
                                env=install_env,
                                start_new_session=(sys.platform != "win32"),
                            )
                            try:
                                _, raw_stderr = proc.communicate(timeout=remaining)
                                stderr = (raw_stderr or b"")[:65536]
                            except subprocess.TimeoutExpired:
                                _kill_process_tree(proc)
                                proc.communicate()
                                raise ValueError(f"Plugin {label} failed (timeout)") from None
                            except BaseException:
                                _kill_process_tree(proc)
                                proc.wait()
                                raise
                        finally:
                            _HOST_SLOTS.release()
                        if proc.returncode:
                            detail = f"exit {proc.returncode}"
                            if b"not a supported wheel" in stderr:
                                detail = "incompatible wheel for this Python or platform"
                            elif (
                                stage == "dependency check"
                                or b"No matching distribution" in stderr
                            ):
                                detail = "a required distribution is unavailable"
                            raise ValueError(f"Plugin {label} failed ({detail})")
                except BaseException:
                    marker.unlink(missing_ok=True)
                    shutil.rmtree(env, ignore_errors=True)
                    raise
            if deadline - time.monotonic() <= 0:
                marker.unlink(missing_ok=True)
                raise ValueError("Plugin call timed out")
            dl_tok = PLUGIN_DEADLINE.set(deadline)
            try:
                tools: list[Row] = asyncio.run(run_host(python, {"package": package}))["result"]
            except (OSError, ValueError):
                marker.unlink(missing_ok=True)
                raise
            finally:
                PLUGIN_DEADLINE.reset(dl_tok)
            marker.touch()
        finally:
            _release_install_lock(lock)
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

    async def call(self, name: str, args: Row, *, timeout: float | None = None) -> object:
        digest, package = self.locations[name]
        reply = await run_host(
            self.root / digest / VENV_PYTHON,
            {"package": package, "tool": name, "args": args},
            timeout=timeout,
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
