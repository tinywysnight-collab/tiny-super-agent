"""Project files, bounded output validation and receipt-bound media."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import posixpath
import re
import stat
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import PurePosixPath
from typing import cast
from urllib.parse import unquote

from defusedxml import ElementTree as DefusedET
from defusedxml.common import DefusedXmlException

from .db import TxConn
from .sandbox_engine import Engine, safe_relative
from .sandbox_journal import Slot, Ticket
from .shared_store import apply_exact_hunks
from .store import Problem, Row, Store, uid
from .thread_files import MAX_UPLOAD_BYTES, sanitize_display_filename, validate_file_bytes

PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
MEDIA = {".pdf", ".png", ".jpg", ".jpeg"}


_MAX_ARCHIVE_ENTRY_BYTES = 10 * 1024 * 1024
_MAX_PRINTER_SETTINGS_BYTES = 65_536
_DISALLOWED_BINARY_MAGIC: tuple[bytes, ...] = (
    b"MZ",
    b"\x7fELF",
    b"\xca\xfe\xba\xbe",
    b"\xcf\xfa\xed\xfe",
    b"\xfe\xed\xfa\xce",
    b"\xfe\xed\xfa\xcf",
    b"#!",
    b"PK\x03\x04",
)


def _read_zip_member_bounded(
    zf: zipfile.ZipFile,
    part: zipfile.ZipInfo,
    budget: list[int],
) -> bytes:
    """Stream-read an archive entry enforcing actual decompressed byte caps regardless of `ZipInfo.file_size`."""
    buf = bytearray()
    with zf.open(part, "r") as member_fp:
        while True:
            chunk = member_fp.read(65_536)
            if not chunk:
                break
            buf.extend(chunk)
            budget[1] -= len(chunk)
            if len(buf) > _MAX_ARCHIVE_ENTRY_BYTES or budget[1] < 0:
                raise ValueError("Archive decompressed byte limit exceeded")
    return bytes(buf)


def check_archive(data: bytes, budget: list[int], *, workbook: bool = False) -> None:
    if not data.startswith(b"PK\x03\x04"):
        raise ValueError
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names: set[str] = set()
        xml: dict[str, ET.Element] = {}
        for part in z.infolist():
            name = part.filename
            normalized = unquote(name[:-1] if part.is_dir() else name).casefold()
            budget[0] -= 1
            if (
                budget[0] < 0
                or normalized in names
                or not safe_relative(normalized)
                or part.flag_bits & 1
                or stat.S_ISLNK(part.external_attr >> 16)
                or part.orig_filename != name
                or ":" in normalized
                or part.file_size > _MAX_ARCHIVE_ENTRY_BYTES
                or any(
                    s in normalized
                    for s in ("vbaproject", "activex", "oleobject", "externallinks", "macrosheets")
                )
            ):
                raise ValueError
            names.add(normalized)
            raw = _read_zip_member_bounded(z, part, budget)
            if part.is_dir():
                if part.file_size or raw:
                    raise ValueError
                continue
            if normalized.endswith((".rels", ".xml")):
                text = raw.decode("utf-8-sig")
                if "\x00" in text:
                    raise ValueError
                root = cast(
                    "ET.Element",
                    DefusedET.fromstring(
                        text,
                        forbid_dtd=True,
                        forbid_entities=True,
                        forbid_external=True,
                    ),
                )
                xml[name] = root
                for node in root.iter():
                    ctype = node.get("ContentType", "").lower()
                    if any(p in ctype for p in ("macroenabled", "vba", "oleobject", "activex")):
                        raise ValueError
                    if node.tag.split("}")[-1] == "Relationship":
                        target = unquote(node.get("Target", ""))
                        if (
                            not target
                            or node.get("TargetMode", "Internal") != "Internal"
                            or ":" in target
                            or "\\" in target
                            or target.startswith("//")
                        ):
                            raise ValueError
                        base = posixpath.dirname(posixpath.dirname(name))
                        dest = posixpath.normpath(posixpath.join(base, target)).lstrip("/")
                        if not safe_relative(dest) or dest not in z.NameToInfo:
                            raise ValueError
            elif (
                normalized.startswith("ppt/embeddings/")
                and normalized.endswith(".xlsx")
                and not workbook
            ):
                check_archive(raw, budget, workbook=True)
            elif (
                re.fullmatch(r"ppt/printersettings/printersettings[0-9]+\.bin", normalized)
                and not workbook
            ):
                if (
                    not (1 <= len(raw) <= _MAX_PRINTER_SETTINGS_BYTES)
                    or raw.startswith(_DISALLOWED_BINARY_MAGIC)
                    or b"<script" in raw[:512].lower()
                ):
                    raise ValueError
            elif not (
                normalized.startswith(("ppt/media/", "docprops/", "xl/media/"))
                and normalized.endswith((".png", ".jpg", ".jpeg", ".gif"))
                and raw.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF8"))
            ):
                raise ValueError
        types = xml["[Content_Types].xml"]
        if workbook:
            if xml["xl/workbook.xml"].tag.split("}")[-1] != "workbook":
                raise ValueError
            return
        if (
            not any(
                n.get("PartName") == "/ppt/presentation.xml"
                and n.get("ContentType") == PPTX + ".main+xml"
                for n in types
            )
            or xml["ppt/presentation.xml"].tag.split("}")[-1] != "presentation"
            or not any(
                n.get("Target", "").lstrip("/") == "ppt/presentation.xml"
                for n in xml["_rels/.rels"]
            )
            or not any(
                n.get("Type", "").split("/")[-1] == "slide"
                for n in xml["ppt/_rels/presentation.xml.rels"]
            )
            or not any(
                re.fullmatch(r"ppt/slides/slide[0-9]+\.xml", k) and v.tag.split("}")[-1] == "sld"
                for k, v in xml.items()
            )
        ):
            raise ValueError


def verified_output(name: str, data: bytes) -> Row:
    if not name.lower().endswith(".pptx"):
        return validate_file_bytes(
            name, data, allowed_suffixes=MEDIA | {".txt", ".md", ".csv", ".json"}
        )
    if len(data) > MAX_UPLOAD_BYTES:
        raise Problem(413, "export_too_large")
    clean, _ = sanitize_display_filename(name[:-5] + ".json")
    name = clean[:-5] + name[-5:]
    try:
        check_archive(data, [512, 32 * 1024 * 1024])
    except (
        ValueError,
        KeyError,
        RuntimeError,
        zipfile.BadZipFile,
        ET.ParseError,
        DefusedXmlException,
        EOFError,
        OSError,
    ) as exc:
        raise Problem(422, "invalid_pptx") from exc
    return {
        "display_name": name,
        "mime_type": PPTX,
        "suffix": ".pptx",
        "size_bytes": len(data),
        "digest": hashlib.sha256(data).hexdigest(),
        "width": None,
        "height": None,
        "page_count": None,
        "content": data,
    }


def publish(db: TxConn, run: Row, verified: Row, fid: str) -> None:
    db.execute(
        """INSERT INTO thread_files(id,ws,creator,task,run,role,scope,digest,
        display_name,mime_type,suffix,width,height,page_count,size_bytes,created,content)
        VALUES (%s,%s,%s,%s,%s,'export','main',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            fid,
            run["ws"],
            run["author"],
            run["task"],
            run["id"],
            verified["digest"],
            verified["display_name"],
            verified["mime_type"],
            verified["suffix"],
            verified["width"],
            verified["height"],
            verified["page_count"],
            verified["size_bytes"],
            time.time(),
            verified["content"],
        ),
    )


def absolute(path: str) -> str:
    return "/" + path.strip().lstrip("/")


def relative(root: str, path: str, *, directory: bool = False) -> str:
    if not isinstance(path, str):
        raise Problem(422, "sandbox_unsafe_file")
    path = absolute(path)
    if directory:
        path = path.rstrip("/")
        if path == root:
            return ""
    if not path.startswith(root + "/") or not safe_relative(path[len(root) + 1 :]):
        raise Problem(422, "sandbox_unsafe_file")
    return path[len(root) + 1 :]


def routed(root: str, name: str, args: Row, *, baseline: bool = True) -> bool:
    if not root:
        return False
    paths = []
    if name == "apply_patch":
        ops = args.get("operations")
        if not isinstance(ops, list):
            return False
        paths = [
            o[k]
            for o in ops
            if isinstance(o, dict)
            for k in ("path", "source", "destination")
            if k in o
        ]
    elif name in {
        "read_file",
        "write_file",
        "edit_file",
        "delete",
        "ls",
        "grep",
        "glob",
        "export_file",
    }:
        paths = [args.get("file_path", args.get("path"))]
        if name == "glob" and paths[0] in (None, "", "/"):
            paths = [args.get("pattern")]
    matches = [
        isinstance(p, str)
        and any(
            v == mount or v.startswith(mount + "/")
            for mount in ((root, "/baseline") if baseline else (root,))
            for v in (absolute(p), posixpath.normpath(absolute(p)))
        )
        for p in paths
    ]
    if any(matches) and not all(matches):
        raise Problem(422, "sandbox_mixed_patch")
    return any(matches)


async def remote(engine: Engine, plan: Row, q: Row) -> Row:
    answer = await engine.provider.files(plan, q)
    if answer.get("error"):
        if answer["error"] == "sandbox_recovery_required":
            raise OSError("unresolved project mutation")
        raise Problem(
            409,
            answer["error"]
            if answer["error"]
            in {
                "file_not_found",
                "sandbox_unsafe_file",
                "sandbox_input_collision",
                "sandbox_file_conflict",
            }
            else "sandbox_unsafe_file",
        )
    return answer


async def captured(engine: Engine, plan: Row, path: str, *, baseline: bool = False) -> bytes:
    answer = await remote(engine, plan, {"op": "read", "path": path, "baseline": baseline})
    data = base64.b64decode(answer["data"], validate=True)
    if len(data) > MAX_UPLOAD_BYTES or hashlib.sha256(data).hexdigest() != answer["sha256"]:
        raise Problem(409, "sandbox_file_conflict")
    return data


def text_value(data: bytes) -> str:
    if b"\0" in data:
        raise Problem(422, "sandbox_binary_file")
    try:
        return data.decode()
    except UnicodeDecodeError:
        raise Problem(422, "sandbox_binary_file") from None


async def file_call(engine: Engine, slot: Slot, name: str, args: Row, allowed: set[str]) -> Row:
    run = engine.project.run
    root = run["sandbox_context"]["root"]
    baseline = bool(run["sandbox_context"].get("read_only_baseline")) and routed(
        "/baseline", name, args, baseline=False
    )
    if baseline:
        if name not in {"read_file", "ls", "glob", "grep"}:
            raise Problem(403, "access_denied")
        root = "/baseline"
    if name not in allowed or (
        name == "export_file" and (slot.scope != "main" or "read_file" not in allowed)
    ):
        raise Problem(403, "access_denied")

    # Reject static path errors before taking an operation slot or creating a Pod.
    path = str(args.get("file_path", args.get("path", "")))
    pattern = args.get("pattern", "")
    rooted_pattern = False
    if name == "glob":
        if not isinstance(pattern, str):
            raise Problem(422, "sandbox_unsafe_file")
        if path in ("", "/"):
            path = root
            pattern = relative(root, pattern)
        elif pattern.startswith(root + "/"):
            rooted_pattern = True
            pattern = relative(root, pattern)
        if not safe_relative(pattern):
            raise Problem(422, "sandbox_unsafe_file")
    rel = ""
    if name == "apply_patch":
        operations = args.get("operations")
        if not isinstance(operations, list) or not 1 <= len(operations) <= 64:
            raise Problem(422, "invalid_patch_operation")
        for item in operations:
            if not isinstance(item, dict):
                raise Problem(422, "invalid_patch_operation")
            fields = ("source", "destination") if item.get("op") == "move" else ("path",)
            for field in fields:
                relative(root, item.get(field, ""))
    else:
        path = absolute(path)
        rel = relative(root, path, directory=name in ("ls", "glob", "grep"))

    async def invoke(t: Ticket, p: Row) -> Row:
        if name in ("ls", "glob", "grep"):
            result = await remote(
                engine,
                p,
                {
                    "op": name,
                    "path": rel,
                    "pattern": pattern,
                    "rooted_pattern": rooted_pattern,
                    "baseline": baseline,
                    "glob": args.get("glob"),
                },
            )
            return {
                **result,
                "root": path,
                "hint": "Narrow the search."
                if result.get("skipped") or result.get("truncated")
                else "",
            }
        if name in ("read_file", "export_file"):
            data = await captured(engine, p, rel, baseline=baseline)
            basename = PurePosixPath(path).name
            if name == "export_file":
                verified = await asyncio.to_thread(verified_output, basename, data)
                p["export"] = verified
                fid = uid()
                return {
                    "file_id": fid,
                    "source_path": path,
                    "download_path": f"/api/threads/{run['thread_id']}/files/{fid}",
                    **{
                        k: verified[k]
                        for k in ("display_name", "mime_type", "suffix", "size_bytes", "digest")
                    },
                }
            if PurePosixPath(path).suffix.lower() in MEDIA:
                verified = await asyncio.to_thread(verified_output, basename, data)
                kind = "pdf" if verified["suffix"] == ".pdf" else "image"
                flags = set(run.get("input_media") or [])
                if kind not in flags and not (kind == "pdf" and "pdf_text" in flags):
                    return {"text": "Media input is disabled for this connection."}
                return {
                    "media": {
                        "operation": t.id,
                        "generation": t.generation,
                        "project": t.project,
                        "scope": slot.scope,
                        "run": run["id"],
                        "virtual_path": path,
                        "modality": kind,
                        "call_id": slot.call,
                        **{
                            k: verified[k]
                            for k in (
                                "display_name",
                                "mime_type",
                                "width",
                                "height",
                                "page_count",
                                "size_bytes",
                                "digest",
                            )
                        },
                    }
                }
            lines = text_value(data).splitlines(keepends=True)
            start = max(0, int(args.get("offset", 0)))
            blob = "".join(lines[start : start + min(int(args.get("limit", 2000)), 2000)]).encode()
            return {
                "text": blob[:32000].decode(errors="ignore"),
                "truncated": len(blob) > 32000 or len(lines) > start + 2000,
            }
        ops = (
            args.get("operations")
            if name == "apply_patch"
            else [
                {
                    "op": {"write_file": "add", "edit_file": "edit", "delete": "delete"}[name],
                    "path": path,
                    **{
                        k: v
                        for k, v in args.items()
                        if k in ("content", "old_string", "new_string", "replace_all")
                    },
                }
            ]
        )
        if not isinstance(ops, list) or not 1 <= len(ops) <= 64:
            raise Problem(422, "invalid_patch_operation")
        changes = []
        for op in ops:
            kind = op.get("op")
            required = {
                "add": "write_file",
                "edit": "edit_file",
                "update": "edit_file",
                "delete": "delete",
                "move": "delete",
            }.get(kind)
            if required not in allowed or (kind == "move" and "write_file" not in allowed):
                raise Problem(403, "access_denied")
            src = relative(root, op.get("source" if kind == "move" else "path", ""))
            digest = None
            if kind == "add":
                content = op.get("content")
                if not isinstance(content, str) or "\0" in content:
                    raise Problem(422, "invalid_patch_content")
                data = content.encode()
                if name == "write_file":
                    try:
                        before = await captured(engine, p, src)
                    except Problem as exc:
                        if exc.code != "file_not_found":
                            raise
                    else:
                        if "edit_file" not in allowed:
                            raise Problem(403, "access_denied")
                        digest = hashlib.sha256(before).hexdigest()
            else:
                data = await captured(engine, p, src)
                digest = hashlib.sha256(data).hexdigest()
                if kind in ("update", "edit"):
                    text = text_value(data)
                    if (
                        kind == "edit"
                        and op.get("replace_all")
                        and op.get("old_string")
                        and op["old_string"] in text
                    ):
                        data = text.replace(op["old_string"], op["new_string"]).encode()
                    else:
                        data = apply_exact_hunks(text, op.get("hunks", [op])).encode()
                if kind == "move":
                    changes.append(
                        {
                            "path": relative(root, op["destination"]),
                            "base": None,
                            "data": base64.b64encode(data).decode(),
                        }
                    )
            changes.append(
                {
                    "path": src,
                    "base": digest,
                    "data": None if kind in ("move", "delete") else base64.b64encode(data).decode(),
                }
            )
        await asyncio.to_thread(engine.project.dispatched, t)
        await remote(engine, p, {"op": "apply", "changes": changes})
        return {"ok": True, "changed": len(changes)}

    return await engine.operate(slot, {"tool": name, "args": args}, invoke)


async def hydrate(store: Store, run: Row, ref: Row, scope: str) -> bytes | None:
    from .sandbox_tools import engine as for_run

    if (
        ref.get("scope") != scope
        or ref.get("run") != run["id"]
        or ref.get("project") != run.get("sandbox_target")
    ):
        return None
    eng = for_run(store, run)
    # Model connection metadata can predate mount discovery. Resolve the
    # persisted alias under current authorization, never from the media reference.
    try:
        context = await asyncio.to_thread(eng.project.context)
    except Problem:
        return None
    if not context.get("shell_root"):
        return None

    def check(t: Ticket) -> None:
        with store.connection(True) as db:
            eng.project.checked(db, t)
            rec = db.execute(
                """SELECT outcome FROM sandbox_operations WHERE id=%s AND scope=%s
                  AND state='completed' AND run=%s AND project=%s AND generation=%s""",
                (ref["operation"], scope, run["id"], t.project, t.generation),
            ).fetchone()
            if not rec or rec["outcome"].get("media") != ref:
                raise Problem(403, "sandbox_stale")

    raw = None

    async def guarded(t: Ticket, plan: Row) -> Row:
        nonlocal raw
        await asyncio.to_thread(check, t)
        baseline = bool(context.get("read_only_baseline")) and ref["virtual_path"].startswith(
            "/baseline/"
        )
        path = relative("/baseline" if baseline else context["root"], ref["virtual_path"])
        data = await captured(eng, plan, path, baseline=baseline)
        verified = await asyncio.to_thread(verified_output, PurePosixPath(path).name, data)
        if verified["digest"] != ref["digest"]:
            raise Problem(403, "sandbox_stale")
        raw = data
        return {"validated": True}

    try:
        await eng.operate(Slot(scope, "media", uid()), {"operation": ref["operation"]}, guarded)
    except Problem:
        return None
    return raw


def source_file(db: TxConn, run: Row, source: str) -> Row | None:
    att, gen, _ = run["sandbox_roots"]
    if source.startswith(att + "/"):
        fid = source[len(att) + 1 :].split("/")[0]
        role = "upload"
    elif source.startswith(gen + "/"):
        fid = PurePosixPath(source).stem
        role = "generated"
    else:
        return None
    row = db.execute(
        """SELECT * FROM thread_files WHERE ws=%s AND task=%s AND role=%s AND id=%s""",
        (run["ws"], run["task"], role, fid),
    ).fetchone()
    if not row:
        return None
    expected = (
        f"{att}/{fid}/source{row['suffix']}"
        if role == "upload"
        else f"{gen}/{row['scope']}/{fid}{row['suffix']}"
    )
    if source != expected or (
        role == "generated" and row["scope"] not in ("main", "main-" + run["agent_id"])
    ):
        return None
    media = set(run.get("input_media") or [])
    if row["mime_type"].startswith("image/") and "image" not in media:
        return None
    if row["suffix"] == ".pdf" and "pdf" not in media:
        return None
    return row


def remember(store: Store, run: Row, scope: str, path: str, checkpoint: Row | None = None) -> None:
    if not run.get("sandbox_roots"):
        return
    att, gen, shared = run["sandbox_roots"]
    if not any(path.startswith(x + "/") for x in (att, gen, shared)):
        return
    revision = None
    with store.connection(True) as db:
        if not store._lock_and_check_lease(db, run)[0]:
            return
        if path.startswith(shared + "/"):
            info = run.get("_sandbox_shared_reads", {}).get(path[len(shared) :])
            if not info:
                return
            revision, digest = info
            if checkpoint and scope == "main":
                from .db import jsonb

                db.execute(
                    """UPDATE runs SET active_checkpoint_ref=%s
                    WHERE id=%s AND lease=%s AND state='running'""",
                    (jsonb(checkpoint), run["id"], run["lease"]),
                )
        else:
            file = source_file(db, run, path)
            if not file:
                return
            digest = file["digest"]
        db.execute(
            """INSERT INTO sandbox_reads VALUES (%s,%s,%s,%s,%s,%s)
           ON CONFLICT(origin,agent,scope,path) DO UPDATE SET revision=excluded.revision,digest=excluded.digest""",
            (run.get("origin_run_id") or run["id"], run["agent_id"], scope, path, revision, digest),
        )


def resolve_inputs(
    eng: Engine, t: Ticket, slot: Slot, inputs: list[Row]
) -> tuple[list[Row], list[Row], list[Row]]:
    from .shared_store import SharedThreadBackend

    run = eng.project.run
    root = run["sandbox_context"]["root"]
    shared = run["sandbox_roots"][2]
    backend = SharedThreadBackend(store=eng.project.store, run=run, mount_prefix=shared)
    copies = []
    receipts = []
    sources = []
    total = 0
    for item in inputs:
        source, dest = item["source"], item["destination"]
        with eng.project.store.connection(True) as db:
            eng.project.checked(db, t)
            prior = db.execute(
                "SELECT * FROM sandbox_reads WHERE origin=%s AND agent=%s AND scope=%s AND path=%s",
                (eng.project.origin, run["agent_id"], slot.scope, source),
            ).fetchone()
            if not prior:
                raise Problem(403, "sandbox_input_not_read")
            file = source_file(db, run, source) if prior["revision"] is None else None
        if prior["revision"] is not None:
            pair = backend.read_text_with_revision(source[len(shared) :])
            if not pair or pair[1] != prior["revision"]:
                raise Problem(409, "shared_file_conflict")
            raw = pair[0].encode()
            identity: Row = {"revision": pair[1]}
        elif file:
            raw = bytes(file["content"])
            identity = {"file_id": file["id"]}
        else:
            raise Problem(403, "sandbox_input_denied")
        total += len(raw)
        if (
            total > 4 * MAX_UPLOAD_BYTES
            or len(raw) > MAX_UPLOAD_BYTES
            or hashlib.sha256(raw).hexdigest() != prior["digest"]
        ):
            raise Problem(409, "sandbox_input_changed")
        path = "inputs/" + dest
        receipt = {
            **item,
            **identity,
            "logical_path": root + "/" + path,
            "shell_path": "/workspace/" + path,
            "sha256": prior["digest"],
        }
        copies.append({"path": path, "base": None, "data": base64.b64encode(raw).decode()})
        receipts.append(receipt)
        provenance: Row = {"kind": "shared"}
        if file:
            provenance = {
                "kind": file["role"],
                "scope": file["scope"],
                "modality": "image"
                if file["mime_type"].startswith("image/")
                else "pdf"
                if file["suffix"] == ".pdf"
                else None,
            }
        sources.append(receipt | provenance)
    return copies, receipts, sources


async def stage(eng: Engine, plan: Row, t: Ticket, slot: Slot, inputs: list[Row]) -> list[Row]:
    copies, receipts, sources = await asyncio.to_thread(resolve_inputs, eng, t, slot, inputs)
    await asyncio.to_thread(eng.project.dispatched, t, sources=sources)
    await remote(eng, plan, {"op": "apply", "changes": copies})
    plan["sources"] = sources
    return receipts
