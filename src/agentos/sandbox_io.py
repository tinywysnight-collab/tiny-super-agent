"""Self-contained filesystem helper sent to the sandbox. No application credentials."""

from __future__ import annotations

import base64
import fnmatch
import hashlib
import json
import os
import stat
import sys
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any
from uuid import uuid4

LIMIT = 5 * 1024 * 1024
DIR = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
READ = os.O_NOFOLLOW | os.O_NONBLOCK | os.O_RDONLY
Row = dict[str, Any]


def segments(path: str) -> list[str]:
    parts = path.split("/")
    if any(p in ("", ".", "..", ".agentos") or "\\" in p or "\x00" in p for p in parts):
        raise ValueError
    return parts


@contextmanager
def directory(root: int, parts: list[str], create: bool = False) -> Iterator[int]:
    fd = os.dup(root)
    try:
        for part in parts:
            if create:
                with suppress(FileExistsError):
                    os.mkdir(part, 0o755, dir_fd=fd)
            child = os.open(part, DIR, dir_fd=fd)
            os.close(fd)
            fd = child
            if os.fstat(fd).st_dev != os.fstat(root).st_dev:
                raise ValueError
        yield fd
    finally:
        os.close(fd)


def load(fd: int, name: str, limit: int = LIMIT) -> bytes:
    meta = os.stat(name, dir_fd=fd, follow_symlinks=False)
    if (
        not stat.S_ISREG(meta.st_mode)
        or meta.st_nlink != 1
        or meta.st_size > limit
        or meta.st_dev != os.fstat(fd).st_dev
    ):
        raise ValueError
    with os.fdopen(os.open(name, READ, dir_fd=fd), "rb") as f:
        if meta != os.fstat(f.fileno()):
            raise ValueError
        data = f.read(limit + 1)
        end = os.fstat(f.fileno())
        if (
            len(data) != meta.st_size
            or meta.st_mtime_ns != end.st_mtime_ns
            or meta.st_ctime_ns != end.st_ctime_ns
            or not os.path.samestat(end, os.stat(name, dir_fd=fd, follow_symlinks=False))
        ):
            raise ValueError
        return data


def read(root: int, path: str) -> bytes:
    *dirs, name = segments(path)
    with directory(root, dirs) as fd:
        return load(fd, name)


def put(fd: int, name: str, data: bytes | None, restore: bool = False) -> None:
    if data is None:
        with suppress(FileNotFoundError):
            os.unlink(name, dir_fd=fd)
    else:
        tmp = (".restore" if restore else ".tmp") + uuid4().hex
        try:
            with os.fdopen(
                os.open(
                    tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd
                ),
                "wb",
            ) as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, name, src_dir_fd=fd, dst_dir_fd=fd)
        finally:
            with suppress(FileNotFoundError):
                os.unlink(tmp, dir_fd=fd)
    os.fsync(fd)


def recover(root: int) -> None:
    try:
        journal = load(root, ".agentos", 32 * 1024 * 1024)
    except FileNotFoundError:
        return
    for path, encoded in json.loads(journal).items():
        *dirs, name = segments(path)
        data = base64.b64decode(encoded, validate=True) if encoded is not None else None
        with directory(root, dirs, True) as fd:
            put(fd, name, data, True)
    put(root, ".agentos", None)


def apply(root: int, changes: list[Row]) -> Row:
    old: dict[str, str | None] = {}
    new: dict[str, bytes | None] = {}
    total = 0
    for c in changes:
        path = c["path"]
        segments(path)
        if any(
            path == other or path.startswith(other + "/") or other.startswith(path + "/")
            for other in new
        ):
            return {"error": "sandbox_input_collision"}
        try:
            before: bytes | None = read(root, path)
        except FileNotFoundError:
            before = None
        if c["base"] != (None if before is None else hashlib.sha256(before).hexdigest()):
            return {
                "error": "sandbox_input_collision" if c["base"] is None else "sandbox_file_conflict"
            }
        old[path] = base64.b64encode(before).decode() if before is not None else None
        after = base64.b64decode(c["data"], validate=True) if c["data"] is not None else None
        total += max(len(before or b""), len(after or b""))
        if total > 20 * 1024 * 1024 or len(after or b"") > LIMIT:
            raise ValueError
        new[path] = after
    put(root, ".agentos", json.dumps(old).encode())
    try:
        for path, data in new.items():
            *dirs, name = segments(path)
            with directory(root, dirs, True) as fd:
                put(fd, name, data)
        put(root, ".agentos", None)
    except (ValueError, OSError):
        try:
            recover(root)
        except (ValueError, OSError):
            return {"error": "sandbox_recovery_required"}
        raise
    return {"ok": True}


def matches(path: str, pattern: str) -> bool:
    """Match whole components, allowing ** to consume zero or more directories."""
    parts = path.split("/")
    globs = pattern.split("/")
    i = j = 0
    star = -1
    retry = 0
    while i < len(parts):
        if j < len(globs) and globs[j] == "**":
            star = j
            retry = i
            j += 1
        elif j < len(globs) and fnmatch.fnmatchcase(parts[i], globs[j]):
            i += 1
            j += 1
        elif star >= 0:
            retry += 1
            i = retry
            j = star + 1
        else:
            return False
    return all(part == "**" for part in globs[j:])


def search(root: int, q: Row) -> Row:
    result: list[str] = []
    skipped = visited = used = size = 0
    truncated = False
    op = q["op"]
    pattern = q.get("pattern", "")

    def visit(fd: int, prefix: str, depth: int) -> None:
        nonlocal skipped, visited, used, size, truncated
        with os.scandir(fd) as listing:
            for ent in listing:
                if (
                    truncated
                    or visited >= 2000
                    or size >= 32000
                    or (op == "grep" and used >= 2 * LIMIT)
                ):
                    truncated = True
                    return
                visited += 1
                name = ent.name
                rel = prefix + name
                try:
                    segments(name)
                    if ent.is_dir(follow_symlinks=False):
                        if op == "ls":
                            result.append(rel + "/")
                            size += len(rel.encode()) + 2
                        elif name in (".venv", "node_modules") or depth >= 64:
                            skipped += 1
                        else:
                            with directory(fd, [name]) as child:
                                visit(child, rel + "/", depth + 1)
                    elif ent.is_file(follow_symlinks=False):
                        if op == "grep":
                            if not fnmatch.fnmatchcase(name, q.get("glob") or "*"):
                                continue
                            length = ent.stat(follow_symlinks=False).st_size
                            if length > LIMIT:
                                skipped += 1
                                continue
                            if used + length > 2 * LIMIT:
                                truncated = True
                                return
                            raw = load(fd, name, min(LIMIT, 2 * LIMIT - used))
                            used += len(raw)
                            if b"\0" in raw:
                                raise ValueError
                            for n, line in enumerate(raw.decode().splitlines(), 1):
                                if pattern in line:
                                    entry = f"{rel}:{n}:{line}"
                                    result.append(entry[:32000])
                                    size += len(entry.encode()) + 1
                                    if size >= 32000:
                                        truncated = True
                                        break
                        elif op == "ls" or matches(
                            rel if q.get("rooted_pattern") else rel.removeprefix(search_prefix),
                            pattern,
                        ):
                            result.append(rel)
                            size += len(rel.encode()) + 1
                    else:
                        skipped += 1
                except (ValueError, OSError):
                    skipped += 1

    prefix = q["path"]
    search_prefix = prefix + "/" if prefix else ""
    with directory(root, segments(prefix) if prefix else []) as fd:
        visit(fd, search_prefix, 0)
    return {
        "text": "\n".join(result).encode()[:32000].decode(errors="ignore"),
        "visited": visited,
        "skipped": skipped,
        "truncated": truncated or size > 32000,
    }


def process(path: Path, q: Row) -> Row:
    root = os.open(path, DIR)
    try:
        if q.get("baseline") and q["op"] not in ("read", "ls", "glob", "grep"):
            return {"error": "sandbox_unsafe_file"}
        if q["op"] != "snapshot" and not q.get("baseline"):
            try:
                recover(root)
            except (OSError, ValueError, AttributeError, TypeError):
                return {"error": "sandbox_recovery_required"}
        if q["op"] in ("read", "snapshot"):
            data = read(root, q["path"])
            return {
                "data": base64.b64encode(data).decode(),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        if q["op"] in ("apply", "seed"):
            changes = q["changes"]
            if q["op"] == "seed":
                # A lost preparation response may hide an already committed batch.
                for change in changes:
                    try:
                        existing = read(root, change["path"])
                    except FileNotFoundError:
                        continue
                    if existing != base64.b64decode(change["data"], validate=True):
                        return {"error": "sandbox_input_collision"}
                    change["base"] = hashlib.sha256(existing).hexdigest()
            return apply(root, changes)
        if q["op"] in ("ls", "glob", "grep"):
            return search(root, q)
        if q["op"] == "recover":
            return {"ok": True}
        raise ValueError
    except FileNotFoundError:
        return {"error": "file_not_found"}
    except (OSError, ValueError, TypeError, KeyError):
        return {"error": "sandbox_unsafe_file"}
    finally:
        os.close(root)


if __name__ == "__main__":
    request = Path(sys.argv[1])
    query = json.loads(request.read_bytes())
    output = process(Path("/baseline" if query.get("baseline") else "/workspace"), query)
    request.unlink()
    with request.open("x") as response:
        json.dump(output, response, ensure_ascii=False)
