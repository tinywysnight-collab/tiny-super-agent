"""Public HTTP/HTTPS single-page fetcher with SSRF dial pinning, redirect revalidation, and bounded text extraction."""

from __future__ import annotations

import asyncio
import codecs
import inspect
import ipaddress
import re
import socket
import ssl
import zlib
from collections.abc import AsyncIterable, AsyncIterator, Awaitable, Callable, Iterable, Sequence
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpcore
import httpx

from .general_tools import strip_url_for_diagnostics
from .store import Problem

MAX_URL_CHARS = 2048
MAX_FETCH_BYTES = 1_048_576  # 1 MiB wire and 1 MiB decoded
MAX_FETCH_TEXT_CHARS = 24_000
MAX_FETCH_REDIRECTS = 3
DEFAULT_FETCH_TIMEOUT_SECONDS = 10.0

_ALLOWED_CONTENT_TYPES: frozenset[str] = frozenset(
    {
        "text/html",
        "application/xhtml+xml",
        "text/plain",
        "text/markdown",
        "text/x-markdown",
    }
)

_BLOCKED_HOST_EXACT: frozenset[str] = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "broadcasthost",
        "ip6-localhost",
        "ip6-loopback",
        "metadata.google.internal",
        "instance-data",
    }
)

_BLOCKED_HOST_SUFFIXES: tuple[str, ...] = (
    ".localhost",
    ".local",
    ".internal",
    ".home.arpa",
    ".intranet",
    ".corp",
    ".lan",
    ".localdomain",
)

_IPV4_DENY_NETS: tuple[ipaddress.IPv4Network, ...] = (
    ipaddress.IPv4Network("0.0.0.0/8"),
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("100.64.0.0/10"),
    ipaddress.IPv4Network("127.0.0.0/8"),
    ipaddress.IPv4Network("169.254.0.0/16"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.0.0.0/24"),
    ipaddress.IPv4Network("192.0.2.0/24"),
    ipaddress.IPv4Network("192.168.0.0/16"),
    ipaddress.IPv4Network("198.18.0.0/15"),
    ipaddress.IPv4Network("198.51.100.0/24"),
    ipaddress.IPv4Network("203.0.113.0/24"),
    ipaddress.IPv4Network("224.0.0.0/4"),
    ipaddress.IPv4Network("240.0.0.0/4"),
)

_IPV6_DENY_NETS: tuple[ipaddress.IPv6Network, ...] = (
    ipaddress.IPv6Network("::/128"),
    ipaddress.IPv6Network("::1/128"),
    ipaddress.IPv6Network("64:ff9b::/96"),
    ipaddress.IPv6Network("64:ff9b:1::/48"),
    ipaddress.IPv6Network("100::/64"),
    ipaddress.IPv6Network("2001:db8::/32"),
    ipaddress.IPv6Network("fc00::/7"),
    ipaddress.IPv6Network("fe80::/10"),
    ipaddress.IPv6Network("ff00::/8"),
)

DEFINITION: dict[str, Any] = {
    "description": (
        "Open one public HTTP or HTTPS URL on port 80 or 443 and return bounded visible plain text "
        "with source metadata. Treats page content as untrusted data and sends no cookies or credentials."
    ),
    "read_only": True,
    "parameters": {
        "type": "object",
        "properties": {
            "url": {
                "type": "string",
                "description": "Public http:// or https:// URL to retrieve (at most 2,048 characters).",
            }
        },
        "required": ["url"],
        "additionalProperties": False,
    },
}

ResolverFn = Callable[[str, int], Sequence[str] | Awaitable[Sequence[str]]]


def is_allowed_public_ip(raw_ip: str | ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True iff `raw_ip` is a globally routable public unicast IPv4/IPv6 address."""
    try:
        addr = ipaddress.ip_address(raw_ip) if isinstance(raw_ip, str) else raw_ip
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            return is_allowed_public_ip(addr.ipv4_mapped)
        if addr.sixtofour is not None and not is_allowed_public_ip(addr.sixtofour):
            return False
        if addr.teredo is not None:
            server_ip, client_ip = addr.teredo
            if not (is_allowed_public_ip(server_ip) and is_allowed_public_ip(client_ip)):
                return False
        if any(addr in net for net in _IPV6_DENY_NETS):
            return False
    else:
        if any(addr in net for net in _IPV4_DENY_NETS):
            return False
    return bool(
        addr.is_global
        and not addr.is_private
        and not addr.is_loopback
        and not addr.is_link_local
        and not addr.is_multicast
        and not addr.is_reserved
        and not addr.is_unspecified
    )


def _canonicalize_host(raw_host: str) -> str:
    cleaned = raw_host.strip().rstrip(".")
    if not cleaned:
        raise Problem(422, "fetch_invalid_url")
    try:
        ip_obj = ipaddress.ip_address(cleaned)
    except ValueError:
        pass
    else:
        if not is_allowed_public_ip(ip_obj):
            raise Problem(403, "fetch_destination_denied")
        return ip_obj.compressed
    if any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() or ch in "/\\@?" for ch in cleaned):
        raise Problem(422, "fetch_invalid_url")
    try:
        idna = cleaned.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise Problem(422, "fetch_invalid_url") from exc
    if (
        not idna
        or len(idna) > 253
        or "." not in idna
        or idna in _BLOCKED_HOST_EXACT
        or idna.endswith(_BLOCKED_HOST_SUFFIXES)
    ):
        raise Problem(403, "fetch_destination_denied")
    return idna


def validate_public_fetch_url(raw_url: str) -> tuple[str, str, int, str, str]:
    """Validate URL policy and return `(scheme, canonical_host, port, request_url, safe_provenance_url)`."""
    if not isinstance(raw_url, str):
        raise Problem(422, "fetch_invalid_url")
    trimmed = raw_url.strip()
    if (
        not trimmed
        or len(trimmed) > MAX_URL_CHARS
        or any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in trimmed)
    ):
        raise Problem(422, "fetch_invalid_url")
    try:
        parts = urlsplit(trimmed)
    except ValueError as exc:
        raise Problem(422, "fetch_invalid_url") from exc
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise Problem(422, "fetch_invalid_url")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise Problem(422, "fetch_invalid_url")
    try:
        explicit_port = parts.port
    except ValueError as exc:
        raise Problem(422, "fetch_invalid_url") from exc
    default_port = 443 if scheme == "https" else 80
    if explicit_port is not None and explicit_port != default_port:
        raise Problem(403, "fetch_destination_denied")
    if not parts.hostname:
        raise Problem(422, "fetch_invalid_url")
    canonical_host = _canonicalize_host(parts.hostname)
    netloc = f"[{canonical_host}]" if ":" in canonical_host else canonical_host
    path = parts.path or "/"
    request_url = urlunsplit((scheme, netloc, path, parts.query, ""))
    safe_url = strip_url_for_diagnostics(urlunsplit((scheme, netloc, path, "", "")))
    return scheme, canonical_host, default_port, request_url, safe_url


def _resolve_system_dns(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    seen: list[str] = []
    for _family, _socktype, _proto, _canon, sockaddr in infos:
        ip_str = str(sockaddr[0]).split("%", 1)[0]
        if ip_str and ip_str not in seen:
            seen.append(ip_str)
    return seen


class PinnedPublicNetworkBackend(httpcore.AsyncNetworkBackend):
    """Resolve and validate all A/AAAA answers in-hook, then dial the approved public IP directly."""

    def __init__(
        self,
        *,
        resolver: ResolverFn | None = None,
        inner: httpcore.AsyncNetworkBackend | None = None,
        allow_any_port: bool = False,
    ) -> None:
        self._resolver = resolver
        self._inner = inner if inner is not None else httpcore.AnyIOBackend()
        self._allow_any_port = allow_any_port

    async def _resolve_ips(self, host: str, port: int) -> list[str]:
        try:
            ip_obj = ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            if not is_allowed_public_ip(ip_obj):
                raise Problem(403, "fetch_destination_denied")
            return [ip_obj.compressed]

        canonical = _canonicalize_host(host)
        if self._resolver is not None:
            res = self._resolver(canonical, port)
            if inspect.isawaitable(res):
                answers = list(await res)
            else:
                answers = list(res)
        else:
            try:
                answers = await asyncio.to_thread(_resolve_system_dns, canonical, port)
            except OSError as exc:
                raise Problem(502, "fetch_network_error") from exc
        if not answers:
            raise Problem(502, "fetch_network_error")
        validated: list[str] = []
        for raw in answers:
            clean_raw = str(raw).strip().split("%", 1)[0]
            try:
                parsed = ipaddress.ip_address(clean_raw)
            except ValueError as exc:
                raise Problem(403, "fetch_destination_denied") from exc
            if not is_allowed_public_ip(parsed):
                raise Problem(403, "fetch_destination_denied")
            if parsed.compressed not in validated:
                validated.append(parsed.compressed)
        return validated

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        if self._allow_any_port:
            if not (1 <= port <= 65535):
                raise Problem(403, "fetch_destination_denied")
        elif port not in (80, 443):
            raise Problem(403, "fetch_destination_denied")
        approved_ips = await self._resolve_ips(host, port)
        last_exc: Exception | None = None
        for ip_literal in approved_ips:
            try:
                stream = await self._inner.connect_tcp(
                    ip_literal,
                    port,
                    timeout=timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except Problem:
                raise
            except (OSError, httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                last_exc = exc
                continue
            peer = stream.get_extra_info("peername")
            if isinstance(peer, tuple) and peer:
                peer_ip = str(peer[0]).split("%", 1)[0]
                if not is_allowed_public_ip(peer_ip):
                    await stream.aclose()
                    raise Problem(403, "fetch_destination_denied")
            return stream
        if isinstance(last_exc, httpcore.ConnectTimeout):
            raise Problem(504, "fetch_timeout") from last_exc
        raise Problem(502, "fetch_network_error") from last_exc

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        raise Problem(403, "fetch_destination_denied")

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)


class _HttpcoreAsyncByteStream(httpx.AsyncByteStream):
    def __init__(self, stream: AsyncIterable[bytes], *, request: httpx.Request) -> None:
        self._stream = stream
        self._request = request

    async def __aiter__(self) -> AsyncIterator[bytes]:
        try:
            async for part in self._stream:
                yield part
        except Problem:
            raise
        except httpcore.ReadTimeout as exc:
            raise httpx.ReadTimeout(str(exc), request=self._request) from exc
        except httpcore.TimeoutException as exc:
            raise httpx.TimeoutException(str(exc), request=self._request) from exc
        except httpcore.RemoteProtocolError as exc:
            raise httpx.RemoteProtocolError(str(exc), request=self._request) from exc
        except (httpcore.NetworkError, httpcore.ProtocolError, OSError, ssl.SSLError) as exc:
            raise httpx.ReadError(str(exc), request=self._request) from exc

    async def aclose(self) -> None:
        aclose_fn = getattr(self._stream, "aclose", None)
        if callable(aclose_fn):
            res = aclose_fn()
            if inspect.isawaitable(res):
                await res


class PinnedAsyncTransport(httpx.AsyncBaseTransport):
    """httpx AsyncBaseTransport backed by httpcore.AsyncConnectionPool + PinnedPublicNetworkBackend."""

    def __init__(
        self,
        *,
        network_backend: PinnedPublicNetworkBackend | None = None,
        allow_any_port: bool = False,
    ) -> None:
        self.network_backend = (
            network_backend
            if network_backend is not None
            else PinnedPublicNetworkBackend(allow_any_port=allow_any_port)
        )
        self._pool = httpcore.AsyncConnectionPool(
            ssl_context=ssl.create_default_context(),
            proxy=None,
            max_connections=20,
            max_keepalive_connections=10,
            keepalive_expiry=5.0,
            http1=True,
            http2=False,
            retries=0,
            network_backend=self.network_backend,
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        assert isinstance(request.stream, httpx.AsyncByteStream)
        req = httpcore.Request(
            method=request.method,
            url=httpcore.URL(
                scheme=request.url.raw_scheme,
                host=request.url.raw_host,
                port=request.url.port,
                target=request.url.raw_path,
            ),
            headers=request.headers.raw,
            content=request.stream,
            extensions=request.extensions,
        )
        try:
            resp = await self._pool.handle_async_request(req)
        except Problem:
            raise
        except httpcore.ConnectTimeout as exc:
            raise httpx.ConnectTimeout(str(exc), request=request) from exc
        except httpcore.ReadTimeout as exc:
            raise httpx.ReadTimeout(str(exc), request=request) from exc
        except httpcore.WriteTimeout as exc:
            raise httpx.WriteTimeout(str(exc), request=request) from exc
        except httpcore.PoolTimeout as exc:
            raise httpx.PoolTimeout(str(exc), request=request) from exc
        except httpcore.TimeoutException as exc:
            raise httpx.TimeoutException(str(exc), request=request) from exc
        except httpcore.RemoteProtocolError as exc:
            raise httpx.RemoteProtocolError(str(exc), request=request) from exc
        except httpcore.ProtocolError as exc:
            raise httpx.ProtocolError(str(exc), request=request) from exc
        except (httpcore.NetworkError, OSError, ssl.SSLError) as exc:
            raise httpx.ConnectError(str(exc), request=request) from exc

        assert isinstance(resp.stream, AsyncIterable)
        return httpx.Response(
            status_code=resp.status,
            headers=resp.headers,
            stream=_HttpcoreAsyncByteStream(resp.stream, request=request),
            extensions=resp.extensions,
        )

    async def aclose(self) -> None:
        await self._pool.aclose()


_IGNORED_HTML_CONTAINERS: frozenset[str] = frozenset(
    {"script", "style", "noscript", "template", "svg", "canvas", "iframe", "object"}
)
_BLOCK_BREAK_TAGS: frozenset[str] = frozenset(
    {
        "p",
        "div",
        "section",
        "article",
        "main",
        "header",
        "footer",
        "aside",
        "nav",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "li",
        "ul",
        "ol",
        "tr",
        "td",
        "th",
        "br",
        "hr",
        "pre",
        "blockquote",
        "dd",
        "dt",
        "figcaption",
    }
)


class _VisibleHTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._ignored_stack: list[str] = []
        self._in_head = False
        self._in_title = False
        self._title_parts: list[str] = []
        self._text_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if lower == "head":
            self._in_head = True
            return
        if lower == "title":
            self._in_title = True
            return
        if lower in _IGNORED_HTML_CONTAINERS:
            self._ignored_stack.append(lower)
            return
        if not self._ignored_stack and lower in _BLOCK_BREAK_TAGS:
            self._text_parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower == "head":
            self._in_head = False
            self._in_title = False
            return
        if lower == "title":
            self._in_title = False
            return
        if self._ignored_stack and lower in self._ignored_stack:
            while self._ignored_stack:
                popped = self._ignored_stack.pop()
                if popped == lower:
                    break
            return
        if not self._ignored_stack and lower in _BLOCK_BREAK_TAGS:
            self._text_parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title and not self._ignored_stack:
            self._title_parts.append(data)
            return
        if self._ignored_stack or self._in_head:
            return
        self._text_parts.append(data)

    def extracted(self) -> tuple[str | None, str]:
        raw_title = re.sub(r"\s+", " ", "".join(self._title_parts)).strip()
        title = raw_title[:300] if raw_title else None
        raw_body = "".join(self._text_parts)
        lines = [re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in raw_body.splitlines()]
        collapsed: list[str] = []
        prev_blank = True
        for line in lines:
            if not line:
                if not prev_blank:
                    collapsed.append("")
                prev_blank = True
            else:
                collapsed.append(line)
                prev_blank = False
        return title, "\n".join(collapsed).strip()


def _parse_headers(raw_headers: Sequence[tuple[bytes, bytes]]) -> dict[str, str]:
    merged: dict[str, str] = {}
    for k_bytes, v_bytes in raw_headers:
        key = k_bytes.decode("latin-1", errors="replace").strip().lower()
        val = v_bytes.decode("latin-1", errors="replace").strip()
        if key in merged and key != "location":
            merged[key] = f"{merged[key]}, {val}"
        else:
            merged[key] = val
    return merged


def _parse_content_type(header_val: str) -> tuple[str, str]:
    parts = [p.strip() for p in header_val.split(";") if p.strip()]
    media_type = parts[0].lower() if parts else ""
    charset = "utf-8"
    for param in parts[1:]:
        if "=" in param:
            pk, pv = param.split("=", 1)
            if pk.strip().lower() == "charset":
                candidate = pv.strip().strip("\"'")
                if candidate:
                    try:
                        codecs.lookup(candidate)
                        charset = candidate
                    except LookupError:
                        charset = "utf-8"
    return media_type, charset


def _decompress_bounded_stream_chunk(
    decomp: Any,
    chunk: bytes,
    decoded_buf: bytearray,
) -> None:
    remaining = MAX_FETCH_BYTES + 1 - len(decoded_buf)
    if remaining <= 0:
        raise Problem(413, "fetch_response_too_large")
    try:
        piece = decomp.decompress(chunk, remaining)
    except zlib.error as exc:
        raise Problem(502, "fetch_network_error") from exc
    decoded_buf.extend(piece)
    if len(decoded_buf) > MAX_FETCH_BYTES or bool(decomp.unconsumed_tail):
        raise Problem(413, "fetch_response_too_large")


async def fetch_public_page(
    url: str,
    *,
    timeout_seconds: float = DEFAULT_FETCH_TIMEOUT_SECONDS,
    remaining_budget_seconds: float | None = None,
    network_backend: PinnedPublicNetworkBackend | None = None,
) -> dict[str, Any]:
    """Fetch one public HTTP/HTTPS document with dial-pinned SSRF protection and bounded text extraction."""
    orig_scheme, _orig_host, _orig_port, current_req_url, orig_safe_url = validate_public_fetch_url(url)
    eff_timeout = float(timeout_seconds)
    if remaining_budget_seconds is not None:
        eff_timeout = min(eff_timeout, float(remaining_budget_seconds))
    if eff_timeout <= 0:
        raise Problem(504, "fetch_timeout")

    backend = network_backend if network_backend is not None else PinnedPublicNetworkBackend()
    ssl_ctx = ssl.create_default_context()
    pool = httpcore.AsyncConnectionPool(
        ssl_context=ssl_ctx,
        proxy=None,
        max_connections=2,
        max_keepalive_connections=0,
        http1=True,
        http2=False,
        retries=0,
        network_backend=backend,
    )
    fixed_headers: list[tuple[bytes, bytes]] = [
        (b"User-Agent", b"AgentOS-WebFetch/1.0"),
        (
            b"Accept",
            b"text/html, text/plain, text/markdown, application/xhtml+xml;q=0.9",
        ),
        (b"Accept-Encoding", b"gzip, deflate"),
        (b"Connection", b"close"),
    ]
    current_scheme = orig_scheme
    final_safe_url = orig_safe_url

    try:
        async with asyncio.timeout(eff_timeout):
            for hop in range(MAX_FETCH_REDIRECTS + 1):
                hop_scheme, _hop_host, _hop_port, req_url, hop_safe_url = validate_public_fetch_url(
                    current_req_url
                )
                current_scheme = hop_scheme
                final_safe_url = hop_safe_url
                timeout_ext = {
                    "timeout": {
                        "connect": eff_timeout,
                        "read": eff_timeout,
                        "write": eff_timeout,
                        "pool": eff_timeout,
                    }
                }
                async with pool.stream(
                    "GET",
                    req_url,
                    headers=fixed_headers,
                    extensions=timeout_ext,
                ) as resp:
                    status_code = int(resp.status)
                    hdrs = _parse_headers(resp.headers)
                    if status_code in (301, 302, 303, 307, 308):
                        if hop >= MAX_FETCH_REDIRECTS:
                            raise Problem(502, "fetch_too_many_redirects")
                        location = hdrs.get("location", "").strip()
                        if not location:
                            raise Problem(502, "fetch_http_error")
                        resolved_target = urljoin(req_url, location)
                        next_scheme, _, _, next_req_url, _ = validate_public_fetch_url(
                            resolved_target
                        )
                        if current_scheme == "https" and next_scheme == "http":
                            raise Problem(403, "fetch_destination_denied")
                        current_req_url = next_req_url
                        continue

                    if status_code < 200 or status_code >= 300:
                        raise Problem(502, "fetch_http_error")

                    cl_raw = hdrs.get("content-length")
                    if cl_raw is not None:
                        try:
                            if int(cl_raw.split(",", 1)[0].strip()) > MAX_FETCH_BYTES:
                                raise Problem(413, "fetch_response_too_large")
                        except ValueError:
                            pass

                    media_type, charset = _parse_content_type(hdrs.get("content-type", ""))
                    if media_type not in _ALLOWED_CONTENT_TYPES:
                        raise Problem(415, "fetch_unsupported_content_type")

                    encoding = hdrs.get("content-encoding", "identity").strip().lower()
                    if encoding in ("", "identity"):
                        mode = "identity"
                        decomp = None
                    elif encoding in ("gzip", "x-gzip"):
                        mode = "gzip"
                        decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
                    elif encoding == "deflate":
                        mode = "deflate"
                        decomp = zlib.decompressobj()
                    else:
                        raise Problem(415, "fetch_unsupported_content_type")

                    wire_bytes = 0
                    decoded_buf = bytearray()
                    raw_deflate_buf: bytearray | None = bytearray() if mode == "deflate" else None
                    async for chunk in resp.aiter_stream():
                        if not chunk:
                            continue
                        wire_bytes += len(chunk)
                        if wire_bytes > MAX_FETCH_BYTES:
                            raise Problem(413, "fetch_response_too_large")
                        if mode == "identity":
                            decoded_buf.extend(chunk)
                            if len(decoded_buf) > MAX_FETCH_BYTES:
                                raise Problem(413, "fetch_response_too_large")
                        elif mode == "gzip":
                            assert decomp is not None
                            _decompress_bounded_stream_chunk(decomp, chunk, decoded_buf)
                        else:
                            assert decomp is not None
                            try:
                                _decompress_bounded_stream_chunk(decomp, chunk, decoded_buf)
                                raw_deflate_buf = None
                            except Problem as def_exc:
                                if def_exc.code == "fetch_network_error" and raw_deflate_buf is not None:
                                    raw_deflate_buf.extend(chunk)
                                    decomp = zlib.decompressobj(-zlib.MAX_WBITS)
                                    decoded_buf.clear()
                                    _decompress_bounded_stream_chunk(
                                        decomp, bytes(raw_deflate_buf), decoded_buf
                                    )
                                    raw_deflate_buf = None
                                else:
                                    raise

                    if decomp is not None:
                        try:
                            tail = decomp.flush(MAX_FETCH_BYTES + 1 - len(decoded_buf))
                        except zlib.error as exc:
                            raise Problem(502, "fetch_network_error") from exc
                        decoded_buf.extend(tail)
                        if len(decoded_buf) > MAX_FETCH_BYTES:
                            raise Problem(413, "fetch_response_too_large")

                    raw_bytes = bytes(decoded_buf)
                    if b"\x00" in raw_bytes[:4096]:
                        raise Problem(415, "fetch_unsupported_content_type")
                    decoded_text = raw_bytes.decode(charset, errors="replace")

                    title: str | None = None
                    if media_type in ("text/html", "application/xhtml+xml"):
                        parser = _VisibleHTMLTextExtractor()
                        parser.feed(decoded_text)
                        parser.close()
                        title, visible_text = parser.extracted()
                    else:
                        norm_lines = [line.rstrip() for line in decoded_text.splitlines()]
                        visible_text = "\n".join(norm_lines).strip()

                    if not visible_text:
                        raise Problem(422, "fetch_empty_content")

                    truncated = len(visible_text) > MAX_FETCH_TEXT_CHARS
                    bounded_text = (
                        visible_text[:MAX_FETCH_TEXT_CHARS] if truncated else visible_text
                    )
                    canonical_ctype = (
                        "text/html"
                        if media_type == "application/xhtml+xml"
                        else ("text/plain" if media_type in ("text/markdown", "text/x-markdown") else media_type)
                    )
                    return {
                        "original_url": orig_safe_url,
                        "final_url": final_safe_url,
                        "title": title,
                        "content_type": canonical_ctype,
                        "retrieved_at": datetime.now(UTC).isoformat(timespec="seconds"),
                        "truncated": truncated,
                        "text_chars": len(bounded_text),
                        "text": bounded_text,
                        "untrusted": True,
                    }
    except Problem:
        raise
    except (TimeoutError, httpcore.TimeoutException) as exc:
        raise Problem(504, "fetch_timeout") from exc
    except (httpcore.NetworkError, httpcore.ProtocolError, ssl.SSLError, OSError) as exc:
        raise Problem(502, "fetch_network_error") from exc
    finally:
        await pool.aclose()

    raise Problem(502, "fetch_too_many_redirects")
