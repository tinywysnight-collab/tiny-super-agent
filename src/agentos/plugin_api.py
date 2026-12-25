"""Delivery API for trusted tool wheels. Only Workers import the uploaded code."""

import asyncio
import io
import json
import os
import re
import secrets
from collections.abc import Callable
from email.parser import BytesParser
from typing import Annotated
from zipfile import BadZipFile, ZipFile

from fastapi import Depends, FastAPI, Request, Response
from packaging.utils import InvalidWheelFilename, canonicalize_name, parse_wheel_filename
from packaging.version import Version
from pydantic import BaseModel, Field

from .rollouts import Rollouts
from .store import Problem, Row

MAX_WHEEL_BYTES = 25 * 1024 * 1024
MAX_WHEEL_ARCHIVE_ENTRIES = 4096
MAX_WHEEL_METADATA_BYTES = 2 * 1024 * 1024


def _read_zip_member_bounded(archive: ZipFile, member: str, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    with archive.open(member) as fp:
        while True:
            piece = fp.read(min(65536, max_bytes + 1 - total))
            if not piece:
                break
            total += len(piece)
            if total > max_bytes:
                raise ValueError("wheel_metadata_too_large")
            chunks.append(piece)
    return b"".join(chunks)


def wheel_identity(filename: str, content: bytes) -> tuple[str, str]:
    try:
        if "/" in filename or "\\" in filename:
            raise ValueError
        name, version, _, _ = parse_wheel_filename(filename)
        with ZipFile(io.BytesIO(content)) as archive:
            names = archive.namelist()
            if len(names) > MAX_WHEEL_ARCHIVE_ENTRIES:
                raise ValueError
            (metadata_path,) = [
                path
                for path in names
                if path.endswith(".dist-info/METADATA") and path.count("/") == 1
            ]
            folder = metadata_path.split("/")[0]
            distribution, release = folder.removesuffix(".dist-info").rsplit("-", 1)
            if canonicalize_name(distribution) != name or Version(release) != version:
                raise ValueError
            archive.getinfo(folder + "/WHEEL")
            raw_meta = _read_zip_member_bounded(archive, metadata_path, MAX_WHEEL_METADATA_BYTES)
            info = BytesParser().parsebytes(raw_meta, headersonly=True)
            if (
                canonicalize_name(str(info["Name"])) != name
                or Version(str(info["Version"])) != version
            ):
                raise ValueError
        return name, str(version)
    except (BadZipFile, KeyError, InvalidWheelFilename, ValueError) as exc:
        raise Problem(422, "invalid_wheel") from exc


class Instance(BaseModel):
    instance_id: str = Field(min_length=1, max_length=180)


class LoadReport(Instance):
    digest: str
    attempt: int = Field(default=1, ge=1)
    tools: list[Row] | None = None
    error: str | None = None


# Installation records retain their original text. Identify only messages produced by
# Super Agent so the admin page can switch languages without rewriting existing records.
_INSTALL_STAGE = r"Plugin (?P<stage>environment creation|wheel installation) failed "
_INSTALL_ERRORS = {
    "worker_no_tools": r"Wheel has no (?:tool|agentos\.tools) entry points",
    "worker_invalid_metadata": r"Invalid tool metadata",
    "worker_invalid_schema": r"Invalid tool parameter schema",
    "worker_conflict": r"Tool ID conflict: (?P<tool>[A-Za-z0-9_-]+)",
    "worker_registered": r"Tool ID already registered: (?P<tool>[A-Za-z0-9_-]+)",
    "worker_definitions_differ": r"Tool definitions differ between Workers",
    "worker_digest_mismatch": r"Wheel digest does not match release",
    "worker_invalid_filename": r"Invalid wheel filename",
    "worker_interpreter_exit": r"Plugin interpreter exited before returning a result",
    "worker_invalid_entry": r"Invalid agentos\.tools entry (?P<tool>.+) \((?P<kind>\w+)\)",
    "worker_plugin_failure": r"Plugin failed \((?P<kind>\w+)\)",
    "worker_download_failure": r"Wheel download failed \((?P<kind>\w+)\)",
    "worker_install_exit": _INSTALL_STAGE + r"\(exit (?P<status>-?\d+)\)",
    "worker_incompatible_wheel": _INSTALL_STAGE + r"\(incompatible wheel for this Python or platform\)",
    "worker_dependency_unavailable": _INSTALL_STAGE + r"\(a required distribution is unavailable\)",
    "worker_install_timeout": _INSTALL_STAGE + r"\(timeout\)",
}


def install_diagnostic(error: str | None) -> Row | None:
    if error:
        for code, pattern in _INSTALL_ERRORS.items():
            if match := re.fullmatch(pattern, error):
                return {"code": code, "params": match.groupdict()}
    return None


def admin_release(release: Row) -> Row:
    return release | {
        "workers": [
            worker | {
                "id": worker["worker_id"],
                "state": worker["status"],
                "diagnostic": install_diagnostic(worker["error"]),
            }
            for worker in release["workers"]
        ]
    }


def member_release(release: Row) -> Row:
    return {
        "digest": release["digest"],
        "name": release["name"],
        "version": release["version"],
        "state": release["state"],
        "ready": release["ready"],
        "total": release["total"],
        "tools": list(release["tools"]),
    }


def worker_response(result: Row) -> Row:
    return {"eligible": result["eligible"], "releases": result["assignments"]}


def mount_plugin_routes(app: FastAPI, rollouts: Rollouts, auth: Callable[[Request], Row]) -> None:
    credentials: dict[str, str] = json.loads(os.environ.get("AGENTOS_WORKER_TOKENS", "{}"))
    if (
        not isinstance(credentials, dict)
        or any(not isinstance(token, str) or not token for token in credentials.values())
        or len(set(credentials.values())) != len(credentials)
    ):
        raise ValueError(
            "AGENTOS_WORKER_TOKENS must map each Worker ID to a distinct nonempty token"
        )

    def administrator(user: Annotated[Row, Depends(auth)]) -> None:
        if not user["plugin_admin"]:
            raise Problem(403, "access_denied")

    def service(worker_id: str, request: Request) -> None:
        expected = credentials.get(worker_id)
        kind, _, token = request.headers.get("Authorization", "").partition(" ")
        if (
            kind.lower() != "bearer"
            or not expected
            or not secrets.compare_digest(token.encode(), expected.encode())
        ):
            raise Problem(403, "access_denied")

    @app.get("/api/plugins")
    def releases(user: Annotated[Row, Depends(auth)]) -> Row:
        if user["plugin_admin"]:
            return {"releases": [admin_release(item) for item in rollouts.list()]}
        if user["ws"] != "workspace":
            return {"releases": []}
        return {
            "releases": [
                member_release(item)
                for item in rollouts.list()
                if item["state"] == "published"
            ]
        }

    @app.post("/api/plugins", dependencies=[Depends(administrator)])
    async def upload(request: Request, filename: str) -> Row:
        cl_raw = request.headers.get("content-length")
        if cl_raw is not None:
            try:
                if int(cl_raw.split(",", 1)[0].strip()) > MAX_WHEEL_BYTES:
                    raise Problem(413, "wheel_too_large")
            except ValueError:
                pass
        buf = bytearray()
        async for chunk in request.stream():
            if len(buf) + len(chunk) > MAX_WHEEL_BYTES:
                raise Problem(413, "wheel_too_large")
            buf.extend(chunk)
        content = bytes(buf)

        def persist() -> Row:
            name, version = wheel_identity(filename, content)
            return admin_release(rollouts.upload(name, version, filename, content))

        return await asyncio.to_thread(persist)

    @app.post("/api/plugins/{digest}/retry/{worker_id}", dependencies=[Depends(administrator)])
    def retry(digest: str, worker_id: str) -> Row:
        return admin_release(rollouts.retry(digest, worker_id))

    @app.post("/api/worker/{worker_id}/register", dependencies=[Depends(service)])
    def register(worker_id: str, body: Instance) -> Row:
        return worker_response(rollouts.register(worker_id, body.instance_id))

    @app.post("/api/worker/{worker_id}/heartbeat", dependencies=[Depends(service)])
    def heartbeat(worker_id: str, body: Instance) -> Row:
        return worker_response(rollouts.heartbeat(worker_id, body.instance_id))

    @app.post("/api/worker/{worker_id}/drain", dependencies=[Depends(service)])
    def drain(worker_id: str, body: Instance) -> Row:
        return worker_response(rollouts.drain(worker_id, body.instance_id))

    @app.post("/api/worker/{worker_id}/report", dependencies=[Depends(service)])
    def report(worker_id: str, body: LoadReport) -> Row:
        result = rollouts.report(
            worker_id, body.instance_id, body.digest, body.tools, body.error, body.attempt
        )
        return worker_response(result) | {"accepted": result["accepted"]}

    @app.get("/api/worker/{worker_id}/wheels/{digest}", dependencies=[Depends(service)])
    def download(worker_id: str, digest: str, instance_id: str) -> Response:
        return Response(
            rollouts.download(digest, worker_id, instance_id), media_type="application/octet-stream"
        )
