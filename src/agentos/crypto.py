"""Shared Fernet/MultiFernet symmetric encryption helper for server-side credentials."""

import json
import os

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from .store import Problem

_CONTEXT_TAG = "__agentos_ctx__"


def cipher() -> MultiFernet:
    raw = os.getenv("AGENTOS_CREDENTIAL_KEY", "")
    keys = [part.strip() for part in raw.split(",") if part.strip()]
    if not keys:
        raise Problem(503, "credential_key_missing", definite=True)
    try:
        return MultiFernet([Fernet(k) for k in keys])
    except ValueError as exc:
        raise Problem(503, "credential_key_invalid", definite=True) from exc


def encrypt_secret(value: str, *, context: str = "") -> bytes:
    """Encrypt `value` with optional authenticated `context` binding."""
    payload = (
        json.dumps({_CONTEXT_TAG: context, "v": value}, separators=(",", ":"))
        if context
        else value
    )
    return cipher().encrypt(payload.encode("utf-8"))


def decrypt_secret(token: bytes | memoryview | str, *, context: str = "") -> str:
    """Decrypt `token` and enforce matching `context` on tagged envelopes (accepting legacy untagged rows)."""
    raw_tok = token.encode("ascii") if isinstance(token, str) else bytes(token)
    plaintext = cipher().decrypt(raw_tok).decode("utf-8")
    if plaintext.startswith('{"' + _CONTEXT_TAG + '":'):
        try:
            parsed = json.loads(plaintext)
        except ValueError:
            parsed = None
        if (
            isinstance(parsed, dict)
            and _CONTEXT_TAG in parsed
            and isinstance(parsed.get("v"), str)
        ):
            if parsed.get(_CONTEXT_TAG) != context:
                raise InvalidToken
            return str(parsed["v"])
    return plaintext
