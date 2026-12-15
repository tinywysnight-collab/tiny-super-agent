"""Snapshot- and filter-bound base64url cursor codec and serialized JSON budget helpers."""

import base64
import binascii
import hashlib
import json
from collections.abc import Callable, Mapping
from typing import Any

from .errors import ToolFailure


def compute_filter_hash(spec: Mapping[str, Any]) -> str:
    canonical = json.dumps(spec, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def encode_cursor(
    tool: str,
    target: str,
    revision: str,
    filter_hash: str,
    position: Mapping[str, Any],
) -> str:
    envelope = {
        "v": 1,
        "t": tool,
        "g": target,
        "r": revision,
        "f": filter_hash,
        "p": dict(position),
    }
    raw = json.dumps(envelope, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def decode_cursor(
    cursor: str,
    *,
    expected_tool: str,
    expected_target: str,
    expected_filter_hash: str,
) -> tuple[str, dict[str, Any]]:
    if not cursor or not isinstance(cursor, str):
        raise ToolFailure(
            "invalid_argument",
            "Malformed pagination cursor.",
            retryable=False,
            action="fix_arguments",
        )
    padding = "=" * (-len(cursor) % 4)
    try:
        decoded_bytes = base64.urlsafe_b64decode((cursor + padding).encode("ascii"))
        envelope = json.loads(decoded_bytes.decode("utf-8"))
    except (UnicodeEncodeError, UnicodeDecodeError, binascii.Error, ValueError) as exc:
        raise ToolFailure(
            "invalid_argument",
            "Malformed pagination cursor.",
            retryable=False,
            action="fix_arguments",
        ) from exc

    if (
        not isinstance(envelope, dict)
        or envelope.get("v") != 1
        or not isinstance(envelope.get("t"), str)
        or not isinstance(envelope.get("g"), str)
        or not isinstance(envelope.get("r"), str)
        or not isinstance(envelope.get("f"), str)
        or not isinstance(envelope.get("p"), dict)
    ):
        raise ToolFailure(
            "invalid_argument",
            "Malformed pagination cursor envelope.",
            retryable=False,
            action="fix_arguments",
        )

    if (
        envelope["t"] != expected_tool
        or envelope["g"] != expected_target
        or envelope["f"] != expected_filter_hash
    ):
        raise ToolFailure(
            "cursor_mismatch",
            (
                "Pagination cursor does not match the current tool, target, or filter arguments. "
                "Restart pagination from page 1 without a cursor."
            ),
            retryable=False,
            action="restart_from_page_1",
        )

    return envelope["r"], dict(envelope["p"])


def serialize_payload(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False)


def serialized_len(payload: Mapping[str, Any]) -> int:
    return len(serialize_payload(payload))


def fit_text_slice(
    text: str,
    start: int,
    max_chars: int,
    build_probe: Callable[[str, int], Mapping[str, Any]],
) -> int:
    """Return the largest end > start such that serialized_len(build_probe(...)) <= max_chars."""
    total = len(text)
    if start >= total:
        if serialized_len(build_probe("", total)) > max_chars:
            raise ToolFailure(
                "invalid_argument",
                f"max_chars={max_chars} is too small to fit response metadata; increase max_chars.",
                retryable=False,
                action="fix_arguments",
            )
        return total

    # Fast check: does the entire remaining suffix fit?
    full_suffix = text[start:]
    if serialized_len(build_probe(full_suffix, total)) <= max_chars:
        return total

    # Verify at least 1 character fits
    if serialized_len(build_probe(text[start : start + 1], start + 1)) > max_chars:
        raise ToolFailure(
            "invalid_argument",
            f"max_chars={max_chars} is too small to fit response metadata; increase max_chars.",
            retryable=False,
            action="fix_arguments",
        )

    lo = 1
    hi = total - start
    best = 1
    while lo <= hi:
        mid = (lo + hi) // 2
        candidate = text[start : start + mid]
        if serialized_len(build_probe(candidate, start + mid)) <= max_chars:
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    return start + best
