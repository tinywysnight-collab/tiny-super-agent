"""Async OpenSandbox adapter. Credentials and provider IDs never come from a tool."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import ssl
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from opensandbox import Sandbox
from opensandbox.config import ConnectionConfig
from opensandbox.manager import SandboxManager
from opensandbox.models import WriteEntry
from opensandbox.models.execd import ExecutionHandlers, RunCommandOpts
from opensandbox.models.sandboxes import PVC, SandboxFilter, Volume
from opensandbox.transport.retry import RetryPolicy

from .redaction import StreamRedactor, redact_text
from .sandbox_projects import operator_profile
from .store import Problem, Row

TTL = timedelta(seconds=900)


def endpoint(key: str) -> str:
    value = os.environ["AGENTOS_SANDBOX_" + key]
    u = urlsplit(value)
    if (
        u.scheme not in ("http", "https")
        or not u.hostname
        or u.username is not None
        or u.path not in ("", "/")
        or u.query
        or u.fragment
    ):
        raise Problem(503, "sandbox_unavailable")
    return value.rstrip("/")


def config() -> ConnectionConfig:
    u = urlsplit(endpoint("ENDPOINT"))
    return ConnectionConfig(
        api_key=os.environ["AGENTOS_SANDBOX_API_KEY"],
        domain=u.netloc,
        protocol=u.scheme,
        request_timeout=timedelta(seconds=610),
        disable_metrics=True,
        retry_policy=RetryPolicy.disabled(),
        use_server_proxy=False,
    )


def labels(plan: Row) -> dict[str, str]:
    mounts = sorted(v["uid"] for v in plan["volumes"])
    return {
        "agentos-project": plan["project"],
        "agentos-generation": str(plan["generation"]),
        "agentos-operation": plan["correlation"],
        "agentos-role": "snapshot"
        if plan.get("snapshot")
        else "prepare"
        if plan.get("preparing")
        else "execute",
        "agentos-network": plan["network"],
        "osb-packages": "squid",
        "agentos-mounts": hashlib.sha256(",".join(mounts).encode()).hexdigest()[:48],
    }


_MAX_OUTPUT_BYTES = 32_768
_HEAD_OUTPUT_BYTES = 12_288
_TAIL_OUTPUT_BYTES = 20_480
_OUTPUT_ELISION_MARKER = "\n...[truncated]...\n"


def _trim_utf8_bytes(text: str, max_bytes: int, *, from_end: bool = False) -> str:
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    if max_bytes <= 0:
        return ""
    sliced = raw[-max_bytes:] if from_end else raw[:max_bytes]
    return sliced.decode("utf-8", errors="ignore")


class Output:
    def __init__(self) -> None:
        self._head = bytearray()
        self._tail = bytearray()
        self._redactor = StreamRedactor()
        self.truncated = False

    def _append_scrubbed_bytes(self, chunk: bytes) -> None:
        if not chunk:
            return
        if not self.truncated:
            if len(self._head) + len(chunk) <= _MAX_OUTPUT_BYTES:
                self._head.extend(chunk)
                return
            self.truncated = True
            combined = bytes(self._head) + chunk
            self._head = bytearray(combined[:_HEAD_OUTPUT_BYTES])
            tail_start = max(_HEAD_OUTPUT_BYTES, len(combined) - _TAIL_OUTPUT_BYTES)
            self._tail = bytearray(combined[tail_start:])
            return
        if len(chunk) >= _TAIL_OUTPUT_BYTES:
            self._tail = bytearray(chunk[-_TAIL_OUTPUT_BYTES:])
        else:
            overflow = len(self._tail) + len(chunk) - _TAIL_OUTPUT_BYTES
            if overflow > 0:
                del self._tail[:overflow]
            self._tail.extend(chunk)

    async def push(self, event: Any) -> None:
        raw_text = str(event.text or "")
        if not raw_text:
            return
        scrubbed = self._redactor.push(raw_text)
        if scrubbed:
            self._append_scrubbed_bytes(scrubbed.encode("utf-8", errors="ignore"))

    def value(self) -> str:
        flushed = self._redactor.finish()
        if flushed:
            self._append_scrubbed_bytes(flushed.encode("utf-8", errors="ignore"))
        if not self.truncated:
            scrubbed = redact_text(self._head.decode("utf-8", errors="ignore"))
            return _trim_utf8_bytes(scrubbed, _MAX_OUTPUT_BYTES)
        head_str = _trim_utf8_bytes(
            redact_text(self._head.decode("utf-8", errors="ignore")),
            _HEAD_OUTPUT_BYTES,
        )
        marker_len = len(_OUTPUT_ELISION_MARKER.encode("utf-8"))
        tail_budget = max(0, _MAX_OUTPUT_BYTES - len(head_str.encode("utf-8")) - marker_len)
        tail_str = _trim_utf8_bytes(
            redact_text(self._tail.decode("utf-8", errors="ignore")),
            tail_budget,
            from_end=True,
        )
        return head_str + _OUTPUT_ELISION_MARKER + tail_str


def mounts(plan: Row) -> list[Volume]:
    paths = {
        "primary": "/workspace",
        "skills": "/skills/main",
        "baseline": "/baseline",
        "scratch": "/snapshot",
    }
    return [
        Volume(
            name=v["purpose"],
            mountPath=paths[v["purpose"]],
            pvc=PVC(claimName=v["name"], createIfNotExists=False, deleteOnSandboxTermination=False),
            readOnly=(not plan.get("preparing") and v["purpose"] in ("skills", "baseline"))
            or (bool(plan.get("snapshot")) and v["purpose"] == "primary"),
        )
        for v in plan["volumes"]
    ]


def inventory_result(action: str, response: httpx.Response) -> Row:
    if response.status_code in (404, 409) and action == "verify":
        raise Problem(409, "sandbox_volume_missing")
    if response.is_success:
        try:
            result = response.json()
        except ValueError:
            result = None
        if isinstance(result, dict):
            if action == "attest":
                if result.get("ok") is True:
                    return result
            elif isinstance(result.get("uid"), str) and (result["uid"] or action == "delete"):
                return result
    raise Problem(503, "sandbox_unavailable")


class OpenSandbox:
    async def inventory(self, action: str, data: Row) -> Row:
        # Only these two checks are side-effect free and short. Never retry a mutation.
        check = action in ("verify", "attest")
        url = endpoint("INVENTORY") + "/" + action
        headers = {"Authorization": "Bearer " + os.environ["AGENTOS_SANDBOX_INVENTORY_KEY"]}
        started = time.monotonic()
        logger = logging.getLogger(__name__)
        ca_file = os.getenv("AGENTOS_SANDBOX_INVENTORY_CA_FILE", "").strip()
        verify_tls: ssl.SSLContext | bool = True
        if ca_file:
            try:
                verify_tls = ssl.create_default_context(cafile=ca_file)
            except OSError as exc:
                raise Problem(
                    503,
                    "sandbox_inventory_unavailable" if check else "sandbox_unavailable",
                ) from exc
        async with httpx.AsyncClient(trust_env=False, timeout=12, verify=verify_tls) as client:
            try:
                async with asyncio.timeout(12 if check else None):
                    for attempt, delay in enumerate((0, 0.1, 0.25) if check else (0,), 1):
                        if delay:
                            await asyncio.sleep(delay)
                        try:
                            response = await client.post(url, json=data, headers=headers)
                        except (
                            httpx.NetworkError,
                            httpx.TimeoutException,
                            httpx.RemoteProtocolError,
                        ) as exc:
                            failure = type(exc).__name__
                        else:
                            if response.status_code not in (502, 503, 504):
                                return inventory_result(action, response)
                            failure = str(response.status_code)
                        logger.warning(
                            "Inventory %s attempt=%d failure=%s elapsed_ms=%d",
                            action,
                            attempt,
                            failure,
                            (time.monotonic() - started) * 1000,
                        )
            except TimeoutError:
                logger.warning("Inventory %s exceeded the read deadline", action)
        raise Problem(503, "sandbox_inventory_unavailable" if check else "sandbox_unavailable")

    async def volume(self, vol: Row, action: str) -> str:
        key = {
            k: vol[k]
            for k in ("namespace", "name", "project", "generation", "purpose", "correlation", "uid")
        }
        return str((await self.inventory(action, key))["uid"])

    async def attest(self, p: Row) -> None:
        if operator_profile() != (p["image"], p["ip"], p["certificate"]):
            raise Problem(503, "sandbox_profile_changed")
        await self.inventory("attest", {k: p[k] for k in ("image", "ip", "certificate", "network")})

    async def find(self, plan: Row) -> str | None:
        manager = await SandboxManager.create(connection_config=config())
        try:
            expected = labels(plan)
            page = await manager.list_sandbox_infos(
                SandboxFilter(metadata={"agentos-operation": plan["correlation"]})
            )
            found = []
            for info in page.sandbox_infos:
                if (
                    not info.image
                    or info.image.image != plan["image"]
                    or not expected.items() <= (info.metadata or {}).items()
                ):
                    raise Problem(409, "sandbox_identity_mismatch")
                if info.status.state not in ("Terminated", "Deleted"):
                    found.append(info.id)
            if page.pagination.has_next_page or len(found) > 1:
                for pid in found:
                    await manager.kill_sandbox(pid)
                raise Problem(409, "sandbox_create_uncertain")
            return found[0] if found else None
        finally:
            await manager.close()

    async def start(self, plan: Row) -> str:
        await self.attest(plan)
        env = {}
        if plan["network"] == "approved_https":
            env["HTTPS_PROXY"] = endpoint("HTTPS_PROXY")
            env["https_proxy"] = env["HTTPS_PROXY"]
        box = await Sandbox.create(
            plan["image"],
            entrypoint=["tail", "-f", "/dev/null"],
            resource={"cpu": "2", "memory": "2Gi"},
            resource_requests={"cpu": "100m", "memory": "256Mi"},
            timeout=TTL,
            ready_timeout=timedelta(seconds=60),
            secure_access=True,
            metadata=labels(plan),
            volumes=mounts(plan),
            connection_config=config(),
            env=env,
        )
        try:
            return box.id
        finally:
            await box.close()

    @asynccontextmanager
    async def session(self, plan: Row) -> AsyncIterator[Sandbox]:
        box = await Sandbox.connect(plan["provider_id"], connection_config=config())
        try:
            info = await box.get_info()
            if (
                not info.image
                or info.image.image != plan["image"]
                or info.id != plan["provider_id"]
                or not labels(plan).items() <= (info.metadata or {}).items()
            ):
                raise Problem(409, "sandbox_identity_mismatch")
            yield box
        finally:
            await box.close()

    async def stop(self, plan: Row) -> None:
        manager = await SandboxManager.create(connection_config=config())
        try:
            await manager.kill_sandbox(plan["provider_id"])
        finally:
            await manager.close()

    async def renew(self, plan: Row) -> None:
        await self.attest(plan)
        async with self.session(plan) as box:
            await box.renew(TTL)

    async def prepare(self, plan: Row, files: dict[str, str | bytes]) -> None:
        from .sandbox_engine import terminate

        plan["provider_id"] = await self.find(plan) or await self.start(plan)
        try:
            if plan["volumes"][0]["purpose"] == "primary":
                changes = [
                    {
                        "path": path,
                        "base": None,
                        "data": base64.b64encode(
                            data.encode() if isinstance(data, str) else data
                        ).decode(),
                    }
                    for path, data in files.items()
                ]
                result = await self.files(plan, {"op": "seed", "changes": changes})
                if not result.get("ok"):
                    raise Problem(409, "sandbox_invalid_seed")
            else:
                async with self.session(plan) as box:
                    root = PurePosixPath(mounts(plan)[0].mount_path)
                    dirs = {d for path in files for d in (root / path).parents if root in d.parents}
                    for d in sorted(dirs):
                        await box.files.create_directories([WriteEntry(path=str(d), mode=755)])
                    for path, data in files.items():
                        await box.files.write_file(str(root / path), data, mode=644)
        finally:
            await terminate(self, plan)
        for v in plan["volumes"]:
            await self.volume(v, "detached")

    async def files(self, plan: Row, query: Row) -> Row:
        code = await asyncio.to_thread(Path(__file__).with_name("sandbox_io.py").read_bytes)
        script = "/tmp/" + uuid4().hex + ".py"
        data = "/tmp/" + uuid4().hex + ".json"
        async with self.session(plan) as box:
            await box.files.write_file(script, code, mode=600)
            await box.files.write_file(data, json.dumps(query), mode=600)
            try:
                result = await box.commands.run(
                    f"/usr/bin/python3 -I {script} {data}",
                    opts=RunCommandOpts(timeout=timedelta(seconds=30)),
                    handlers=ExecutionHandlers(skip_accumulation=True),
                )
                if result.error or result.exit_code:
                    raise OSError("project file transport")
                raw = await box.files.read_bytes(data, range_header="bytes=0-7340031")
                if len(raw) >= 7 * 1024 * 1024:
                    raise ValueError
                return dict(json.loads(raw))
            finally:
                await box.files.delete_files([script, data])

    async def command(
        self, plan: Row, command: str, cwd: str, timeout: float, background: bool
    ) -> Row:
        out, err = Output(), Output()
        async with self.session(plan) as box:
            result = await box.commands.run(
                command,
                opts=RunCommandOpts(
                    working_directory=cwd, timeout=timedelta(seconds=timeout), background=background
                ),
                handlers=ExecutionHandlers(
                    on_stdout=out.push, on_stderr=err.push, skip_accumulation=True
                ),
            )
            code = result.exit_code
            if result.error:
                code = result.error.exit_code
                if code is None:
                    raise TimeoutError
            return {
                "stdout": out.value(),
                "stderr": err.value(),
                "exit_code": code,
                "truncated": out.truncated or err.truncated,
                "background": background,
            }
