"""Review text-only skill releases and bind them to immutable execution versions."""

import asyncio
import hashlib
import io
import json
import re
import stat
from collections.abc import Callable
from pathlib import PurePosixPath, PureWindowsPath
from typing import Annotated
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

import yaml  # type: ignore[import-untyped]
from fastapi import Depends, FastAPI, Request

from .store import Problem, Row, Store, uid

MAX_BYTES = 2 * 1024 * 1024
COLUMNS = "id,name,version,description,digest"


def preview(data: bytes) -> Row:
    try:
        with ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > 64 or sum(item.file_size for item in entries) > MAX_BYTES:
                raise ValueError
            documents: dict[str, str] = {}
            for item in entries:
                path = PurePosixPath(item.filename)
                mode = item.external_attr >> 16
                if (
                    path.is_absolute()
                    or PureWindowsPath(item.filename).drive
                    or ".." in path.parts
                    or "\\" in item.filename
                    or stat.S_ISLNK(mode)
                    or item.flag_bits & 1
                ):
                    raise ValueError
                if item.is_dir():
                    continue
                if path.as_posix() != item.filename:
                    raise ValueError
                if path.name == ".DS_Store" or (
                    path.parts[0] == "__MACOSX" and path.name.startswith("._")
                ):
                    continue
                if path.suffix.lower() not in {".md", ".txt"} or mode & 0o111:
                    raise Problem(422, "skill_unsupported_file")
                if item.filename in documents or item.compress_type not in {
                    ZIP_STORED, ZIP_DEFLATED
                }:
                    raise ValueError
                content = archive.read(item).decode("utf-8")
                if "\0" in content:
                    raise ValueError
                documents[item.filename] = content
        manifests = [path for path in documents if PurePosixPath(path).name == "SKILL.md"]
        if not manifests:
            raise Problem(422, "skill_manifest_missing")
        if len(manifests) != 1:
            raise Problem(422, "skill_layout_invalid")
        manifest = manifests[0]
        prefix = manifest.removesuffix("SKILL.md")
        if prefix.count("/") > 1 or any(not path.startswith(prefix) for path in documents):
            raise Problem(422, "skill_layout_invalid")
        files = {path.removeprefix(prefix): text for path, text in documents.items()}
        match = re.fullmatch(
            r"---\n(.+?)\n---\n(.+)", files["SKILL.md"].replace("\r\n", "\n"), re.DOTALL
        )
        if not match or not match[2].strip():
            raise ValueError
        metadata = yaml.safe_load(match[1])
        if not isinstance(metadata, dict):
            raise TypeError
        name, description = metadata.get("name"), metadata.get("description")
        if (
            not isinstance(name, str)
            or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name)
            or len(name) > 64
            or not isinstance(description, str)
            or not 1 <= len(description.strip()) <= 1024
        ):
            raise ValueError
        digest = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
        return {"name": name, "description": description.strip(), "digest": digest, "files": files}
    except (BadZipFile, TypeError, ValueError, KeyError, yaml.YAMLError, RecursionError) as exc:
        raise Problem(422, "invalid_skill") from exc


def publish(store: Store, ws: str, bundle: Row, digest: str) -> Row:
    if bundle["digest"] != digest:
        raise Problem(409, "skill_preview_changed")
    with store.connection(True) as db:
        existing = db.execute(
            f"SELECT {COLUMNS} FROM skill_releases WHERE ws=? AND digest=?", (ws, digest)
        ).fetchone()
        if existing:
            return dict(existing)
        version = db.execute(
            "SELECT COALESCE(MAX(version),0)+1 FROM skill_releases WHERE ws=? AND name=?",
            (ws, bundle["name"]),
        ).fetchone()[0]
        release = {
            "id": uid(),
            "name": bundle["name"],
            "version": version,
            "description": bundle["description"],
            "digest": digest,
        }
        db.execute(
            "INSERT INTO skill_releases(id,name,version,description,digest,ws,files) VALUES(?,?,?,?,?,?,?)",
            (*release.values(), ws, json.dumps(bundle["files"])),
        )
        return release


def catalog(store: Store, ws: str) -> list[Row]:
    with store.connection() as db:
        return [
            dict(r)
            for r in db.execute(
                f"SELECT {COLUMNS} FROM skill_releases WHERE ws=? ORDER BY name,version DESC", (ws,)
            )
        ]


BOUND = """ FROM version_skills v JOIN skill_releases s ON s.id=v.release
            WHERE v.agent=? AND v.version=? AND s.ws=?"""


def bound(store: Store, run: Row) -> list[Row]:
    with store.connection() as db:
        return [
            dict(r)
            for r in db.execute(
                "SELECT s.name,s.version,s.description" + BOUND + " ORDER BY s.name",
                (run["agent_id"], run["version"], run["ws"]),
            )
        ]


def read(store: Store, run: Row, name: str, path: str, version: int | None = None) -> str:
    query = "SELECT s.files" + BOUND + " AND s.name=?"
    params: tuple[object, ...] = (run["agent_id"], run["version"], run["ws"], name)
    if version is not None:
        query += " AND s.version=?"
        params = (*params, version)
    with store.connection() as db:
        row = db.execute(query, params).fetchone()
    if row:
        contents = json.loads(row["files"]).get(path)
        if isinstance(contents, str):
            return contents
    raise ValueError("skill_file_unavailable")


def mount_skills(app: FastAPI, store: Store, auth: Callable[..., Row]) -> None:
    def admin(user: Annotated[Row, Depends(auth)]) -> Row:
        if not user["plugin_admin"]:
            raise Problem(403, "access_denied")
        return user

    async def bundle(request: Request) -> Row:
        content = bytearray()
        async for chunk in request.stream():
            if len(content) + len(chunk) > MAX_BYTES:
                raise Problem(413, "invalid_skill")
            content.extend(chunk)
        return await asyncio.to_thread(preview, bytes(content))

    @app.get("/api/skills")
    def skills(user: Annotated[Row, Depends(auth)]) -> list[Row]:
        return catalog(store, user["ws"])

    @app.post("/api/skills/preview")
    async def inspect(request: Request, user: Annotated[Row, Depends(admin)]) -> Row:
        return await bundle(request)

    @app.post("/api/skills/publish")
    async def release(request: Request, digest: str, user: Annotated[Row, Depends(admin)]) -> Row:
        return await asyncio.to_thread(publish, store, user["ws"], await bundle(request), digest)
