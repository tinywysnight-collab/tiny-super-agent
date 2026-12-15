"""Configuration loading and validation for github-custom-mcp."""

import argparse
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

MIN_MAX_CHARS = 1000
MAX_MAX_CHARS = 15000
DEFAULT_MAX_CHARS = 12000


def clamp_max_chars(value: int | None, default: int = DEFAULT_MAX_CHARS) -> int:
    """Clamp a positive serialized character budget to [1000, 15000]."""
    if value is None:
        raw = default
    else:
        if value <= 0:
            raise ValueError("max_chars must be a positive integer")
        raw = value
    return max(MIN_MAX_CHARS, min(MAX_MAX_CHARS, raw))


def validate_api_base(url: str) -> str:
    cleaned = url.strip().rstrip("/")
    parsed = urlsplit(cleaned)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(f"Invalid GitHub API base URL: {url!r}")
    # Ensure port parsing raises ValueError if malformed
    _ = parsed.port
    return cleaned


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="github-custom-mcp",
        description="Standalone read-only Streamable HTTP GitHub Review MCP server",
    )
    parser.add_argument(
        "--github-api-base",
        default=None,
        help="GitHub REST API base URL (default: env GITHUB_API_BASE or https://api.github.com)",
    )
    parser.add_argument(
        "--host",
        default=None,
        help="Bind host (default: env GITHUB_REVIEW_MCP_HOST or 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="Bind port (default: env GITHUB_REVIEW_MCP_PORT or 8765)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        help="Upstream HTTP timeout in seconds (default: env GITHUB_REVIEW_MCP_TIMEOUT or 25.0)",
    )
    parser.add_argument(
        "--cache-max-entries",
        type=int,
        default=None,
        help="Max cached files (default: env GITHUB_REVIEW_MCP_CACHE_MAX_ENTRIES or 256)",
    )
    parser.add_argument(
        "--cache-max-bytes",
        type=int,
        default=None,
        help="Max cached UTF-8 bytes (default: env GITHUB_REVIEW_MCP_CACHE_MAX_BYTES or 33554432)",
    )
    parser.add_argument(
        "--cache-ttl-seconds",
        type=float,
        default=None,
        help="File cache TTL in seconds (default: env GITHUB_REVIEW_MCP_CACHE_TTL_SECONDS or 300)",
    )
    parser.add_argument(
        "--max-file-bytes",
        type=int,
        default=None,
        help="Max single file bytes (default: env GITHUB_REVIEW_MCP_MAX_FILE_BYTES or 2097152)",
    )
    parser.add_argument(
        "--max-scan-pages",
        type=int,
        default=None,
        help="Max comment scan pages (default: env GITHUB_REVIEW_MCP_MAX_SCAN_PAGES or 30)",
    )
    parser.add_argument(
        "--max-chars",
        type=int,
        default=None,
        help="Default serialized JSON character budget, clamped to [1000, 15000] (default: 12000)",
    )
    return parser


def _parse_int(source: Mapping[str, str], key: str, default: int) -> int:
    raw = source.get(key)
    if raw is None or raw == "":
        return default
    return int(raw)


def _parse_float(source: Mapping[str, str], key: str, default: float) -> float:
    raw = source.get(key)
    if raw is None or raw == "":
        return default
    return float(raw)


@dataclass(frozen=True)
class ServerConfig:
    github_api_base: str = "https://api.github.com"
    host: str = "127.0.0.1"
    port: int = 8765
    timeout: float = 25.0
    cache_max_entries: int = 256
    cache_max_bytes: int = 33_554_432
    cache_ttl_seconds: float = 300.0
    max_file_bytes: int = 2_097_152
    max_scan_pages: int = 30
    default_max_chars: int = DEFAULT_MAX_CHARS

    def __post_init__(self) -> None:
        normalized_base = validate_api_base(self.github_api_base)
        object.__setattr__(self, "github_api_base", normalized_base)
        if not self.host.strip():
            raise ValueError("host must be non-empty")
        if not (1 <= self.port <= 65535):
            raise ValueError(f"port must be in 1..65535, got {self.port}")
        if self.timeout <= 0:
            raise ValueError(f"timeout must be > 0, got {self.timeout}")
        if self.cache_max_entries < 1:
            raise ValueError(f"cache_max_entries must be >= 1, got {self.cache_max_entries}")
        if self.cache_max_bytes < 1024:
            raise ValueError(f"cache_max_bytes must be >= 1024, got {self.cache_max_bytes}")
        if self.cache_ttl_seconds <= 0:
            raise ValueError(f"cache_ttl_seconds must be > 0, got {self.cache_ttl_seconds}")
        if self.max_file_bytes < 1024:
            raise ValueError(f"max_file_bytes must be >= 1024, got {self.max_file_bytes}")
        if self.max_scan_pages < 1:
            raise ValueError(f"max_scan_pages must be >= 1, got {self.max_scan_pages}")
        clamped = clamp_max_chars(self.default_max_chars)
        object.__setattr__(self, "default_max_chars", clamped)

    @classmethod
    def from_env_and_args(
        cls,
        argv: Sequence[str] | None = None,
        env: Mapping[str, str] | None = None,
    ) -> "ServerConfig":
        environ = os.environ if env is None else env
        ns = build_arg_parser().parse_args(list(argv) if argv is not None else None)

        api_base = (
            ns.github_api_base
            if ns.github_api_base is not None
            else environ.get("GITHUB_API_BASE", "https://api.github.com")
        )
        host = (
            ns.host
            if ns.host is not None
            else environ.get("GITHUB_REVIEW_MCP_HOST", "127.0.0.1")
        )
        port = (
            ns.port
            if ns.port is not None
            else _parse_int(environ, "GITHUB_REVIEW_MCP_PORT", 8765)
        )
        timeout = (
            ns.timeout
            if ns.timeout is not None
            else _parse_float(environ, "GITHUB_REVIEW_MCP_TIMEOUT", 25.0)
        )
        cache_max_entries = (
            ns.cache_max_entries
            if ns.cache_max_entries is not None
            else _parse_int(environ, "GITHUB_REVIEW_MCP_CACHE_MAX_ENTRIES", 256)
        )
        cache_max_bytes = (
            ns.cache_max_bytes
            if ns.cache_max_bytes is not None
            else _parse_int(environ, "GITHUB_REVIEW_MCP_CACHE_MAX_BYTES", 33_554_432)
        )
        cache_ttl_seconds = (
            ns.cache_ttl_seconds
            if ns.cache_ttl_seconds is not None
            else _parse_float(environ, "GITHUB_REVIEW_MCP_CACHE_TTL_SECONDS", 300.0)
        )
        max_file_bytes = (
            ns.max_file_bytes
            if ns.max_file_bytes is not None
            else _parse_int(environ, "GITHUB_REVIEW_MCP_MAX_FILE_BYTES", 2_097_152)
        )
        max_scan_pages = (
            ns.max_scan_pages
            if ns.max_scan_pages is not None
            else _parse_int(environ, "GITHUB_REVIEW_MCP_MAX_SCAN_PAGES", 30)
        )
        max_chars = (
            ns.max_chars
            if ns.max_chars is not None
            else _parse_int(environ, "GITHUB_REVIEW_MCP_MAX_CHARS", DEFAULT_MAX_CHARS)
        )
        return cls(
            github_api_base=api_base,
            host=host,
            port=port,
            timeout=timeout,
            cache_max_entries=cache_max_entries,
            cache_max_bytes=cache_max_bytes,
            cache_ttl_seconds=cache_ttl_seconds,
            max_file_bytes=max_file_bytes,
            max_scan_pages=max_scan_pages,
            default_max_chars=max_chars,
        )
