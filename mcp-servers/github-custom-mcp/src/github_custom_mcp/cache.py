"""Bounded in-memory LRU + TTL file cache partitioned by PAT SHA-256 digest."""

import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

CacheKey = tuple[str, str, str, str, str, str]


@dataclass(frozen=True)
class CachedFile:
    lines: tuple[str, ...]
    byte_size: int
    blob_sha: str
    expires_at: float


class FileCache:
    def __init__(
        self,
        *,
        max_entries: int = 256,
        max_bytes: int = 33_554_432,
        ttl_seconds: float = 300.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_entries = max_entries
        self._max_bytes = max_bytes
        self._ttl = ttl_seconds
        self._clock = clock
        self._entries: OrderedDict[CacheKey, CachedFile] = OrderedDict()
        self._current_bytes = 0

    def _evict_key(self, key: CacheKey) -> None:
        removed = self._entries.pop(key, None)
        if removed is not None:
            self._current_bytes = max(0, self._current_bytes - removed.byte_size)

    def _purge_expired(self, now: float) -> None:
        expired = [k for k, v in self._entries.items() if now >= v.expires_at]
        for k in expired:
            self._evict_key(k)

    def get(self, key: CacheKey) -> CachedFile | None:
        entry = self._entries.get(key)
        if entry is None:
            return None
        now = self._clock()
        if now >= entry.expires_at:
            self._evict_key(key)
            return None
        self._entries.move_to_end(key)
        return entry

    def put(
        self,
        key: CacheKey,
        lines: tuple[str, ...],
        byte_size: int,
        blob_sha: str,
    ) -> CachedFile:
        now = self._clock()
        entry = CachedFile(
            lines=lines,
            byte_size=max(0, byte_size),
            blob_sha=blob_sha,
            expires_at=now + self._ttl,
        )
        if entry.byte_size > self._max_bytes:
            return entry

        self._evict_key(key)
        self._purge_expired(now)

        while self._entries and (
            len(self._entries) >= self._max_entries
            or self._current_bytes + entry.byte_size > self._max_bytes
        ):
            oldest_key, _ = next(iter(self._entries.items()))
            self._evict_key(oldest_key)

        self._entries[key] = entry
        self._current_bytes += entry.byte_size
        return entry
