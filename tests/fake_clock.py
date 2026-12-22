"""Deterministic monotonic clock helper for Watchdog unit and runtime tests."""

from __future__ import annotations

import asyncio


class FakeMonotonicClock:
    """Deterministic async monotonic clock implementing `MonotonicClock`."""

    def __init__(self, initial: float = 1000.0) -> None:
        self._now = float(initial)
        self._waiters: list[tuple[float, asyncio.Future[None]]] = []

    def now(self) -> float:
        return self._now

    async def sleep_until(self, target: float) -> None:
        if self._now >= target:
            return
        fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._waiters.append((float(target), fut))
        await fut

    async def advance(self, seconds: float) -> float:
        self._now += float(seconds)
        await asyncio.sleep(0)
        remaining: list[tuple[float, asyncio.Future[None]]] = []
        ready: list[asyncio.Future[None]] = []
        for target, fut in self._waiters:
            if not fut.done() and self._now >= target:
                ready.append(fut)
            elif not fut.done():
                remaining.append((target, fut))
        self._waiters = remaining
        for fut in ready:
            fut.set_result(None)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        return self._now
