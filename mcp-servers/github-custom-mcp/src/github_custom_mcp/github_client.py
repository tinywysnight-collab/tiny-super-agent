"""Read-only GitHub REST API client with per-request PAT injection and redirect safety."""

import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urljoin, urlsplit

import httpx

from .auth import GitHubAuthError, current_auth
from .config import ServerConfig
from .errors import ErrorAction, ErrorCode, ToolFailure, redact_token

_MAX_REDIRECTS = 3
_NEXT_LINK_RE = re.compile(r'<([^>]+)>\s*;\s*rel="next"')
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


def validate_segment(value: str, field_name: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value in (".", "..")
        or _CONTROL_RE.search(value)
        or any(ch in value for ch in ("/", "\\", "?", "#", " "))
    ):
        raise ToolFailure(
            "invalid_argument",
            f"Invalid {field_name}: must be a non-empty single path segment.",
            retryable=False,
            action="fix_arguments",
        )
    return value


def validate_ref(ref: str) -> str:
    if (
        not isinstance(ref, str)
        or not ref
        or ref in (".", "..")
        or ".." in ref.split("/")
        or _CONTROL_RE.search(ref)
        or any(ch in ref for ch in ("\\", "?", "#", " "))
    ):
        raise ToolFailure(
            "invalid_argument",
            "Invalid ref: must be a non-empty commit SHA, branch, or tag name.",
            retryable=False,
            action="fix_arguments",
        )
    return ref


def validate_repo_path(path: str) -> str:
    if not isinstance(path, str) or _CONTROL_RE.search(path) or "\\" in path:
        raise ToolFailure(
            "invalid_argument",
            "Invalid repository file path.",
            retryable=False,
            action="fix_arguments",
        )
    stripped = path.lstrip("/")
    if stripped.endswith("/"):
        stripped = stripped.rstrip("/")
    if not stripped:
        raise ToolFailure(
            "invalid_argument",
            "Invalid repository file path: path must be non-empty.",
            retryable=False,
            action="fix_arguments",
        )
    segments = stripped.split("/")
    if any(not seg or seg in (".", "..") for seg in segments):
        raise ToolFailure(
            "invalid_argument",
            "Invalid repository file path: relative '..' or empty segments are not allowed.",
            retryable=False,
            action="fix_arguments",
        )
    return "/".join(segments)


def validate_pull_number(pull_number: int) -> int:
    if isinstance(pull_number, bool) or not isinstance(pull_number, int) or pull_number < 1:
        raise ToolFailure(
            "invalid_argument",
            "Invalid pull_number: must be a positive integer >= 1.",
            retryable=False,
            action="fix_arguments",
        )
    return pull_number


def encode_segment(value: str) -> str:
    return quote(value, safe="")


def encode_repo_path(normalized_path: str) -> str:
    return quote(normalized_path, safe="/")


def _extract_next_link(headers: httpx.Headers) -> str | None:
    link = headers.get("link")
    if not link:
        return None
    match = _NEXT_LINK_RE.search(link)
    return match.group(1) if match else None


def _error_detail(response: httpx.Response, token: str) -> str:
    try:
        body = response.json()
        if isinstance(body, dict) and isinstance(body.get("message"), str):
            raw_msg = redact_token(body["message"].strip(), token)
            if len(raw_msg) > 300:
                return raw_msg[:300] + "..."
            return raw_msg
    except ValueError:
        pass
    text = response.text.strip()[:200]
    return redact_token(text or f"HTTP {response.status_code}", token)


def _is_rate_limited(response: httpx.Response, detail: str) -> bool:
    if response.status_code == 429:
        return True
    if response.status_code != 403:
        return False
    if response.headers.get("x-ratelimit-remaining") == "0":
        return True
    if "retry-after" in response.headers:
        return True
    lowered = detail.lower()
    return "rate limit" in lowered or "abuse detection" in lowered


def _parse_rate_limit_guidance(headers: httpx.Headers) -> tuple[int | None, str | None]:
    retry_after: int | None = None
    reset_iso: str | None = None
    raw_retry = headers.get("retry-after")
    if raw_retry and raw_retry.isdigit():
        retry_after = max(1, int(raw_retry))
    raw_reset = headers.get("x-ratelimit-reset")
    if raw_reset and raw_reset.isdigit():
        reset_epoch = int(raw_reset)
        reset_iso = datetime.fromtimestamp(reset_epoch, UTC).isoformat().replace("+00:00", "Z")
        if retry_after is None:
            retry_after = max(1, reset_epoch - int(time.time()))
    return retry_after, reset_iso


@dataclass(frozen=True)
class PaginatedList:
    items: list[dict[str, Any]]
    pages_fetched: int
    has_next_after_cap: bool


class GitHubClient:
    def __init__(self, config: ServerConfig, http: httpx.AsyncClient) -> None:
        self._config = config
        self._http = http
        self._api_base = config.github_api_base
        parsed = urlsplit(self._api_base)
        self._base_scheme = parsed.scheme.lower()
        self._base_netloc = parsed.netloc.lower()

    def _ensure_same_origin(self, url: str) -> None:
        parsed = urlsplit(url)
        if (parsed.scheme.lower(), parsed.netloc.lower()) != (
            self._base_scheme,
            self._base_netloc,
        ):
            raise ToolFailure(
                "redirect_blocked",
                "Blocked cross-origin URL outside configured GITHUB_API_BASE.",
                retryable=False,
                action="check_permissions_or_target",
            )

    async def _get_url(
        self,
        url: str,
        *,
        params: Mapping[str, str | int] | None = None,
        accept: str = "application/vnd.github+json",
    ) -> tuple[Any, httpx.Headers]:
        auth = current_auth()
        self._ensure_same_origin(url)
        current_url = url
        current_params: Mapping[str, str | int] | None = params

        for _ in range(_MAX_REDIRECTS + 1):
            headers = {
                "Authorization": f"Bearer {auth.token}",
                "Accept": accept,
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "github-custom-mcp/0.1",
            }
            try:
                response = await self._http.get(
                    current_url,
                    params=current_params,
                    headers=headers,
                )
            except httpx.HTTPError as exc:
                safe_msg = redact_token(str(exc) or exc.__class__.__name__, auth.token)
                raise ToolFailure(
                    "upstream_error",
                    f"GitHub REST request failed: {safe_msg}",
                    retryable=True,
                    action="wait_and_retry",
                ) from exc

            if response.status_code in (301, 302, 307, 308):
                location = response.headers.get("location")
                if not location:
                    raise ToolFailure(
                        "upstream_error",
                        "GitHub redirect response omitted Location header.",
                        retryable=False,
                        action="check_permissions_or_target",
                    )
                resolved = urljoin(current_url, location)
                self._ensure_same_origin(resolved)
                current_url = resolved
                current_params = None
                continue

            status = response.status_code
            if status == 401:
                auth.upstream_unauthorized = True
                raise GitHubAuthError("GitHub rejected the Bearer token (HTTP 401).")

            if 200 <= status < 300:
                try:
                    return response.json(), response.headers
                except ValueError as exc:
                    raise ToolFailure(
                        "upstream_error",
                        "GitHub returned invalid JSON payload.",
                        retryable=True,
                        action="wait_and_retry",
                    ) from exc

            detail = _error_detail(response, auth.token)
            if _is_rate_limited(response, detail):
                retry_after, reset_iso = _parse_rate_limit_guidance(response.headers)
                hint = (
                    f" Retry after {retry_after}s."
                    if retry_after is not None
                    else ""
                )
                raise ToolFailure(
                    "rate_limited",
                    f"GitHub API rate limit exceeded ({detail}).{hint}",
                    retryable=True,
                    action="wait_and_retry",
                    retry_after_seconds=retry_after,
                    rate_limit_reset=reset_iso,
                )
            if status == 403:
                raise ToolFailure(
                    "forbidden",
                    f"Forbidden: resource not accessible with the current token ({detail}).",
                    retryable=False,
                    action="check_permissions_or_target",
                )
            if status == 404:
                raise ToolFailure(
                    "not_found",
                    f"GitHub resource not found ({detail}).",
                    retryable=False,
                    action="check_permissions_or_target",
                )
            if status == 422:
                code: ErrorCode = (
                    "not_found" if "no commit found" in detail.lower() else "invalid_argument"
                )
                action: ErrorAction = (
                    "check_permissions_or_target" if code == "not_found" else "fix_arguments"
                )
                raise ToolFailure(
                    code,
                    f"GitHub rejected request ({detail}).",
                    retryable=False,
                    action=action,
                )
            raise ToolFailure(
                "upstream_error",
                f"GitHub upstream HTTP {status} ({detail}).",
                retryable=status >= 500,
                action="wait_and_retry" if status >= 500 else "check_permissions_or_target",
            )

        raise ToolFailure(
            "upstream_error",
            "Exceeded maximum same-origin redirects from GitHub API.",
            retryable=False,
            action="check_permissions_or_target",
        )

    async def get_json(
        self,
        path: str,
        *,
        params: Mapping[str, str | int] | None = None,
        accept: str = "application/vnd.github+json",
    ) -> tuple[Any, httpx.Headers]:
        url = f"{self._api_base}{path}"
        return await self._get_url(url, params=params, accept=accept)

    async def paginate_json_list(
        self,
        path: str,
        *,
        params: Mapping[str, str | int] | None = None,
        max_pages: int = 30,
    ) -> PaginatedList:
        items: list[dict[str, Any]] = []
        pages = 0
        next_url: str | None = f"{self._api_base}{path}"
        current_params: Mapping[str, str | int] | None = params

        while next_url is not None and pages < max_pages:
            payload, headers = await self._get_url(next_url, params=current_params)
            current_params = None
            pages += 1
            if not isinstance(payload, list):
                raise ToolFailure(
                    "upstream_error",
                    "Expected a JSON list from paginated GitHub endpoint.",
                    retryable=False,
                    action="check_permissions_or_target",
                )
            for entry in payload:
                if isinstance(entry, dict):
                    items.append(entry)
            next_url = _extract_next_link(headers)

        return PaginatedList(
            items=items,
            pages_fetched=pages,
            has_next_after_cap=next_url is not None,
        )
