"""Per-request Bearer PAT authentication context and outer ASGI wrapper."""

import hashlib
from collections.abc import AsyncIterator, Callable, Iterable, MutableMapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from starlette.applications import Starlette


@dataclass
class AuthContext:
    token: str
    token_digest: str
    upstream_unauthorized: bool = False


class GitHubAuthError(Exception):
    """Raised when GitHub rejects the caller's Bearer token with HTTP 401."""


_current_auth: ContextVar[AuthContext | None] = ContextVar("github_review_mcp_auth", default=None)


def current_auth() -> AuthContext:
    ctx = _current_auth.get()
    if ctx is None:
        raise RuntimeError("No active AuthContext in current request")
    return ctx


@asynccontextmanager
async def set_test_auth(token: str) -> AsyncIterator[AuthContext]:
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    ctx = AuthContext(token=token, token_digest=digest)
    reset = _current_auth.set(ctx)
    try:
        yield ctx
    finally:
        _current_auth.reset(reset)


def extract_bearer_token(headers: Iterable[tuple[bytes, bytes]]) -> str | None:
    raw_value: str | None = None
    for name, val in headers:
        if name.lower() == b"authorization":
            try:
                raw_value = val.decode("latin-1")
            except UnicodeDecodeError:
                return None
            break
    if raw_value is None:
        return None
    parts = raw_value.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    if not token or any(ch in token for ch in ("\r", "\n", "\x00", " ", "\t")):
        return None
    return token


async def _send_json(
    send: Any,
    status: int,
    body: bytes,
    *,
    extra_headers: list[tuple[bytes, bytes]] | None = None,
) -> None:
    headers: list[tuple[bytes, bytes]] = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode("ascii")),
    ]
    if extra_headers:
        headers.extend(extra_headers)
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body, "more_body": False})


class ReviewASGIApp:
    """Outer ASGI wrapper managing process lifespan, /healthz, and Bearer/401 enforcement."""

    def __init__(
        self,
        inner_app: Starlette,
        resource_lifespan: Callable[[], AbstractAsyncContextManager[None]],
    ) -> None:
        self._inner = inner_app
        self._resource_lifespan = resource_lifespan

    @asynccontextmanager
    async def lifespan(self) -> AsyncIterator[None]:
        async with (
            self._resource_lifespan(),
            self._inner.router.lifespan_context(self._inner),
        ):
            yield

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        scope_type = scope.get("type")
        if scope_type == "lifespan":
            await self._handle_lifespan(receive, send)
            return
        if scope_type != "http":
            await self._inner(scope, receive, send)
            return

        path: str = scope.get("path", "")
        method: str = scope.get("method", "GET").upper()

        if path == "/healthz":
            if method in ("GET", "HEAD"):
                body = b"" if method == "HEAD" else b'{"status":"ok"}'
                await _send_json(send, 200, body)
            else:
                await _send_json(send, 405, b'{"error":"method_not_allowed"}')
            return

        if path in ("/mcp", "/mcp/"):
            token = extract_bearer_token(scope.get("headers") or ())
            if token is None:
                await _send_json(
                    send,
                    401,
                    b'{"error":"unauthorized","detail":"Missing or invalid Bearer token"}',
                    extra_headers=[(b"www-authenticate", b"Bearer")],
                )
                return

            digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
            ctx = AuthContext(token=token, token_digest=digest)
            reset = _current_auth.set(ctx)
            sent_401 = False

            async def wrapped_send(message: MutableMapping[str, Any]) -> None:
                nonlocal sent_401
                if ctx.upstream_unauthorized:
                    msg_type = message.get("type")
                    if msg_type == "http.response.start":
                        return
                    if msg_type == "http.response.body":
                        if not message.get("more_body", False) and not sent_401:
                            sent_401 = True
                            await _send_json(
                                send,
                                401,
                                (
                                    b'{"error":"github_unauthorized",'
                                    b'"detail":"GitHub rejected the supplied Bearer token"}'
                                ),
                                extra_headers=[(b"www-authenticate", b"Bearer")],
                            )
                        return
                await send(message)

            try:
                await self._inner(scope, receive, wrapped_send)
            finally:
                _current_auth.reset(reset)
            return

        await _send_json(send, 404, b'{"error":"not_found"}')

    async def _handle_lifespan(self, receive: Any, send: Any) -> None:
        msg = await receive()
        if msg.get("type") != "lifespan.startup":
            return
        try:
            async with self.lifespan():
                await send({"type": "lifespan.startup.complete"})
                while True:
                    next_msg = await receive()
                    if next_msg.get("type") == "lifespan.shutdown":
                        break
        except Exception as exc:  # noqa: BLE001  # pragma: no cover
            await send({"type": "lifespan.startup.failed", "message": str(exc)})
            return
        await send({"type": "lifespan.shutdown.complete"})
