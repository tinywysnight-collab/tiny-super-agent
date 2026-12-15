"""Structured MCP error and result builders."""

import json
from typing import Any, Literal

from mcp.types import CallToolResult, TextContent

ErrorCode = Literal[
    "forbidden",
    "rate_limited",
    "not_found",
    "pr_revision_changed",
    "tree_revision_changed",
    "file_revision_changed",
    "comments_changed",
    "cursor_mismatch",
    "invalid_argument",
    "unsupported_file",
    "file_too_large",
    "redirect_blocked",
    "upstream_error",
]

ErrorAction = Literal[
    "wait_and_retry",
    "restart_from_page_1",
    "fix_arguments",
    "check_permissions_or_target",
]


MAX_ERROR_SERIALIZED_CHARS = 950
HARD_MAX_SERIALIZED_CHARS = 15000


def redact_token(text: str, token: str | None) -> str:
    if not token:
        return text
    return text.replace(token, "[REDACTED]")


def _fit_error_envelope(structured: dict[str, Any], max_chars: int) -> str:
    """Ensure the serialized error JSON stays <= max_chars while preserving structured fields."""
    summary = json.dumps(structured, ensure_ascii=False)
    if len(summary) <= max_chars:
        return summary

    orig_msg = str(structured.get("message") or "")
    lo, hi = 0, len(orig_msg)
    best_msg = ""
    while lo <= hi:
        mid = (lo + hi) // 2
        candidate = (orig_msg[:mid] + "...") if mid < len(orig_msg) else orig_msg
        structured["message"] = candidate
        if len(json.dumps(structured, ensure_ascii=False)) <= max_chars:
            best_msg = candidate
            lo = mid + 1
        else:
            hi = mid - 1
    structured["message"] = best_msg
    summary = json.dumps(structured, ensure_ascii=False)
    if len(summary) > max_chars:
        structured["message"] = ""
        summary = json.dumps(structured, ensure_ascii=False)
    return summary


def build_error_result(
    error_code: ErrorCode,
    message: str,
    *,
    retryable: bool,
    action: ErrorAction,
    retry_after_seconds: int | None = None,
    rate_limit_reset: str | None = None,
    current_revision: str | None = None,
) -> CallToolResult:
    structured: dict[str, Any] = {
        "error_code": error_code,
        "message": message,
        "retryable": retryable,
        "action": action,
        "retry_after_seconds": retry_after_seconds,
        "rate_limit_reset": rate_limit_reset,
        "current_revision": current_revision,
    }
    summary = _fit_error_envelope(structured, MAX_ERROR_SERIALIZED_CHARS)
    return CallToolResult(
        isError=True,
        content=[TextContent(type="text", text=summary)],
        structuredContent=structured,
    )


def build_success_result(
    payload: dict[str, Any],
    serialized: str | None = None,
    *,
    max_chars: int | None = None,
) -> CallToolResult:
    text = serialized if serialized is not None else json.dumps(payload, ensure_ascii=False)
    limit = min(max_chars, HARD_MAX_SERIALIZED_CHARS) if max_chars is not None else HARD_MAX_SERIALIZED_CHARS
    if len(text) > limit:
        raise ToolFailure(
            "invalid_argument",
            f"max_chars={limit} is too small to fit response metadata; increase max_chars.",
            retryable=False,
            action="fix_arguments",
        )
    return CallToolResult(
        isError=False,
        content=[TextContent(type="text", text=text)],
        structuredContent=payload,
    )


class ToolFailure(Exception):
    def __init__(
        self,
        error_code: ErrorCode,
        message: str,
        *,
        retryable: bool,
        action: ErrorAction,
        retry_after_seconds: int | None = None,
        rate_limit_reset: str | None = None,
        current_revision: str | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.retryable = retryable
        self.action = action
        self.retry_after_seconds = retry_after_seconds
        self.rate_limit_reset = rate_limit_reset
        self.current_revision = current_revision

    def to_call_tool_result(self) -> CallToolResult:
        return build_error_result(
            self.error_code,
            self.message,
            retryable=self.retryable,
            action=self.action,
            retry_after_seconds=self.retry_after_seconds,
            rate_limit_reset=self.rate_limit_reset,
            current_revision=self.current_revision,
        )
