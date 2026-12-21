"""Low-cost probes. The exec probe imports only the standard library."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path

STATUS = Path("/tmp/agentos-worker.json")


class Readiness:
    def __init__(self, query: Callable[[], None], timeout: float = 1.0):
        self.query = query
        self.timeout = timeout
        self.pending: asyncio.Task[bool] | None = None

    async def _run(self) -> bool:
        try:
            await asyncio.to_thread(self.query)
        except Exception:  # noqa: BLE001 - probes must never expose database errors
            return False
        return True

    async def check(self) -> bool:
        # Cancelling a to_thread awaiter would leave the pool operation running.
        if self.pending and not self.pending.done():
            return False
        self.pending = asyncio.create_task(self._run())
        try:
            return await asyncio.wait_for(asyncio.shield(self.pending), self.timeout)
        except TimeoutError:
            return False


def process_start(pid: int) -> str:
    # Field 22, allowing spaces or parentheses in the comm field.
    return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]


def probe_status(path: Path, kind: str) -> bool:
    try:
        data = json.loads(path.read_text())
        age = time.monotonic() - data["tick"]
        return (
            0 <= age < 8
            and data["process"] == process_start(1)
            and (kind == "live" or (kind == "ready" and data["ready"] is True))
        )
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return False


async def record_status(stop: asyncio.Event, ready: Callable[[], bool]) -> None:
    start = process_start(os.getpid())
    tmp = STATUS.with_suffix(".tmp")
    while not stop.is_set():
        tmp.write_text(json.dumps({"process": start, "tick": time.monotonic(), "ready": ready()}))
        tmp.replace(STATUS)
        await asyncio.sleep(1)


if __name__ == "__main__":
    sys.exit(0 if probe_status(STATUS, sys.argv[1]) else 1)
