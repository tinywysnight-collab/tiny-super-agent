"""Validated staged uploads, thread file downloads, per-task mount prefixes, and read-only virtual media mounts."""

import asyncio
import fnmatch
import hashlib
import io
import json
import posixpath
import re
import time
from collections.abc import Collection, Iterable, Mapping
from pathlib import PurePosixPath
from typing import Annotated, Any
from urllib.parse import quote

from deepagents.backends.protocol import (
    FileDownloadResponse,
    FileInfo,
    GlobResult,
    GrepMatch,
    GrepResult,
    LsResult,
    ReadResult,
)
from deepagents.backends.utils import create_file_data, slice_read_response
from fastapi import Depends, FastAPI, Query, Request, Response
from PIL import Image, UnidentifiedImageError
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from .db import TxConn
from .media_policy import UploadCheck, check_selection
from .skill_backend import ReadOnlyMount
from .store import Problem, Row, Store, one, uid

MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MiB per file
MAX_GENERATED_IMAGE_BYTES = 15 * 1024 * 1024  # 15 MiB per generated/exported PNG/JPEG
MAX_STAGED_USER_BYTES = 20 * 1024 * 1024  # 20 MiB staged per uploader
MAX_ATTACHMENTS_PER_MESSAGE = 2
MAX_IMAGE_PIXELS = 16_000_000
MAX_PDF_PAGES = 50
STAGED_EXPIRY_SECONDS = 3600.0
PRUNE_BATCH_SIZE = 32

Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS

MEDIA_MARKER_KEY = "_agentos_media_marker"

_ALLOWED_SUFFIX_MIMES: dict[str, tuple[str, frozenset[str]]] = {
    ".png": ("image/png", frozenset({"image/png"})),
    ".jpg": ("image/jpeg", frozenset({"image/jpeg", "image/pjpeg"})),
    ".jpeg": ("image/jpeg", frozenset({"image/jpeg", "image/pjpeg"})),
    ".pdf": ("application/pdf", frozenset({"application/pdf"})),
    ".txt": ("text/plain", frozenset({"text/plain"})),
    ".md": ("text/markdown", frozenset({"text/markdown", "text/x-markdown", "text/plain"})),
    ".csv": ("text/csv", frozenset({"text/csv", "application/csv", "text/plain"})),
    ".json": ("application/json", frozenset({"application/json", "text/json", "text/plain"})),
}

_CANONICAL_SUFFIX: dict[str, str] = {
    ".png": ".png",
    ".jpg": ".jpg",
    ".jpeg": ".jpg",
    ".pdf": ".pdf",
    ".txt": ".txt",
    ".md": ".md",
    ".csv": ".csv",
    ".json": ".json",
}

_TEXT_SUFFIXES: frozenset[str] = frozenset({".txt", ".md", ".csv", ".json"})

_ARCHIVE_OR_BINARY_MAGIC: tuple[bytes, ...] = (
    b"PK\x03\x04",
    b"PK\x05\x06",
    b"PK\x07\x08",
    b"\x1f\x8b\x08",
    b"Rar!\x1a\x07",
    b"7z\xbc\xaf\x27\x1c",
    b"\x7fELF",
    b"MZ",
    b"\xcf\xfa\xed\xfe",
    b"\xfe\xed\xfa\xcf",
)


def sanitize_display_filename(raw_name: str) -> tuple[str, str]:
    """Validate an upload or export filename and return `(safe_display_name, lower_suffix)`."""
    if not isinstance(raw_name, str):
        raise Problem(422, "invalid_upload_name")
    trimmed = raw_name.strip()
    if (
        not trimmed
        or len(trimmed) > 180
        or "/" in trimmed
        or "\\" in trimmed
        or trimmed in (".", "..")
        or ".." in PurePosixPath(trimmed).parts
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in trimmed)
    ):
        raise Problem(422, "invalid_upload_name")
    suffix = PurePosixPath(trimmed).suffix.lower()
    if suffix not in _ALLOWED_SUFFIX_MIMES:
        raise Problem(422, "unsupported_upload_type")
    return trimmed, suffix


def validate_file_bytes(
    raw_name: str,
    raw_bytes: bytes,
    *,
    declared_content_type: str | None = None,
    allowed_suffixes: Collection[str] | None = None,
    max_bytes: int = MAX_UPLOAD_BYTES,
) -> dict[str, Any]:
    """Synchronously validate binary/text file content, dimensions, page count, and MIME match."""
    display_name, raw_suffix = sanitize_display_filename(raw_name)
    if allowed_suffixes is not None and raw_suffix not in allowed_suffixes:
        raise Problem(422, "unsupported_upload_type")
    size_bytes = len(raw_bytes)
    if size_bytes <= 0:
        raise Problem(422, "empty_upload")
    if size_bytes > max_bytes:
        raise Problem(413, "upload_too_large")

    canonical_mime, permitted_mimes = _ALLOWED_SUFFIX_MIMES[raw_suffix]
    if declared_content_type is not None:
        base_ct = declared_content_type.split(";", 1)[0].strip().lower()
        if base_ct and base_ct != "application/octet-stream" and base_ct not in permitted_mimes:
            raise Problem(422, "upload_type_mismatch")

    if any(raw_bytes.startswith(sig) for sig in _ARCHIVE_OR_BINARY_MAGIC):
        raise Problem(422, "unsupported_upload_type")

    width: int | None = None
    height: int | None = None
    page_count: int | None = None

    if raw_suffix in (".png", ".jpg", ".jpeg"):
        expected_fmt = "PNG" if raw_suffix == ".png" else "JPEG"
        if expected_fmt == "PNG" and not raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            raise Problem(422, "invalid_image_upload")
        if expected_fmt == "JPEG" and not raw_bytes.startswith(b"\xff\xd8\xff"):
            raise Problem(422, "invalid_image_upload")
        try:
            with Image.open(io.BytesIO(raw_bytes)) as img_v:
                if img_v.format != expected_fmt:
                    raise Problem(422, "upload_type_mismatch")
                w, h = img_v.size
                if w <= 0 or h <= 0 or (w * h) > MAX_IMAGE_PIXELS:
                    raise Problem(422, "image_dimensions_exceeded")
                img_v.verify()
            with Image.open(io.BytesIO(raw_bytes)) as img_load:
                img_load.load()
                width, height = img_load.size
        except Problem:
            raise
        except (
            UnidentifiedImageError,
            Image.DecompressionBombError,
            OSError,
            ValueError,
            SyntaxError,
        ) as exc:
            raise Problem(422, "invalid_image_upload") from exc

    elif raw_suffix == ".pdf":
        if not raw_bytes.startswith(b"%PDF-"):
            raise Problem(422, "invalid_pdf_upload")
        try:
            reader = PdfReader(io.BytesIO(raw_bytes), strict=False)
            if reader.is_encrypted:
                raise Problem(422, "encrypted_pdf_not_supported")
            pages = len(reader.pages)
            if pages <= 0 or pages > MAX_PDF_PAGES:
                raise Problem(422, "pdf_page_limit_exceeded")
            for idx in range(pages):
                _ = reader.pages[idx].mediabox
            page_count = pages
        except Problem:
            raise
        except (PdfReadError, OSError, ValueError, KeyError, IndexError, RecursionError) as exc:
            raise Problem(422, "invalid_pdf_upload") from exc

    else:
        if b"\x00" in raw_bytes or raw_bytes.startswith((b"\x89PNG", b"\xff\xd8\xff", b"%PDF-")):
            raise Problem(422, "invalid_text_upload")
        try:
            decoded = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise Problem(422, "invalid_utf8_upload") from exc
        if "\x00" in decoded:
            raise Problem(422, "invalid_text_upload")
        if raw_suffix == ".json":
            try:
                json.loads(decoded)
            except (ValueError, RecursionError) as exc:
                raise Problem(422, "invalid_json_upload") from exc

    digest = hashlib.sha256(raw_bytes).hexdigest()
    return {
        "display_name": display_name,
        "mime_type": canonical_mime,
        "suffix": _CANONICAL_SUFFIX[raw_suffix],
        "width": width,
        "height": height,
        "page_count": page_count,
        "size_bytes": size_bytes,
        "digest": digest,
        "content": raw_bytes,
    }


def prune_expired_staged_uploads(
    store: Store,
    *,
    now: float | None = None,
    batch_size: int = PRUNE_BATCH_SIZE,
) -> int:
    """Delete a bounded batch of expired unbound staged uploads using `FOR UPDATE SKIP LOCKED`."""
    ts = now if now is not None else time.time()
    with store.connection(True) as db:
        rows = db.execute(
            """SELECT id
               FROM thread_files
               WHERE task IS NULL
                 AND expires_at IS NOT NULL
                 AND expires_at <= %s
               ORDER BY id
               LIMIT %s
               FOR UPDATE SKIP LOCKED""",
            (ts, max(1, int(batch_size))),
        ).fetchall()
        if not rows:
            return 0
        expired_ids = [str(r["id"]) for r in rows]
        return int(
            db.execute(
                "DELETE FROM thread_files WHERE id = ANY(%s) AND task IS NULL",
                (expired_ids,),
            ).rowcount
        )


def validate_and_stage_upload(
    store: Store,
    user: Row,
    raw_name: str,
    raw_bytes: bytes,
    *,
    declared_content_type: str | None = None,
    now: float | None = None,
    selection: UploadCheck | None = None,
) -> dict[str, Any]:
    """Validate upload bytes and persist an unbound `thread_files(role='upload')` row under per-uploader quota."""
    prune_expired_staged_uploads(store, now=now)
    verified = validate_file_bytes(
        raw_name,
        raw_bytes,
        declared_content_type=declared_content_type,
    )
    ts = now if now is not None else time.time()
    expires_at = ts + STAGED_EXPIRY_SECONDS
    file_id = uid()
    ws = str(user["ws"])
    uid_val = str(user["id"])

    with store.connection(True) as db:
        db.execute(
            "SELECT id FROM users WHERE id = %s AND ws = %s FOR UPDATE",
            (uid_val, ws),
        )
        check_selection(db, store, user, selection or UploadCheck(), verified["mime_type"])
        quota_row = db.execute(
            """SELECT COALESCE(SUM(size_bytes), 0) AS staged_bytes
               FROM thread_files
               WHERE ws = %s
                 AND creator = %s
                 AND task IS NULL
                 AND (expires_at IS NULL OR expires_at > %s)""",
            (ws, uid_val, ts),
        ).fetchone()
        staged_now = int(quota_row["staged_bytes"]) if quota_row is not None else 0
        if staged_now + int(verified["size_bytes"]) > MAX_STAGED_USER_BYTES:
            raise Problem(413, "staging_quota_exceeded")

        db.execute(
            """INSERT INTO thread_files (
                   id, ws, creator, task, run, message_seq, role, scope,
                   digest, display_name, mime_type, suffix, width, height,
                   page_count, size_bytes, created, expires_at, content
               ) VALUES (
                   %s, %s, %s, NULL, NULL, NULL, 'upload', 'main',
                   %s, %s, %s, %s, %s, %s,
                   %s, %s, %s, %s, %s
               )""",
            (
                file_id,
                ws,
                uid_val,
                verified["digest"],
                verified["display_name"],
                verified["mime_type"],
                verified["suffix"],
                verified["width"],
                verified["height"],
                verified["page_count"],
                verified["size_bytes"],
                ts,
                expires_at,
                verified["content"],
            ),
        )

    return {
        "id": file_id,
        "name": verified["display_name"],
        "display_name": verified["display_name"],
        "mime_type": verified["mime_type"],
        "suffix": verified["suffix"],
        "width": verified["width"],
        "height": verified["height"],
        "page_count": verified["page_count"],
        "size_bytes": verified["size_bytes"],
        "expires_at": expires_at,
    }


def discard_staged_upload(store: Store, user: Row, upload_id: str) -> dict[str, Any]:
    """Delete an unbound staged upload owned by `user`."""
    with store.connection(True) as db:
        deleted = db.execute(
            """DELETE FROM thread_files
               WHERE id = %s AND ws = %s AND creator = %s AND task IS NULL""",
            (upload_id, user["ws"], user["id"]),
        ).rowcount
    if not deleted:
        raise Problem(404, "not_found")
    return {"ok": True, "id": upload_id}


def bind_staged_attachments_locked(
    db: TxConn,
    *,
    ws: str,
    author_id: str,
    task_id: str,
    run_id: str,
    message_seq: int,
    attachment_ids: list[str],
    now: float,
) -> list[dict[str, Any]]:
    """Lock `thread_files` in ascending ID order, verify ownership/expiry/unbound state, and bind atomically."""
    if not attachment_ids:
        return []
    if len(attachment_ids) > MAX_ATTACHMENTS_PER_MESSAGE:
        raise Problem(422, "too_many_attachments")
    if len(set(attachment_ids)) != len(attachment_ids):
        raise Problem(422, "duplicate_attachment_id")

    sorted_ids = sorted(attachment_ids)
    rows = db.execute(
        """SELECT id, ws, creator, task, role, display_name, mime_type, suffix,
                  width, height, page_count, size_bytes, expires_at
           FROM thread_files
           WHERE id = ANY(%s)
           ORDER BY id
           FOR UPDATE""",
        (sorted_ids,),
    ).fetchall()
    by_id = {str(r["id"]): dict(r) for r in rows}
    if len(by_id) != len(attachment_ids):
        raise Problem(404, "upload_not_found")

    for fid in attachment_ids:
        row = by_id[fid]
        if row["ws"] != ws or row["creator"] != author_id or row["role"] != "upload":
            raise Problem(404, "upload_not_found")
        if row["task"] is not None:
            raise Problem(409, "upload_already_bound")
        if row["expires_at"] is not None and float(row["expires_at"]) <= now:
            raise Problem(422, "upload_expired")

    db.execute(
        """UPDATE thread_files
           SET task = %s,
               run = %s,
               message_seq = %s,
               expires_at = NULL
           WHERE id = ANY(%s) AND task IS NULL""",
        (task_id, run_id, message_seq, sorted_ids),
    )
    return [
        {
            "id": fid,
            "name": by_id[fid]["display_name"],
            "display_name": by_id[fid]["display_name"],
            "mime_type": by_id[fid]["mime_type"],
            "suffix": by_id[fid]["suffix"],
            "width": by_id[fid]["width"],
            "height": by_id[fid]["height"],
            "page_count": by_id[fid]["page_count"],
            "size_bytes": by_id[fid]["size_bytes"],
        }
        for fid in attachment_ids
    ]


def resolve_task_mount_prefixes(
    store: Store,
    task_id: str,
    *,
    existing_state_paths: Iterable[str] = (),
) -> tuple[str, str]:
    """Resolve and persist collision-free `(attachments_root, generated_root)` on `tasks`."""
    with store.connection() as db:
        row = db.execute(
            """SELECT attachments_mount_prefix, generated_mount_prefix
               FROM tasks WHERE id = %s""",
            (task_id,),
        ).fetchone()
    if (
        row is not None
        and isinstance(row["attachments_mount_prefix"], str)
        and row["attachments_mount_prefix"]
        and isinstance(row["generated_mount_prefix"], str)
        and row["generated_mount_prefix"]
    ):
        return str(row["attachments_mount_prefix"]), str(row["generated_mount_prefix"])

    norm_existing = {
        posixpath.normpath("/" + str(p).strip().lstrip("/"))
        for p in existing_state_paths
        if isinstance(p, str) and str(p).strip()
    }

    def _collides(prefix: str) -> bool:
        clean = prefix.rstrip("/")
        return any(p == clean or p.startswith(clean + "/") for p in norm_existing)

    base_hash = hashlib.sha256(task_id.encode("utf-8")).hexdigest()[:8]
    att_cand = "/attachments"
    if _collides(att_cand):
        idx = 0
        while True:
            sfx = base_hash if idx == 0 else f"{base_hash}_{idx}"
            att_cand = f"/__agentos_attachments_{sfx}"
            if not _collides(att_cand):
                break
            idx += 1

    gen_cand = "/generated"
    if _collides(gen_cand) or gen_cand == att_cand:
        idx = 0
        while True:
            sfx = base_hash if idx == 0 else f"{base_hash}_{idx}"
            gen_cand = f"/__agentos_generated_{sfx}"
            if not _collides(gen_cand) and gen_cand != att_cand:
                break
            idx += 1

    with store.connection(True) as db:
        updated = db.execute(
            """UPDATE tasks
               SET attachments_mount_prefix = COALESCE(attachments_mount_prefix, %s),
                   generated_mount_prefix = COALESCE(generated_mount_prefix, %s)
               WHERE id = %s
               RETURNING attachments_mount_prefix, generated_mount_prefix""",
            (att_cand, gen_cand, task_id),
        ).fetchone()
    if updated is None:
        return att_cand, gen_cand
    return str(updated["attachments_mount_prefix"]), str(updated["generated_mount_prefix"])


def format_attachment_manifest(
    attachments: Iterable[Mapping[str, Any]],
    *,
    attachments_root: str,
    read_file_enabled: bool,
) -> str:
    """Build the one-time `[Attached files: ...]` suffix when `read_file` is enabled (empty when disabled)."""
    if not read_file_enabled:
        return ""
    items = list(attachments)
    if not items:
        return ""
    root = attachments_root.rstrip("/") or "/attachments"
    parts: list[str] = []
    for att in items:
        fid = str(att.get("id") or "")
        if not fid:
            continue
        sfx = str(att.get("suffix") or "")
        vpath = f"{root}/{fid}/source{sfx}"
        dname = str(att.get("display_name") or att.get("name") or f"source{sfx}")
        mime = str(att.get("mime_type") or "application/octet-stream")
        size_b = int(att.get("size_bytes") or 0)
        parts.append(f"{vpath} ({dname}, {mime}, {size_b} bytes)")
    if not parts:
        return ""
    return "\n\n[Attached files: " + "; ".join(parts) + "]"


def _attachment_header_value(display_name: str) -> str:
    ascii_fallback = re.sub(r'[^A-Za-z0-9._-]+', "_", display_name).strip("_") or "download"
    encoded = quote(display_name, safe="")
    return f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{encoded}"


def _inline_header_value(display_name: str) -> str:
    ascii_fallback = re.sub(r'[^A-Za-z0-9._-]+', "_", display_name).strip("_") or "preview"
    encoded = quote(display_name, safe="")
    return f"inline; filename=\"{ascii_fallback}\"; filename*=UTF-8''{encoded}"


def mount_thread_file_routes(
    app: FastAPI,
    store: Store,
    auth: Any,
) -> None:
    """Mount `/api/uploads` staging/delete and `/api/threads/{thread}/files/{file_id}` downloads."""

    @app.post("/api/uploads/check")
    def check_upload(selection: UploadCheck, user: Annotated[Row, Depends(auth)]) -> dict[str, bool]:
        with store.connection() as db:
            check_selection(db, store, user, selection)
        return {"ok": True}

    @app.post("/api/uploads")
    async def stage_upload(
        request: Request,
        user: Annotated[Row, Depends(auth)],
        name: str = Query(..., min_length=1, max_length=200),
        agent_id: str | None = Query(None, max_length=180),
        thread_id: str | None = Query(None, max_length=180),
        attachment_id: Annotated[list[str] | None, Query(max_length=1)] = None,
    ) -> dict[str, Any]:
        cl_hdr = request.headers.get("content-length")
        if cl_hdr is not None:
            try:
                if int(cl_hdr) > MAX_UPLOAD_BYTES:
                    raise Problem(413, "upload_too_large")
            except ValueError:
                pass
        buf = bytearray()
        async for chunk in request.stream():
            if not chunk:
                continue
            buf.extend(chunk)
            if len(buf) > MAX_UPLOAD_BYTES:
                raise Problem(413, "upload_too_large")
        raw_bytes = bytes(buf)
        ct_hdr = request.headers.get("content-type")
        return await asyncio.to_thread(
            validate_and_stage_upload,
            store,
            user,
            name,
            raw_bytes,
            declared_content_type=ct_hdr,
            selection=UploadCheck(agent_id=agent_id, thread_id=thread_id, attachment_ids=attachment_id or []),
        )

    @app.delete("/api/uploads/{upload_id}")
    async def delete_staged_upload(
        upload_id: str,
        user: Annotated[Row, Depends(auth)],
    ) -> dict[str, Any]:
        return await asyncio.to_thread(discard_staged_upload, store, user, upload_id)

    @app.get("/api/threads/{thread}/files/{file_id}")
    def download_thread_file(
        thread: str,
        file_id: str,
        user: Annotated[Row, Depends(auth)],
        disposition: str | None = Query(None, max_length=16),
    ) -> Response:
        with store.connection() as db:
            t = one(
                db,
                "SELECT id, ws, owner FROM tasks WHERE thread_id = %s AND ws = %s",
                (thread, user["ws"]),
            )
            if not store._can_access_task_row(
                db, user, str(t["id"]), str(t["ws"]), str(t["owner"])
            ):
                raise Problem(404, "not_found")
            f_row = db.execute(
                """SELECT role, display_name, mime_type, content
                   FROM thread_files
                   WHERE id = %s
                     AND task = %s
                     AND role IN ('upload', 'export')""",
                (file_id, t["id"]),
            ).fetchone()
            if f_row is None:
                raise Problem(404, "not_found")
            raw = bytes(f_row["content"])
            disp_name = str(f_row["display_name"])
            mime = str(f_row["mime_type"])
            role = str(f_row["role"])
        allow_inline = (
            disposition == "inline"
            and role == "export"
            and mime in ("image/png", "image/jpeg")
        )
        return Response(
            content=raw,
            media_type=mime,
            headers={
                "Content-Disposition": (
                    _inline_header_value(disp_name)
                    if allow_inline
                    else _attachment_header_value(disp_name)
                ),
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "private, no-store",
                "Content-Security-Policy": (
                    "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox"
                    if allow_inline
                    else "sandbox"
                ),
            },
        )


class ThreadAttachmentsBackend(ReadOnlyMount):
    """Read-only virtual mount at `{attachments_root}/` exposing `<id>/source.<ext>` for a task."""

    def __init__(self, store: Store, task_id: str, mount_root: str) -> None:
        self.store = store
        self.task_id = task_id
        self.mount_root = mount_root.rstrip("/") or "/attachments"

    def _list_meta(self) -> list[dict[str, Any]]:
        with self.store.connection() as db:
            rows = db.execute(
                """SELECT id, display_name, mime_type, suffix, width, height, page_count, size_bytes
                   FROM thread_files
                   WHERE task = %s AND role = 'upload'
                   ORDER BY created, id""",
                (self.task_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def ls(self, path: str) -> LsResult:
        norm = posixpath.normpath("/" + path.strip().lstrip("/"))
        metas = self._list_meta()
        if norm == "/":
            entries: list[FileInfo] = [
                {"path": f"/{m['id']}/", "is_dir": True} for m in metas
            ]
            return LsResult(entries=entries)
        seg = norm.lstrip("/")
        for m in metas:
            if seg == m["id"]:
                return LsResult(
                    entries=[
                        {
                            "path": f"/{m['id']}/source{m['suffix']}",
                            "is_dir": False,
                            "size": int(m["size_bytes"]),
                        }
                    ]
                )
        return LsResult(error=f"Directory not found: {self.mount_root}{norm}")

    def glob(self, pattern: str, path: str | None = None) -> GlobResult:
        base = posixpath.normpath("/" + (path or "/").strip().lstrip("/"))
        matches: list[FileInfo] = []
        for m in self._list_meta():
            rel = f"/{m['id']}/source{m['suffix']}"
            if base != "/" and not (rel == base or rel.startswith(base + "/")):
                continue
            target_rel = rel[len(base) :].lstrip("/") if base != "/" else rel.lstrip("/")
            if fnmatch.fnmatch(target_rel, pattern) or fnmatch.fnmatch(rel, pattern):
                matches.append({"path": rel, "is_dir": False, "size": int(m["size_bytes"])})
        return GlobResult(matches=matches)

    def grep(
        self,
        pattern: str,
        path: str | None = None,
        glob: str | None = None,
        *,
        max_count: int | None = None,
    ) -> GrepResult:
        if not pattern:
            return GrepResult(matches=[])
        base = posixpath.normpath("/" + (path or "/").strip().lstrip("/"))
        with self.store.connection() as db:
            rows = db.execute(
                """SELECT id, suffix, content
                   FROM thread_files
                   WHERE task = %s AND role = 'upload' AND suffix = ANY(%s)
                   ORDER BY created, id""",
                (self.task_id, list(_TEXT_SUFFIXES)),
            ).fetchall()
        found: list[GrepMatch] = []
        for r in rows:
            rel = f"/{r['id']}/source{r['suffix']}"
            if base != "/" and not (rel == base or rel.startswith(base + "/")):
                continue
            if glob and not fnmatch.fnmatch(PurePosixPath(rel).name, glob):
                continue
            text = bytes(r["content"]).decode("utf-8", errors="replace")
            for line_no, line_txt in enumerate(text.splitlines(), 1):
                if pattern in line_txt:
                    found.append({"path": rel, "line": line_no, "text": line_txt})
                    if max_count is not None and len(found) >= max_count:
                        return GrepResult(matches=found)
        return GrepResult(matches=found)

    def _parse_rel(self, file_path: str) -> tuple[str, str] | None:
        norm = posixpath.normpath("/" + file_path.strip().lstrip("/"))
        parts = [p for p in norm.split("/") if p]
        if len(parts) != 2:
            return None
        return parts[0], parts[1]

    def download_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        out: list[FileDownloadResponse] = []
        with self.store.connection() as db:
            for p in paths:
                parsed = self._parse_rel(p)
                if parsed is None:
                    out.append(FileDownloadResponse(p, error="file_not_found"))
                    continue
                fid, fname = parsed
                row = db.execute(
                    """SELECT suffix, content
                       FROM thread_files
                       WHERE id = %s AND task = %s AND role = 'upload'""",
                    (fid, self.task_id),
                ).fetchone()
                if row is None or fname != f"source{row['suffix']}":
                    out.append(FileDownloadResponse(p, error="file_not_found"))
                else:
                    out.append(FileDownloadResponse(p, content=bytes(row["content"])))
        return out

    def read(self, file_path: str, offset: int = 0, limit: int = 2000) -> ReadResult:
        parsed = self._parse_rel(file_path)
        if parsed is None:
            return ReadResult(error="Attachment not found")
        fid, fname = parsed
        with self.store.connection() as db:
            meta = db.execute(
                """SELECT id, display_name, mime_type, suffix, width, height, page_count, size_bytes
                   FROM thread_files
                   WHERE id = %s AND task = %s AND role = 'upload'""",
                (fid, self.task_id),
            ).fetchone()
            if meta is None or fname != f"source{meta['suffix']}":
                return ReadResult(error="Attachment not found")
            sfx = str(meta["suffix"])
            if sfx in _TEXT_SUFFIXES:
                c_row = db.execute(
                    "SELECT content FROM thread_files WHERE id = %s AND task = %s",
                    (fid, self.task_id),
                ).fetchone()
                if c_row is None:
                    return ReadResult(error="Attachment not found")
                text = bytes(c_row["content"]).decode("utf-8", errors="replace")
                return slice_read_response(create_file_data(text), offset, limit)

        full_vpath = f"{self.mount_root}/{fid}/source{meta['suffix']}"
        marker = json.dumps(
            {
                MEDIA_MARKER_KEY: {
                    "thread_file_id": str(meta["id"]),
                    "virtual_path": full_vpath,
                    "display_name": str(meta["display_name"]),
                    "mime_type": str(meta["mime_type"]),
                    "modality": "image" if str(meta["mime_type"]).startswith("image/") else "pdf",
                    "width": meta["width"],
                    "height": meta["height"],
                    "page_count": meta["page_count"],
                    "size_bytes": int(meta["size_bytes"]),
                }
            },
            ensure_ascii=False,
        )
        return ReadResult(file_data=create_file_data(marker))


class ThreadGeneratedBackend(ReadOnlyMount):
    """Read-only virtual mount at `{generated_root}/` exposing `<scope>/<id>.<ext>` for caller-produced generated media."""

    def __init__(
        self,
        store: Store,
        task_id: str,
        mount_root: str,
        *,
        effective_agent_id: str | None = None,
    ) -> None:
        self.store = store
        self.task_id = task_id
        self.mount_root = mount_root.rstrip("/") or "/generated"
        self.effective_agent_id = effective_agent_id
        self.allowed_scopes: frozenset[str] | None = (
            frozenset({"main", f"main-{effective_agent_id}"})
            if effective_agent_id
            else (frozenset() if effective_agent_id == "" else None)
        )

    def _list_scope_meta(self, scope: str | None = None) -> list[dict[str, Any]]:
        if self.allowed_scopes is not None:
            if not self.effective_agent_id:
                return []
            if scope is not None and scope not in self.allowed_scopes:
                return []
            target_scopes = [scope] if scope else sorted(self.allowed_scopes)
            with self.store.connection() as db:
                rows = db.execute(
                    """SELECT tf.id, tf.scope, tf.display_name, tf.mime_type, tf.suffix,
                              tf.width, tf.height, tf.page_count, tf.size_bytes
                       FROM thread_files tf
                       JOIN tasks t ON t.id = tf.task
                       JOIN runs orig_run ON orig_run.id = tf.run
                       WHERE tf.task = %s
                         AND tf.role = 'generated'
                         AND tf.scope = ANY(%s)
                         AND tf.run IS NOT NULL
                         AND COALESCE(orig_run.agent_id, t.agent_id) = %s
                       ORDER BY tf.created, tf.id""",
                    (self.task_id, target_scopes, self.effective_agent_id),
                ).fetchall()
            return [dict(r) for r in rows]

        with self.store.connection() as db:
            if scope:
                rows = db.execute(
                    """SELECT id, scope, display_name, mime_type, suffix, width, height, page_count, size_bytes
                       FROM thread_files
                       WHERE task = %s AND role = 'generated' AND scope = %s AND run IS NOT NULL
                       ORDER BY created, id""",
                    (self.task_id, scope),
                ).fetchall()
            else:
                rows = db.execute(
                    """SELECT id, scope, display_name, mime_type, suffix, width, height, page_count, size_bytes
                       FROM thread_files
                       WHERE task = %s AND role = 'generated' AND run IS NOT NULL
                       ORDER BY created, id""",
                    (self.task_id,),
                ).fetchall()
        return [dict(r) for r in rows]

    def ls(self, path: str) -> LsResult:
        norm = posixpath.normpath("/" + path.strip().lstrip("/"))
        if norm == "/":
            scopes = sorted({str(m["scope"]) for m in self._list_scope_meta()})
            return LsResult(entries=[{"path": f"/{sc}/", "is_dir": True} for sc in scopes])
        seg = norm.lstrip("/")
        metas = self._list_scope_meta(seg)
        return LsResult(
            entries=[
                {
                    "path": f"/{seg}/{m['id']}{m['suffix']}",
                    "is_dir": False,
                    "size": int(m["size_bytes"]),
                }
                for m in metas
            ]
        )

    def glob(self, pattern: str, path: str | None = None) -> GlobResult:
        base = posixpath.normpath("/" + (path or "/").strip().lstrip("/"))
        matches: list[FileInfo] = []
        for m in self._list_scope_meta():
            rel = f"/{m['scope']}/{m['id']}{m['suffix']}"
            if base != "/" and not (rel == base or rel.startswith(base + "/")):
                continue
            target_rel = rel[len(base) :].lstrip("/") if base != "/" else rel.lstrip("/")
            if fnmatch.fnmatch(target_rel, pattern) or fnmatch.fnmatch(rel, pattern):
                matches.append({"path": rel, "is_dir": False, "size": int(m["size_bytes"])})
        return GlobResult(matches=matches)

    def _parse_rel(self, file_path: str) -> tuple[str, str] | None:
        norm = posixpath.normpath("/" + file_path.strip().lstrip("/"))
        parts = [p for p in norm.split("/") if p]
        if len(parts) != 2:
            return None
        return parts[0], parts[1]

    def read(self, file_path: str, offset: int = 0, limit: int = 2000) -> ReadResult:
        parsed = self._parse_rel(file_path)
        if parsed is None:
            return ReadResult(error="Generated file not found")
        scope_seg, fname = parsed
        if self.allowed_scopes is not None and (
            not self.effective_agent_id or scope_seg not in self.allowed_scopes
        ):
            return ReadResult(error="Generated file not found")
        stem = PurePosixPath(fname).stem
        with self.store.connection() as db:
            if self.allowed_scopes is not None:
                meta = db.execute(
                    """SELECT tf.id, tf.scope, tf.display_name, tf.mime_type, tf.suffix,
                              tf.width, tf.height, tf.page_count, tf.size_bytes
                       FROM thread_files tf
                       JOIN tasks t ON t.id = tf.task
                       JOIN runs orig_run ON orig_run.id = tf.run
                       WHERE tf.id = %s
                         AND tf.task = %s
                         AND tf.role = 'generated'
                         AND tf.scope = %s
                         AND tf.run IS NOT NULL
                         AND COALESCE(orig_run.agent_id, t.agent_id) = %s""",
                    (stem, self.task_id, scope_seg, self.effective_agent_id),
                ).fetchone()
            else:
                meta = db.execute(
                    """SELECT id, scope, display_name, mime_type, suffix, width, height, page_count, size_bytes
                       FROM thread_files
                       WHERE id = %s AND task = %s AND role = 'generated' AND scope = %s AND run IS NOT NULL""",
                    (stem, self.task_id, scope_seg),
                ).fetchone()
        if meta is None or fname != f"{meta['id']}{meta['suffix']}":
            return ReadResult(error="Generated file not found")
        full_vpath = f"{self.mount_root}/{scope_seg}/{fname}"
        marker = json.dumps(
            {
                MEDIA_MARKER_KEY: {
                    "thread_file_id": str(meta["id"]),
                    "virtual_path": full_vpath,
                    "display_name": str(meta["display_name"]),
                    "mime_type": str(meta["mime_type"]),
                    "modality": "image" if str(meta["mime_type"]).startswith("image/") else "pdf",
                    "width": meta["width"],
                    "height": meta["height"],
                    "page_count": meta["page_count"],
                    "size_bytes": int(meta["size_bytes"]),
                }
            },
            ensure_ascii=False,
        )
        return ReadResult(file_data=create_file_data(marker))
