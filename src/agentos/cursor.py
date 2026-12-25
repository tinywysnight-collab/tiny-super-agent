"""Shared HMAC-SHA256 pagination cursors for context discovery and MCP resource tools."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from collections.abc import Mapping
from typing import Any

from .store import Problem


def encode_cursor(secret_seed: str, payload: Mapping[str, Any]) -> str:
    raw = json.dumps(dict(payload), sort_keys=True, separators=(",", ":")).encode("utf-8")
    sig = hmac.new(secret_seed.encode("utf-8"), raw, hashlib.sha256).hexdigest()[:20]
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return f"{b64}.{sig}"


def decode_cursor(
    secret_seed: str,
    cursor: str,
    *,
    expected: Mapping[str, Any],
) -> int:
    if not isinstance(cursor, str) or "." not in cursor or len(cursor) > 512:
        raise Problem(422, "invalid_cursor")
    b64_part, sig_part = cursor.rsplit(".", 1)
    pad = "=" * ((4 - (len(b64_part) % 4)) % 4)
    try:
        raw = base64.urlsafe_b64decode((b64_part + pad).encode("ascii"))
        exp_sig = hmac.new(secret_seed.encode("utf-8"), raw, hashlib.sha256).hexdigest()[:20]
        if not hmac.compare_digest(sig_part, exp_sig):
            raise Problem(422, "invalid_cursor")
        parsed = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise Problem(422, "invalid_cursor") from exc
    if not isinstance(parsed, Mapping):
        raise Problem(422, "invalid_cursor")
    for k, exp_v in expected.items():
        if parsed.get(k) != exp_v:
            raise Problem(422, "invalid_cursor")
    offset = parsed.get("offset")
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        raise Problem(422, "invalid_cursor")
    return offset
