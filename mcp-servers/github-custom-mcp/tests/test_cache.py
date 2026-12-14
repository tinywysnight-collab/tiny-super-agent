"""Unit tests for PAT-isolated LRU + TTL FileCache."""

from github_custom_mcp.cache import CacheKey, FileCache


def _key(pat_digest: str, path: str = "src/a.py") -> CacheKey:
    return (pat_digest, "https://api.github.com", "acme", "payments", "sha1", path)


def test_cache_hit_miss_ttl_and_pat_isolation() -> None:
    now = 100.0
    cache = FileCache(max_entries=4, max_bytes=4096, ttl_seconds=30.0, clock=lambda: now)

    k_a = _key("digest_pat_a")
    k_b = _key("digest_pat_b")

    assert cache.get(k_a) is None
    cache.put(k_a, ("line 1", "line 2"), 12, "blob_v1")

    hit = cache.get(k_a)
    assert hit is not None
    assert hit.lines == ("line 1", "line 2")
    assert hit.blob_sha == "blob_v1"

    # Different PAT digest never hits PAT A's cached entry
    assert cache.get(k_b) is None

    # Advance past TTL -> expires
    now = 131.0
    assert cache.get(k_a) is None


def test_lru_eviction_by_entries_and_bytes() -> None:
    cache = FileCache(max_entries=2, max_bytes=100, ttl_seconds=300.0)
    k1 = _key("p1", "f1.py")
    k2 = _key("p1", "f2.py")
    k3 = _key("p1", "f3.py")

    cache.put(k1, ("a",), 40, "b1")
    cache.put(k2, ("b",), 40, "b2")
    # Touch k1 so k2 becomes LRU
    assert cache.get(k1) is not None

    cache.put(k3, ("c",), 40, "b3")
    assert cache.get(k2) is None
    assert cache.get(k1) is not None
    assert cache.get(k3) is not None

    # Byte-limit eviction: inserting 80-byte entry evicts both 40-byte entries to stay <= 100
    k4 = _key("p1", "f4.py")
    cache.put(k4, ("big",), 80, "b4")
    assert cache.get(k1) is None
    assert cache.get(k3) is None
    assert cache.get(k4) is not None
