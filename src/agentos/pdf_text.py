"""Short-lived PDF extraction. Only the requested window leaves the parser process."""

import asyncio
import io
import json
import sys
import threading
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from pypdf import PageObject, PdfReader

MAX_WINDOW = 12_000
_SEGMENT = 1_000
_slots = threading.BoundedSemaphore(2)


def _lines(pages: Iterable[PageObject]) -> Iterator[tuple[int, str, bool]]:
    for number, page in enumerate(pages, 1):
        try:
            text = page.extract_text() or ""
        except MemoryError:
            raise
        except Exception:  # noqa: BLE001 - isolate arbitrary parser errors to this page
            yield number, "[extraction failed]", False
            continue
        found = False
        for raw in text.splitlines():
            line = "".join(c for c in raw if c.isprintable() or c == "\t")
            if not line.replace("\ufffd", "").strip():
                continue
            found = True
            for i in range(0, len(line), _SEGMENT):
                yield number, line[i : i + _SEGMENT], True
        if not found:
            yield number, "[no usable text]", False


def extract(pages: Iterable[PageObject], offset: int, limit: int) -> dict[str, Any]:
    parts: list[str] = []
    first = last = chars = count = 0
    missing = readable = False
    more = False
    for index, (page, line, ok) in enumerate(_lines(pages)):
        if index < offset:
            continue
        chunk = (f"\n[Page {page}]\n" if page != last else "") + line + "\n"
        if count >= limit or chars + len(chunk) > MAX_WINDOW - 320:
            more = True
            break
        parts.append(chunk)
        count += 1
        chars += len(chunk)
        first = first or page
        last = page
        missing |= not ok
        readable |= ok
    next_offset = offset + count if more and count else None
    status = "partial" if missing or more else "complete"
    if not count:
        status = "end"
    elif not readable and not more:
        status = "unavailable"
    if missing:
        parts.append(
            "Some pages have no usable text or failed. Request a searchable PDF or transcription.\n"
        )
    if status == "unavailable":
        parts.append("No text obtained in this window.\n")
    parts.append(f"[next_offset={next_offset}]" if more else "[End of document]")
    return {
        "status": status,
        "first_page": first,
        "last_page": last,
        "next_offset": next_offset,
        "text": "".join(parts),
    }


def _parse() -> None:
    import resource

    # Limit decompression before opening any stream. The parent also enforces wall time.
    cap = 512 * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_CPU, (4, 5))
    if sys.platform == "darwin":
        # Darwin rejects low address-space limits for processes with shared mappings.
        import os
        import time

        def check_memory() -> None:
            while True:
                if resource.getrusage(resource.RUSAGE_SELF).ru_maxrss > cap:
                    os._exit(1)
                time.sleep(0.02)

        threading.Thread(target=check_memory, daemon=True).start()
    else:
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
    data = sys.stdin.buffer.read(5 * 1024 * 1024 + 1)
    if len(data) > 5 * 1024 * 1024:
        return
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted or not 1 <= len(reader.pages) <= 50:
        return
    result = extract(reader.pages, int(sys.argv[1]), int(sys.argv[2]))
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))


async def read_window(
    data: bytes, offset: int, limit: int, *, timeout: float = 6.0
) -> dict[str, Any]:
    failed = {
        "status": "failed",
        "text": "PDF extraction failed. Request a searchable copy or transcription.",
    }
    if limit <= 0:
        return {"status": "end", "text": "No lines requested.", "next_offset": None}
    if timeout <= 0 or not _slots.acquire(blocking=False):
        return failed
    proc = None
    try:
        async with asyncio.timeout(min(6.0, timeout)):
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-I",
                "-B",
                str(Path(__file__).resolve()),
                str(max(0, offset)),
                str(max(0, limit)),
                env={},
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            output, _ = await proc.communicate(data)
            if not proc.returncode and output:
                result = json.loads(output)
                if isinstance(result, dict) and len(result.get("text", "")) <= MAX_WINDOW:
                    return result
    except (OSError, TimeoutError, ValueError):
        pass
    finally:
        try:
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()
        finally:
            _slots.release()
    return failed


if __name__ == "__main__":
    _parse()
