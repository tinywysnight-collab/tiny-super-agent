"""ReviewFastMCP server and six read-only GitHub review tools."""

import base64
import binascii
import hashlib
import json
import re
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Literal

import httpx
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import CallToolResult, Tool, ToolAnnotations
from pydantic import ValidationError

from .auth import GitHubAuthError, ReviewASGIApp, current_auth
from .cache import CachedFile, FileCache
from .config import ServerConfig, clamp_max_chars
from .cursors import (
    compute_filter_hash,
    decode_cursor,
    encode_cursor,
    fit_text_slice,
    serialize_payload,
)
from .diff_format import FormattedDiffFile, format_pr_file_diff, paginate_diff_files
from .errors import ToolFailure, build_error_result, build_success_result
from .filters import (
    detect_language,
    matches_prefix,
    normalize_filter_list,
    normalize_prefix,
    path_matches_filters,
)
from .github_client import (
    GitHubClient,
    encode_repo_path,
    encode_segment,
    validate_pull_number,
    validate_ref,
    validate_repo_path,
    validate_segment,
)

SERVER_INSTRUCTIONS = (
    "Read-only GitHub Review MCP. Workflow: (1) Call get_pr_overview (filter by "
    "languages/path_prefixes) to inspect PR metadata, pr_revision (base_sha:head_sha), "
    "and coverage_complete. (2) Call get_pr_diff for [old:new] line-numbered hunks; "
    "follow next_cursor when has_more is true. (3) Call read_repo_file at head_sha or "
    "base_sha for surrounding lines (cached per PAT). (4) Use list_repo_tree, "
    "get_pr_comments, and get_pr_commits for structure and history."
)

READ_ONLY_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=True,
)

_HEX40_RE = re.compile(r"^[0-9a-fA-F]{40}$")


@dataclass
class RuntimeState:
    config: ServerConfig
    http: httpx.AsyncClient | None = None
    client: GitHubClient | None = None
    file_cache: FileCache | None = None

    def require_client(self) -> GitHubClient:
        if self.client is None:
            raise RuntimeError("GitHubClient is not initialized; enter app lifespan first.")
        return self.client

    def require_cache(self) -> FileCache:
        if self.file_cache is None:
            raise RuntimeError("FileCache is not initialized; enter app lifespan first.")
        return self.file_cache


class ReviewFastMCP(FastMCP):
    """FastMCP subclass enforcing strict raw argument validation and structured errors."""

    async def list_tools(self) -> list[Tool]:
        tools = await super().list_tools()
        for tool in tools:
            tool.inputSchema["additionalProperties"] = False
        return tools

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
    ) -> Any:
        tool = self._tool_manager.get_tool(name)
        if tool is None:
            return build_error_result(
                "invalid_argument",
                f"Unknown tool: {name}",
                retryable=False,
                action="fix_arguments",
            )
        if not isinstance(arguments, dict):
            return build_error_result(
                "invalid_argument",
                f"Arguments for {name} must be a JSON object.",
                retryable=False,
                action="fix_arguments",
            )
        allowed_fields = set(tool.fn_metadata.arg_model.model_fields)
        extra_fields = sorted(set(arguments) - allowed_fields)
        if extra_fields:
            return build_error_result(
                "invalid_argument",
                (
                    f"Unsupported argument(s) for {name}: {', '.join(extra_fields)}. "
                    "Use 'cursor' from the previous response to paginate."
                ),
                retryable=False,
                action="fix_arguments",
            )
        try:
            validated = tool.fn_metadata.arg_model.model_validate(arguments, strict=True)
        except ValidationError as exc:
            errs = exc.errors()
            loc = ".".join(str(part) for part in errs[0].get("loc", ())) if errs else ""
            msg = str(errs[0].get("msg", str(exc))) if errs else str(exc)
            prefix = f"Invalid '{loc}' for {name}: " if loc else f"Invalid arguments for {name}: "
            return build_error_result(
                "invalid_argument",
                prefix + msg,
                retryable=False,
                action="fix_arguments",
            )
        # Invoke tool.fn directly with strictly-validated raw values to bypass
        # FastMCP FuncMetadata.pre_parse_json (which converts literal "null" to None).
        call_kwargs: dict[str, Any] = {
            field: getattr(validated, field) for field in tool.fn_metadata.arg_model.model_fields
        }
        if tool.context_kwarg is not None:
            call_kwargs[tool.context_kwarg] = self.get_context()
        try:
            raw_result = (
                await tool.fn(**call_kwargs) if tool.is_async else tool.fn(**call_kwargs)
            )
            return tool.fn_metadata.convert_result(raw_result)
        except GitHubAuthError:
            raise
        except ToolFailure as exc:
            return exc.to_call_tool_result()
        except (ToolError, ValidationError) as exc:
            return build_error_result(
                "invalid_argument",
                str(exc),
                retryable=False,
                action="fix_arguments",
            )


def _resolve_budget(max_chars: int | None, config: ServerConfig) -> int:
    if max_chars is not None and max_chars <= 0:
        raise ToolFailure(
            "invalid_argument",
            "max_chars must be a positive integer.",
            retryable=False,
            action="fix_arguments",
        )
    return clamp_max_chars(max_chars, config.default_max_chars)


def _extract_pr_revision(pr_obj: Any) -> tuple[str, str, str]:
    if not isinstance(pr_obj, dict):
        raise ToolFailure(
            "upstream_error",
            "Invalid pull request metadata object from GitHub.",
            retryable=True,
            action="wait_and_retry",
        )
    base = pr_obj.get("base")
    head = pr_obj.get("head")
    base_sha = str(base.get("sha", "")) if isinstance(base, dict) else ""
    head_sha = str(head.get("sha", "")) if isinstance(head, dict) else ""
    if not base_sha or not head_sha:
        raise ToolFailure(
            "upstream_error",
            "Pull request metadata omitted base or head SHA.",
            retryable=True,
            action="wait_and_retry",
        )
    return base_sha, head_sha, f"{base_sha}:{head_sha}"


def _verify_expected_pr_revision(
    actual_rev: str,
    *,
    cursor_rev: str | None,
    expected_pr_revision: str | None,
) -> None:
    if cursor_rev is not None and actual_rev != cursor_rev:
        raise ToolFailure(
            "pr_revision_changed",
            (
                f"Pull request revision changed from {cursor_rev} to {actual_rev}; "
                "restart pagination from page 1."
            ),
            retryable=True,
            action="restart_from_page_1",
            current_revision=actual_rev,
        )
    if expected_pr_revision is not None and actual_rev != expected_pr_revision:
        shown_expected = (
            expected_pr_revision[:120] + "..."
            if len(expected_pr_revision) > 120
            else expected_pr_revision
        )
        raise ToolFailure(
            "pr_revision_changed",
            (
                f"Pull request revision {actual_rev} does not match expected "
                f"{shown_expected}; restart from page 1."
            ),
            retryable=True,
            action="restart_from_page_1",
            current_revision=actual_rev,
        )


async def _fetch_verified_pr_and_files(
    client: GitHubClient,
    enc_owner: str,
    enc_repo: str,
    pull_number: int,
    *,
    cursor_rev: str | None,
    expected_pr_revision: str | None,
) -> tuple[dict[str, Any], str, str, str, list[dict[str, Any]], bool]:
    pr_before, _ = await client.get_json(f"/repos/{enc_owner}/{enc_repo}/pulls/{pull_number}")
    base_sha, head_sha, rev_before = _extract_pr_revision(pr_before)
    _verify_expected_pr_revision(
        rev_before,
        cursor_rev=cursor_rev,
        expected_pr_revision=expected_pr_revision,
    )

    files_page = await client.paginate_json_list(
        f"/repos/{enc_owner}/{enc_repo}/pulls/{pull_number}/files",
        params={"per_page": 100},
        max_pages=30,
    )

    # Unconditionally re-verify PR SHAs after /files (covers single-page same-count races too)
    pr_after, _ = await client.get_json(f"/repos/{enc_owner}/{enc_repo}/pulls/{pull_number}")
    _, _, rev_after = _extract_pr_revision(pr_after)
    if rev_after != rev_before:
        raise ToolFailure(
            "pr_revision_changed",
            (
                f"Pull request updated concurrently during file scan ({rev_before} -> {rev_after}); "
                "restart from page 1."
            ),
            retryable=True,
            action="restart_from_page_1",
            current_revision=rev_after,
        )
    assert isinstance(pr_before, dict)
    return pr_before, base_sha, head_sha, rev_before, files_page.items, files_page.has_next_after_cap


def _pack_items_within_budget(
    items: Sequence[dict[str, Any]],
    *,
    start_offset: int,
    max_items: int,
    budget: int,
    build_envelope: Any,
) -> tuple[dict[str, Any], str]:
    total = len(items)
    if start_offset >= total:
        empty_env: dict[str, Any] = build_envelope([], False, None)
        empty_ser = serialize_payload(empty_env)
        if len(empty_ser) > budget:
            raise ToolFailure(
                "invalid_argument",
                f"max_chars={budget} is too small to fit response metadata; increase max_chars.",
                retryable=False,
                action="fix_arguments",
            )
        return empty_env, empty_ser

    upper = min(total, start_offset + max_items)
    packed: list[dict[str, Any]] = []
    last_good: tuple[dict[str, Any], str] | None = None

    for idx in range(start_offset, upper):
        candidate = [*packed, items[idx]]
        has_more = (idx + 1) < total
        next_off = (idx + 1) if has_more else None
        env: dict[str, Any] = build_envelope(candidate, has_more, next_off)
        ser = serialize_payload(env)
        if len(ser) <= budget:
            packed = candidate
            last_good = (env, ser)
        else:
            break

    if last_good is None:
        raise ToolFailure(
            "invalid_argument",
            f"max_chars={budget} is too small to fit a single item; increase max_chars.",
            retryable=False,
            action="fix_arguments",
        )
    return last_good


def _split_git_lines(text: str) -> tuple[str, ...]:
    """Split text on LF (normalizing CRLF) to match Git line counting without splitting on U+2028/FF."""
    if text == "":
        return ()
    text = text.removesuffix("\n")
    return tuple(line.removesuffix("\r") for line in text.split("\n"))


def _comment_item_signature(comment: Mapping[str, Any]) -> tuple[int, str, str]:
    """Return a deterministic metadata-and-content signature for a raw GitHub comment."""
    user = comment.get("user")
    content_fields = {
        "id": int(comment.get("id", 0)),
        "author": str(user.get("login", "")) if isinstance(user, dict) else "",
        "created_at": str(comment.get("created_at") or ""),
        "updated_at": str(comment.get("updated_at") or ""),
        "body": str(comment.get("body") or ""),
        "path": str(comment.get("path") or ""),
        "line": comment.get("line"),
        "original_line": comment.get("original_line"),
        "side": comment.get("side"),
        "in_reply_to_id": comment.get("in_reply_to_id"),
        "diff_hunk": str(comment.get("diff_hunk") or ""),
        "html_url": comment.get("html_url"),
    }
    digest = hashlib.sha256(
        json.dumps(
            content_fields, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
    ).hexdigest()[:16]
    return (
        int(comment.get("id", 0)),
        str(comment.get("updated_at") or comment.get("created_at") or ""),
        digest,
    )


async def _fetch_stable_comment_feed(
    client: GitHubClient,
    path: str,
    max_pages: int,
) -> tuple[list[dict[str, Any]], bool]:
    first = await client.paginate_json_list(path, params={"per_page": 100}, max_pages=max_pages)
    if first.pages_fetched >= 2:
        second = await client.paginate_json_list(
            path,
            params={"per_page": 100},
            max_pages=first.pages_fetched,
        )
        sig1 = [_comment_item_signature(c) for c in first.items]
        sig2 = [_comment_item_signature(c) for c in second.items]
        if sig1 != sig2 or first.has_next_after_cap != second.has_next_after_cap:
            raise ToolFailure(
                "comments_changed",
                "Pull request comments changed during multi-page scan; restart from page 1.",
                retryable=True,
                action="restart_from_page_1",
            )
    return first.items, first.has_next_after_cap


def create_app(
    config: ServerConfig | None = None,
    *,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> ReviewASGIApp:
    cfg = config if config is not None else ServerConfig()
    rt = RuntimeState(config=cfg)

    @asynccontextmanager
    async def resource_lifespan() -> AsyncIterator[None]:
        async with httpx.AsyncClient(
            transport=http_transport,
            timeout=cfg.timeout,
            follow_redirects=False,
        ) as http:
            rt.http = http
            rt.client = GitHubClient(cfg, http)
            rt.file_cache = FileCache(
                max_entries=cfg.cache_max_entries,
                max_bytes=cfg.cache_max_bytes,
                ttl_seconds=cfg.cache_ttl_seconds,
            )
            try:
                yield
            finally:
                rt.http = None
                rt.client = None
                rt.file_cache = None

    mcp = ReviewFastMCP(
        name="github-review-mcp",
        instructions=SERVER_INSTRUCTIONS,
        host=cfg.host,
        port=cfg.port,
        stateless_http=True,
        json_response=True,
        streamable_http_path="/mcp",
    )

    @mcp.tool(
        annotations=READ_ONLY_ANNOTATIONS,
        structured_output=False,
        description=(
            "Retrieve pull request metadata (including pr_revision base_sha:head_sha), "
            "completeness flags, and changed files filtered by language or directory."
        ),
    )
    async def get_pr_overview(
        owner: str,
        repo: str,
        pull_number: int,
        languages: list[str] | None = None,
        path_prefixes: list[str] | None = None,
        exclude_prefixes: list[str] | None = None,
        per_page: int = 50,
        cursor: str | None = None,
        expected_pr_revision: str | None = None,
        max_chars: int | None = None,
    ) -> CallToolResult:
        try:
            v_owner = validate_segment(owner, "owner")
            v_repo = validate_segment(repo, "repo")
            v_pr = validate_pull_number(pull_number)
            if per_page < 1 or per_page > 200:
                raise ToolFailure(
                    "invalid_argument",
                    "per_page must be between 1 and 200.",
                    retryable=False,
                    action="fix_arguments",
                )
            budget = _resolve_budget(max_chars, cfg)
            target_key = f"{v_owner.lower()}/{v_repo.lower()}#{v_pr}"
            f_hash = compute_filter_hash(
                {
                    "languages": normalize_filter_list(languages, is_lang=True),
                    "path_prefixes": normalize_filter_list(path_prefixes),
                    "exclude_prefixes": normalize_filter_list(exclude_prefixes),
                }
            )
            cursor_rev: str | None = None
            offset = 0
            if cursor is not None:
                cursor_rev, pos = decode_cursor(
                    cursor,
                    expected_tool="get_pr_overview",
                    expected_target=target_key,
                    expected_filter_hash=f_hash,
                )
                raw_off = pos.get("off")
                if not isinstance(raw_off, int) or raw_off < 0:
                    raise ToolFailure(
                        "invalid_argument",
                        "Malformed offset in cursor.",
                        retryable=False,
                        action="fix_arguments",
                    )
                offset = raw_off
                if expected_pr_revision is not None and expected_pr_revision != cursor_rev:
                    raise ToolFailure(
                        "cursor_mismatch",
                        "expected_pr_revision conflicts with supplied cursor.",
                        retryable=False,
                        action="restart_from_page_1",
                    )

            client = rt.require_client()
            enc_owner = encode_segment(v_owner)
            enc_repo = encode_segment(v_repo)
            pr_obj, base_sha, head_sha, pr_rev, raw_files, had_next = (
                await _fetch_verified_pr_and_files(
                    client,
                    enc_owner,
                    enc_repo,
                    v_pr,
                    cursor_rev=cursor_rev,
                    expected_pr_revision=expected_pr_revision,
                )
            )

            total_pr_files = int(pr_obj.get("changed_files", len(raw_files)))
            scanned_files = len(raw_files)
            upstream_truncated = (scanned_files < total_pr_files) or had_next
            coverage_complete = not upstream_truncated
            coverage_warning = (
                f"GitHub REST /files scan stopped at {scanned_files} of {total_pr_files} files; "
                "matched_files reflects only the scanned prefix."
                if upstream_truncated
                else None
            )

            matched: list[dict[str, Any]] = []
            for entry in raw_files:
                fname = str(entry.get("filename", ""))
                if not fname or not path_matches_filters(
                    fname,
                    languages=languages,
                    path_prefixes=path_prefixes,
                    exclude_prefixes=exclude_prefixes,
                ):
                    continue
                matched.append(
                    {
                        "filename": fname,
                        "previous_filename": entry.get("previous_filename"),
                        "status": str(entry.get("status", "modified")),
                        "language": detect_language(fname),
                        "additions": int(entry.get("additions", 0)),
                        "deletions": int(entry.get("deletions", 0)),
                        "changes": int(entry.get("changes", 0)),
                        "has_patch": isinstance(entry.get("patch"), str) and bool(entry.get("patch")),
                    }
                )

            raw_body = str(pr_obj.get("body") or "")
            body_cap = max(120, min(3500, budget // 3))
            if offset == 0:
                body_preview: str | None = raw_body[:body_cap]
                body_truncated = len(raw_body) > body_cap
            else:
                body_preview = None
                body_truncated = False

            user_obj = pr_obj.get("user")
            base_obj = pr_obj.get("base")
            head_obj = pr_obj.get("head")
            labels_raw = pr_obj.get("labels")
            labels = [
                str(lb.get("name"))
                for lb in (labels_raw if isinstance(labels_raw, list) else [])
                if isinstance(lb, dict) and isinstance(lb.get("name"), str)
            ]

            def build_env(
                chunk_files: list[dict[str, Any]],
                has_more: bool,
                next_off: int | None,
            ) -> dict[str, Any]:
                nxt_cur = (
                    encode_cursor(
                        "get_pr_overview",
                        target_key,
                        pr_rev,
                        f_hash,
                        {"off": next_off},
                    )
                    if has_more and next_off is not None
                    else None
                )
                return {
                    "owner": v_owner,
                    "repo": v_repo,
                    "number": v_pr,
                    "title": str(pr_obj.get("title", "")),
                    "body": body_preview,
                    "body_truncated": body_truncated,
                    "body_total_chars": len(raw_body),
                    "state": str(pr_obj.get("state", "")),
                    "draft": bool(pr_obj.get("draft", False)),
                    "merged": bool(pr_obj.get("merged", False)),
                    "author": str(user_obj.get("login", "")) if isinstance(user_obj, dict) else "",
                    "labels": labels,
                    "base_ref": str(base_obj.get("ref", "")) if isinstance(base_obj, dict) else "",
                    "base_sha": base_sha,
                    "head_ref": str(head_obj.get("ref", "")) if isinstance(head_obj, dict) else "",
                    "head_sha": head_sha,
                    "pr_revision": pr_rev,
                    "created_at": pr_obj.get("created_at"),
                    "updated_at": pr_obj.get("updated_at"),
                    "total_pr_commits": int(pr_obj.get("commits", 0)),
                    "total_pr_files": total_pr_files,
                    "scanned_files": scanned_files,
                    "matched_files": len(matched),
                    "additions": int(pr_obj.get("additions", 0)),
                    "deletions": int(pr_obj.get("deletions", 0)),
                    "html_url": pr_obj.get("html_url"),
                    "upstream_truncated": upstream_truncated,
                    "coverage_complete": coverage_complete,
                    "coverage_warning": coverage_warning,
                    "files": chunk_files,
                    "has_more": has_more,
                    "next_cursor": nxt_cur,
                }

            payload, serialized = _pack_items_within_budget(
                matched,
                start_offset=offset,
                max_items=per_page,
                budget=budget,
                build_envelope=build_env,
            )
            return build_success_result(payload, serialized, max_chars=budget)
        except GitHubAuthError:
            raise
        except ToolFailure as exc:
            return exc.to_call_tool_result()

    @mcp.tool(
        annotations=READ_ONLY_ANNOTATIONS,
        structured_output=False,
        description=(
            "Return [old:new] line-numbered pull request diffs filtered by files, "
            "languages, or path prefixes with lossless serialized-budget cursor pagination."
        ),
    )
    async def get_pr_diff(
        owner: str,
        repo: str,
        pull_number: int,
        languages: list[str] | None = None,
        path_prefixes: list[str] | None = None,
        exclude_prefixes: list[str] | None = None,
        files: list[str] | None = None,
        cursor: str | None = None,
        expected_pr_revision: str | None = None,
        max_chars: int | None = None,
    ) -> CallToolResult:
        try:
            v_owner = validate_segment(owner, "owner")
            v_repo = validate_segment(repo, "repo")
            v_pr = validate_pull_number(pull_number)
            budget = _resolve_budget(max_chars, cfg)
            target_key = f"{v_owner.lower()}/{v_repo.lower()}#{v_pr}"
            f_hash = compute_filter_hash(
                {
                    "languages": normalize_filter_list(languages, is_lang=True),
                    "path_prefixes": normalize_filter_list(path_prefixes),
                    "exclude_prefixes": normalize_filter_list(exclude_prefixes),
                    "files": normalize_filter_list(files),
                }
            )
            cursor_rev: str | None = None
            start_f, start_l, start_c = 0, 0, 0
            if cursor is not None:
                cursor_rev, pos = decode_cursor(
                    cursor,
                    expected_tool="get_pr_diff",
                    expected_target=target_key,
                    expected_filter_hash=f_hash,
                )
                sf, sl, sc = pos.get("f"), pos.get("l"), pos.get("c")
                if (
                    not isinstance(sf, int)
                    or not isinstance(sl, int)
                    or not isinstance(sc, int)
                    or sf < 0
                    or sl < 0
                    or sc < 0
                ):
                    raise ToolFailure(
                        "invalid_argument",
                        "Malformed diff cursor position.",
                        retryable=False,
                        action="fix_arguments",
                    )
                start_f, start_l, start_c = sf, sl, sc
                if expected_pr_revision is not None and expected_pr_revision != cursor_rev:
                    raise ToolFailure(
                        "cursor_mismatch",
                        "expected_pr_revision conflicts with supplied cursor.",
                        retryable=False,
                        action="restart_from_page_1",
                    )

            client = rt.require_client()
            pr_obj, base_sha, head_sha, pr_rev, raw_files, had_next = (
                await _fetch_verified_pr_and_files(
                    client,
                    encode_segment(v_owner),
                    encode_segment(v_repo),
                    v_pr,
                    cursor_rev=cursor_rev,
                    expected_pr_revision=expected_pr_revision,
                )
            )

            total_pr_files = int(pr_obj.get("changed_files", len(raw_files)))
            scanned_files = len(raw_files)
            upstream_truncated = (scanned_files < total_pr_files) or had_next
            coverage_complete = not upstream_truncated
            coverage_warning = (
                f"GitHub REST /files scan stopped at {scanned_files} of {total_pr_files} files; "
                "diff reflects only matched files within the scanned prefix."
                if upstream_truncated
                else None
            )

            formatted_files: list[FormattedDiffFile] = []
            for entry in raw_files:
                fname = str(entry.get("filename", ""))
                if not fname or not path_matches_filters(
                    fname,
                    languages=languages,
                    path_prefixes=path_prefixes,
                    exclude_prefixes=exclude_prefixes,
                    files=files,
                ):
                    continue
                formatted_files.append(format_pr_file_diff(entry))

            def build_diff_env(
                diff_text: str,
                inc_files: list[str],
                partial: dict[str, Any] | None,
                has_more: bool,
                next_pos: tuple[int, int, int] | None,
            ) -> dict[str, Any]:
                nxt_cur = (
                    encode_cursor(
                        "get_pr_diff",
                        target_key,
                        pr_rev,
                        f_hash,
                        {"f": next_pos[0], "l": next_pos[1], "c": next_pos[2]},
                    )
                    if has_more and next_pos is not None
                    else None
                )
                return {
                    "owner": v_owner,
                    "repo": v_repo,
                    "number": v_pr,
                    "base_sha": base_sha,
                    "head_sha": head_sha,
                    "pr_revision": pr_rev,
                    "total_pr_files": total_pr_files,
                    "scanned_files": scanned_files,
                    "matched_files": len(formatted_files),
                    "included_files": inc_files,
                    "continued_from_previous": start_c > 0,
                    "partial_line": partial,
                    "upstream_truncated": upstream_truncated,
                    "coverage_complete": coverage_complete,
                    "coverage_warning": coverage_warning,
                    "has_more": has_more,
                    "next_cursor": nxt_cur,
                    "diff": diff_text,
                }

            payload, serialized = paginate_diff_files(
                formatted_files,
                start_file=start_f,
                start_line=start_l,
                start_char=start_c,
                max_chars=budget,
                build_envelope=build_diff_env,
            )
            return build_success_result(payload, serialized, max_chars=budget)
        except GitHubAuthError:
            raise
        except ToolFailure as exc:
            return exc.to_call_tool_result()

    @mcp.tool(
        annotations=READ_ONLY_ANNOTATIONS,
        structured_output=False,
        description=(
            "Read a 1-based inclusive line slice of a UTF-8 repository file at ref, "
            "backed by a PAT-isolated in-memory cache and lossless single-line continuation."
        ),
    )
    async def read_repo_file(
        owner: str,
        repo: str,
        path: str,
        ref: str,
        start_line: int = 1,
        end_line: int | None = None,
        cursor: str | None = None,
        max_chars: int | None = None,
    ) -> CallToolResult:
        try:
            v_owner = validate_segment(owner, "owner")
            v_repo = validate_segment(repo, "repo")
            norm_path = validate_repo_path(path)
            v_ref = validate_ref(ref)
            budget = _resolve_budget(max_chars, cfg)
            target_key = f"{v_owner.lower()}/{v_repo.lower()}:{v_ref}:{norm_path}"
            empty_fh = compute_filter_hash({})

            if cursor is not None:
                pinned_blob, pos = decode_cursor(
                    cursor,
                    expected_tool="read_repo_file",
                    expected_target=target_key,
                    expected_filter_hash=empty_fh,
                )
                rs, re_ln, cur_ln, cur_ch = (
                    pos.get("rs"),
                    pos.get("re"),
                    pos.get("ln"),
                    pos.get("ch"),
                )
                if (
                    not isinstance(rs, int)
                    or not isinstance(re_ln, int)
                    or not isinstance(cur_ln, int)
                    or not isinstance(cur_ch, int)
                    or rs < 1
                    or re_ln < rs
                    or cur_ln < rs
                    or cur_ch < 0
                ):
                    raise ToolFailure(
                        "invalid_argument",
                        "Malformed file cursor position.",
                        retryable=False,
                        action="fix_arguments",
                    )
                if (start_line != 1 and start_line != rs) or (
                    end_line is not None and end_line != re_ln
                ):
                    raise ToolFailure(
                        "cursor_mismatch",
                        "Line bounds do not match supplied cursor; restart without cursor.",
                        retryable=False,
                        action="restart_from_page_1",
                    )
                req_start, req_end = rs, re_ln
            else:
                pinned_blob = None
                req_start = start_line
                req_end = end_line if end_line is not None else start_line + 199
                if req_start < 1 or req_end < req_start:
                    raise ToolFailure(
                        "invalid_argument",
                        "Require 1 <= start_line <= end_line.",
                        retryable=False,
                        action="fix_arguments",
                    )
                cur_ln = req_start
                cur_ch = 0

            auth = current_auth()
            cache = rt.require_cache()
            cache_key = (
                auth.token_digest,
                cfg.github_api_base,
                v_owner.lower(),
                v_repo.lower(),
                v_ref,
                norm_path,
            )
            cached = cache.get(cache_key)
            if cached is not None:
                cache_hit = True
                entry: CachedFile = cached
            else:
                cache_hit = False
                client = rt.require_client()
                enc_owner = encode_segment(v_owner)
                enc_repo = encode_segment(v_repo)
                obj, _ = await client.get_json(
                    f"/repos/{enc_owner}/{enc_repo}/contents/{encode_repo_path(norm_path)}",
                    params={"ref": v_ref},
                    accept="application/vnd.github.object+json",
                )
                if isinstance(obj, list) or (isinstance(obj, dict) and obj.get("type") == "dir"):
                    raise ToolFailure(
                        "unsupported_file",
                        f"Path '{norm_path}' is a directory; use list_repo_tree instead.",
                        retryable=False,
                        action="fix_arguments",
                    )
                if not isinstance(obj, dict) or obj.get("type") != "file":
                    etype = obj.get("type") if isinstance(obj, dict) else type(obj).__name__
                    raise ToolFailure(
                        "unsupported_file",
                        f"Path '{norm_path}' has unsupported entry type '{etype}'.",
                        retryable=False,
                        action="fix_arguments",
                    )
                size = int(obj.get("size", 0))
                if size > cfg.max_file_bytes:
                    raise ToolFailure(
                        "file_too_large",
                        (
                            f"File '{norm_path}' size ({size} bytes) exceeds "
                            f"max_file_bytes ({cfg.max_file_bytes})."
                        ),
                        retryable=False,
                        action="fix_arguments",
                    )
                blob_sha = str(obj.get("sha", ""))
                if size == 0:
                    raw_bytes = b""
                elif (
                    obj.get("encoding") == "base64"
                    and isinstance(obj.get("content"), str)
                    and obj.get("content")
                ):
                    try:
                        raw_bytes = base64.b64decode(obj["content"])
                    except binascii.Error as exc:
                        raise ToolFailure(
                            "upstream_error",
                            "Failed to decode base64 file content from GitHub.",
                            retryable=True,
                            action="wait_and_retry",
                        ) from exc
                else:
                    if not blob_sha:
                        raise ToolFailure(
                            "upstream_error",
                            "GitHub omitted both inline content and blob SHA.",
                            retryable=True,
                            action="wait_and_retry",
                        )
                    blob_obj, _ = await client.get_json(
                        f"/repos/{enc_owner}/{enc_repo}/git/blobs/{encode_segment(blob_sha)}"
                    )
                    if not isinstance(blob_obj, dict) or not isinstance(
                        blob_obj.get("content"), str
                    ):
                        raise ToolFailure(
                            "upstream_error",
                            "Invalid Git blob payload from GitHub.",
                            retryable=True,
                            action="wait_and_retry",
                        )
                    raw_bytes = base64.b64decode(blob_obj["content"])

                if b"\x00" in raw_bytes:
                    raise ToolFailure(
                        "unsupported_file",
                        f"File '{norm_path}' is binary and cannot be read as UTF-8 lines.",
                        retryable=False,
                        action="fix_arguments",
                    )
                try:
                    text = raw_bytes.decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise ToolFailure(
                        "unsupported_file",
                        f"File '{norm_path}' is not valid UTF-8 text.",
                        retryable=False,
                        action="fix_arguments",
                    ) from exc

                lines = _split_git_lines(text)
                entry = cache.put(cache_key, lines, len(raw_bytes), blob_sha)

            # Enforce pinned blob continuity on BOTH cache hits and re-fetches!
            if pinned_blob is not None and entry.blob_sha != pinned_blob:
                raise ToolFailure(
                    "file_revision_changed",
                    (
                        f"File '{norm_path}' at ref '{v_ref}' changed from blob "
                        f"{pinned_blob} to {entry.blob_sha}; restart from page 1."
                    ),
                    retryable=True,
                    action="restart_from_page_1",
                    current_revision=entry.blob_sha,
                )

            total_lines = len(entry.lines)
            if total_lines == 0 or cur_ln > total_lines:
                empty_payload: dict[str, Any] = {
                    "owner": v_owner,
                    "repo": v_repo,
                    "path": norm_path,
                    "ref": v_ref,
                    "blob_sha": entry.blob_sha,
                    "total_lines": total_lines,
                    "returned_start_line": None,
                    "returned_end_line": None,
                    "partial_line": None,
                    "cache_hit": cache_hit,
                    "has_more": False,
                    "next_cursor": None,
                    "content": "",
                }
                return build_success_result(empty_payload, max_chars=budget)

            clamped_end = min(req_end, total_lines)
            if cur_ln > clamped_end:
                raise ToolFailure(
                    "invalid_argument",
                    "Cursor line position exceeds requested end_line.",
                    retryable=False,
                    action="fix_arguments",
                )

            def make_file_env(
                content_str: str,
                ret_start: int,
                ret_end: int,
                partial: dict[str, Any] | None,
                next_pos: tuple[int, int] | None,
            ) -> dict[str, Any]:
                nxt_cur = (
                    encode_cursor(
                        "read_repo_file",
                        target_key,
                        entry.blob_sha,
                        empty_fh,
                        {
                            "rs": req_start,
                            "re": req_end,
                            "ln": next_pos[0],
                            "ch": next_pos[1],
                        },
                    )
                    if next_pos is not None
                    else None
                )
                return {
                    "owner": v_owner,
                    "repo": v_repo,
                    "path": norm_path,
                    "ref": v_ref,
                    "blob_sha": entry.blob_sha,
                    "total_lines": total_lines,
                    "returned_start_line": ret_start,
                    "returned_end_line": ret_end,
                    "partial_line": partial,
                    "cache_hit": cache_hit,
                    "has_more": next_pos is not None,
                    "next_cursor": nxt_cur,
                    "content": content_str,
                }

            # Mid-line continuation on an oversized line
            if cur_ch > 0:
                raw_line = entry.lines[cur_ln - 1]
                if cur_ch >= len(raw_line):
                    raise ToolFailure(
                        "invalid_argument",
                        "Cursor char_offset exceeds line length.",
                        retryable=False,
                        action="fix_arguments",
                    )

                def probe_mid_line(chunk: str, next_end: int) -> dict[str, Any]:
                    if next_end < len(raw_line):
                        nxt: tuple[int, int] | None = (cur_ln, next_end)
                    elif cur_ln < clamped_end:
                        nxt = (cur_ln + 1, 0)
                    else:
                        nxt = None
                    p_info = {
                        "line_number": cur_ln,
                        "char_offset": cur_ch,
                        "char_end": next_end,
                        "total_chars": len(raw_line),
                    }
                    return make_file_env(chunk, cur_ln, cur_ln, p_info, nxt)

                end_off = fit_text_slice(raw_line, cur_ch, budget, probe_mid_line)
                final_mid = probe_mid_line(raw_line[cur_ch:end_off], end_off)
                return build_success_result(
                    final_mid, serialize_payload(final_mid), max_chars=budget
                )

            # Pack whole lines starting at cur_ln
            emitted: list[str] = []
            last_good: tuple[dict[str, Any], str] | None = None
            for ln in range(cur_ln, clamped_end + 1):
                formatted_ln = f"{ln} | {entry.lines[ln - 1]}"
                cand = [*emitted, formatted_ln]
                nxt_pos = (ln + 1, 0) if ln < clamped_end else None
                cand_env = make_file_env("\n".join(cand), cur_ln, ln, None, nxt_pos)
                cand_ser = serialize_payload(cand_env)
                if len(cand_ser) <= budget:
                    emitted = cand
                    last_good = (cand_env, cand_ser)
                else:
                    if last_good is not None:
                        return build_success_result(last_good[0], last_good[1], max_chars=budget)
                    # Very first line on page exceeds budget -> slice raw line losslessly!
                    raw_first = entry.lines[ln - 1]
                    first_ln = ln

                    def probe_first_line(
                        chunk: str,
                        next_end: int,
                        _raw: str = raw_first,
                        _ln: int = first_ln,
                    ) -> dict[str, Any]:
                        if next_end < len(_raw):
                            nxt2: tuple[int, int] | None = (_ln, next_end)
                        elif _ln < clamped_end:
                            nxt2 = (_ln + 1, 0)
                        else:
                            nxt2 = None
                        p_info = {
                            "line_number": _ln,
                            "char_offset": 0,
                            "char_end": next_end,
                            "total_chars": len(_raw),
                        }
                        return make_file_env(chunk, _ln, _ln, p_info, nxt2)

                    end_off = fit_text_slice(raw_first, 0, budget, probe_first_line)
                    sliced = probe_first_line(raw_first[0:end_off], end_off)
                    return build_success_result(
                        sliced, serialize_payload(sliced), max_chars=budget
                    )

            assert last_good is not None
            return build_success_result(last_good[0], last_good[1], max_chars=budget)
        except GitHubAuthError:
            raise
        except ToolFailure as exc:
            return exc.to_call_tool_result()

    @mcp.tool(
        annotations=READ_ONLY_ANNOTATIONS,
        structured_output=False,
        description=(
            "List repository files and directories at ref, filtered by path_prefix, "
            "max_depth, and languages, with snapshot-bound cursor pagination."
        ),
    )
    async def list_repo_tree(
        owner: str,
        repo: str,
        ref: str,
        path_prefix: str | None = None,
        max_depth: int | None = None,
        languages: list[str] | None = None,
        limit: int = 200,
        cursor: str | None = None,
        max_chars: int | None = None,
    ) -> CallToolResult:
        try:
            v_owner = validate_segment(owner, "owner")
            v_repo = validate_segment(repo, "repo")
            v_ref = validate_ref(ref)
            if limit < 1 or limit > 1000:
                raise ToolFailure(
                    "invalid_argument",
                    "limit must be between 1 and 1000.",
                    retryable=False,
                    action="fix_arguments",
                )
            if max_depth is not None and max_depth < 1:
                raise ToolFailure(
                    "invalid_argument",
                    "max_depth must be >= 1 when specified.",
                    retryable=False,
                    action="fix_arguments",
                )
            budget = _resolve_budget(max_chars, cfg)
            norm_prefix = normalize_prefix(path_prefix) if path_prefix else ""
            norm_langs = normalize_filter_list(languages, is_lang=True)
            f_hash = compute_filter_hash(
                {"path_prefix": norm_prefix, "max_depth": max_depth, "languages": norm_langs}
            )
            target_key = f"{v_owner.lower()}/{v_repo.lower()}@{v_ref}"

            cursor_tree: str | None = None
            offset = 0
            if cursor is not None:
                cursor_tree, pos = decode_cursor(
                    cursor,
                    expected_tool="list_repo_tree",
                    expected_target=target_key,
                    expected_filter_hash=f_hash,
                )
                raw_off = pos.get("off")
                if not isinstance(raw_off, int) or raw_off < 0:
                    raise ToolFailure(
                        "invalid_argument",
                        "Malformed tree cursor offset.",
                        retryable=False,
                        action="fix_arguments",
                    )
                offset = raw_off

            client = rt.require_client()
            enc_owner = encode_segment(v_owner)
            enc_repo = encode_segment(v_repo)

            # Resolve ref -> resolved_tree_sha (supports slash-containing branch refs)
            try:
                commit_obj, _ = await client.get_json(
                    f"/repos/{enc_owner}/{enc_repo}/commits/{encode_segment(v_ref)}"
                )
                commit_inner = commit_obj.get("commit") if isinstance(commit_obj, dict) else None
                tree_inner = commit_inner.get("tree") if isinstance(commit_inner, dict) else None
                resolved_tree_sha = (
                    str(tree_inner.get("sha", "")) if isinstance(tree_inner, dict) else ""
                )
                if not resolved_tree_sha:
                    raise ToolFailure(
                        "upstream_error",
                        "GitHub commit response omitted tree SHA.",
                        retryable=True,
                        action="wait_and_retry",
                    )
            except ToolFailure as exc:
                if exc.error_code == "not_found" and _HEX40_RE.match(v_ref):
                    resolved_tree_sha = v_ref.lower()
                else:
                    raise

            if cursor_tree is not None and resolved_tree_sha != cursor_tree:
                raise ToolFailure(
                    "tree_revision_changed",
                    (
                        f"Repository tree for ref '{v_ref}' changed from {cursor_tree} "
                        f"to {resolved_tree_sha}; restart from page 1."
                    ),
                    retryable=True,
                    action="restart_from_page_1",
                    current_revision=resolved_tree_sha,
                )

            tree_obj, _ = await client.get_json(
                f"/repos/{enc_owner}/{enc_repo}/git/trees/{encode_segment(resolved_tree_sha)}",
                params={"recursive": 1},
            )
            if not isinstance(tree_obj, dict) or not isinstance(tree_obj.get("tree"), list):
                raise ToolFailure(
                    "upstream_error",
                    "Invalid Git tree payload from GitHub.",
                    retryable=True,
                    action="wait_and_retry",
                )

            upstream_truncated = bool(tree_obj.get("truncated", False))
            coverage_complete = not upstream_truncated
            coverage_warning = (
                "GitHub truncated the recursive Git tree response; narrow path_prefix."
                if upstream_truncated
                else None
            )

            allowed_lang_set = set(norm_langs)
            matched_entries: list[dict[str, Any]] = []
            for item in tree_obj["tree"]:
                if not isinstance(item, dict):
                    continue
                epath = normalize_prefix(str(item.get("path", "")))
                raw_type = str(item.get("type", ""))
                if not epath or raw_type not in ("blob", "tree"):
                    continue
                entry_type = "file" if raw_type == "blob" else "dir"

                if norm_prefix:
                    if epath == norm_prefix:
                        if entry_type == "dir":
                            continue
                        rel_depth = 1
                    elif epath.startswith(norm_prefix + "/"):
                        rel = epath[len(norm_prefix) + 1 :]
                        rel_depth = rel.count("/") + 1
                    else:
                        continue
                else:
                    rel_depth = epath.count("/") + 1

                if max_depth is not None and rel_depth > max_depth:
                    continue

                lang = detect_language(epath) if entry_type == "file" else None
                if allowed_lang_set and (
                    entry_type != "file" or lang is None or lang not in allowed_lang_set
                ):
                    continue

                matched_entries.append(
                    {
                        "path": epath,
                        "type": entry_type,
                        "size": int(item["size"]) if entry_type == "file" and "size" in item else None,
                        "language": lang,
                    }
                )

            matched_entries.sort(key=lambda e: str(e["path"]))

            def build_tree_env(
                chunk: list[dict[str, Any]],
                has_more: bool,
                next_off: int | None,
            ) -> dict[str, Any]:
                nxt_cur = (
                    encode_cursor(
                        "list_repo_tree",
                        target_key,
                        resolved_tree_sha,
                        f_hash,
                        {"off": next_off},
                    )
                    if has_more and next_off is not None
                    else None
                )
                return {
                    "owner": v_owner,
                    "repo": v_repo,
                    "ref": v_ref,
                    "resolved_tree_sha": resolved_tree_sha,
                    "path_prefix": norm_prefix or None,
                    "matched_entries": len(matched_entries),
                    "upstream_truncated": upstream_truncated,
                    "coverage_complete": coverage_complete,
                    "coverage_warning": coverage_warning,
                    "entries": chunk,
                    "has_more": has_more,
                    "next_cursor": nxt_cur,
                }

            payload, serialized = _pack_items_within_budget(
                matched_entries,
                start_offset=offset,
                max_items=limit,
                budget=budget,
                build_envelope=build_tree_env,
            )
            return build_success_result(payload, serialized, max_chars=budget)
        except GitHubAuthError:
            raise
        except ToolFailure as exc:
            return exc.to_call_tool_result()

    @mcp.tool(
        annotations=READ_ONLY_ANNOTATIONS,
        structured_output=False,
        description=(
            "Retrieve chronological PR conversation and inline review comments, "
            "filtered by kind and path_prefixes, with lossless hunk/body slicing."
        ),
    )
    async def get_pr_comments(
        owner: str,
        repo: str,
        pull_number: int,
        kind: Literal["all", "issue", "review"] = "all",
        path_prefixes: list[str] | None = None,
        limit: int = 50,
        cursor: str | None = None,
        max_chars: int | None = None,
    ) -> CallToolResult:
        try:
            v_owner = validate_segment(owner, "owner")
            v_repo = validate_segment(repo, "repo")
            v_pr = validate_pull_number(pull_number)
            if limit < 1 or limit > 200:
                raise ToolFailure(
                    "invalid_argument",
                    "limit must be between 1 and 200.",
                    retryable=False,
                    action="fix_arguments",
                )
            norm_prefixes = normalize_filter_list(path_prefixes)
            if kind == "issue" and norm_prefixes:
                raise ToolFailure(
                    "invalid_argument",
                    "Cannot combine kind='issue' with path_prefixes because issue comments lack file paths.",
                    retryable=False,
                    action="fix_arguments",
                )
            budget = _resolve_budget(max_chars, cfg)
            target_key = f"{v_owner.lower()}/{v_repo.lower()}#{v_pr}"
            f_hash = compute_filter_hash({"kind": kind, "path_prefixes": norm_prefixes})

            cursor_snap: str | None = None
            c_idx, h_off, b_off = 0, 0, 0
            if cursor is not None:
                cursor_snap, pos = decode_cursor(
                    cursor,
                    expected_tool="get_pr_comments",
                    expected_target=target_key,
                    expected_filter_hash=f_hash,
                )
                ci, ho, bo = pos.get("i"), pos.get("h"), pos.get("b")
                if (
                    not isinstance(ci, int)
                    or not isinstance(ho, int)
                    or not isinstance(bo, int)
                    or ci < 0
                    or ho < 0
                    or bo < 0
                ):
                    raise ToolFailure(
                        "invalid_argument",
                        "Malformed comment cursor position.",
                        retryable=False,
                        action="fix_arguments",
                    )
                c_idx, h_off, b_off = ci, ho, bo

            client = rt.require_client()
            enc_owner = encode_segment(v_owner)
            enc_repo = encode_segment(v_repo)

            # Confirm PR exists first so missing PRs fail deterministically with 404
            await client.get_json(f"/repos/{enc_owner}/{enc_repo}/pulls/{v_pr}")

            fetch_issue = (kind == "issue") or (kind == "all" and not norm_prefixes)
            fetch_review = kind in ("review", "all")

            issue_raw: list[dict[str, Any]] = []
            issue_capped = False
            if fetch_issue:
                issue_raw, issue_capped = await _fetch_stable_comment_feed(
                    client,
                    f"/repos/{enc_owner}/{enc_repo}/issues/{v_pr}/comments",
                    cfg.max_scan_pages,
                )

            review_raw: list[dict[str, Any]] = []
            review_capped = False
            if fetch_review:
                review_raw, review_capped = await _fetch_stable_comment_feed(
                    client,
                    f"/repos/{enc_owner}/{enc_repo}/pulls/{v_pr}/comments",
                    cfg.max_scan_pages,
                )

            unfiltered_sig = {
                "ic": [_comment_item_signature(c) for c in issue_raw],
                "icap": issue_capped,
                "rc": [_comment_item_signature(c) for c in review_raw],
                "rcap": review_capped,
            }
            comments_snapshot = hashlib.sha256(
                json.dumps(unfiltered_sig, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()[:16]

            if cursor_snap is not None and comments_snapshot != cursor_snap:
                raise ToolFailure(
                    "comments_changed",
                    "Pull request comments changed since previous page; restart from page 1.",
                    retryable=True,
                    action="restart_from_page_1",
                )

            merged: list[dict[str, Any]] = []
            for ic in issue_raw:
                u = ic.get("user")
                merged.append(
                    {
                        "id": int(ic.get("id", 0)),
                        "kind": "issue",
                        "author": str(u.get("login", "")) if isinstance(u, dict) else "",
                        "created_at": str(ic.get("created_at", "")),
                        "updated_at": str(ic.get("updated_at", "")),
                        "body": str(ic.get("body") or ""),
                        "html_url": ic.get("html_url"),
                        "path": None,
                        "line": None,
                        "original_line": None,
                        "side": None,
                        "in_reply_to_id": None,
                        "diff_hunk": None,
                    }
                )
            for rc in review_raw:
                rpath = normalize_prefix(str(rc.get("path", "")))
                if norm_prefixes and not any(matches_prefix(rpath, p) for p in norm_prefixes):
                    continue
                u = rc.get("user")
                merged.append(
                    {
                        "id": int(rc.get("id", 0)),
                        "kind": "review",
                        "author": str(u.get("login", "")) if isinstance(u, dict) else "",
                        "created_at": str(rc.get("created_at", "")),
                        "updated_at": str(rc.get("updated_at", "")),
                        "body": str(rc.get("body") or ""),
                        "html_url": rc.get("html_url"),
                        "path": rpath or None,
                        "line": rc.get("line"),
                        "original_line": rc.get("original_line"),
                        "side": rc.get("side"),
                        "in_reply_to_id": rc.get("in_reply_to_id"),
                        "diff_hunk": str(rc.get("diff_hunk") or ""),
                    }
                )

            merged.sort(key=lambda item: (str(item["created_at"]), int(item["id"]), str(item["kind"])))

            scan_limit_reached = issue_capped or review_capped
            coverage_complete = not scan_limit_reached
            coverage_warning = (
                f"Reached {cfg.max_scan_pages}-page comment scan cap; matched_comments reflects only scanned pages."
                if scan_limit_reached
                else None
            )

            def make_comments_env(
                records: list[dict[str, Any]],
                next_pos: tuple[int, int, int] | None,
            ) -> dict[str, Any]:
                nxt_cur = (
                    encode_cursor(
                        "get_pr_comments",
                        target_key,
                        comments_snapshot,
                        f_hash,
                        {"i": next_pos[0], "h": next_pos[1], "b": next_pos[2]},
                    )
                    if next_pos is not None
                    else None
                )
                return {
                    "owner": v_owner,
                    "repo": v_repo,
                    "number": v_pr,
                    "scanned_issue_comments": len(issue_raw),
                    "scanned_review_comments": len(review_raw),
                    "matched_comments": len(merged),
                    "scan_limit_reached": scan_limit_reached,
                    "coverage_complete": coverage_complete,
                    "coverage_warning": coverage_warning,
                    "comments": records,
                    "has_more": next_pos is not None,
                    "next_cursor": nxt_cur,
                }

            total_c = len(merged)
            if total_c == 0 or c_idx >= total_c:
                if c_idx > total_c or h_off > 0 or b_off > 0:
                    raise ToolFailure(
                        "invalid_argument",
                        "Comment cursor offset is out of range.",
                        retryable=False,
                        action="restart_from_page_1",
                    )
                empty_env = make_comments_env([], None)
                return build_success_result(
                    empty_env, serialize_payload(empty_env), max_chars=budget
                )

            def slice_single_comment(idx: int, ho: int, bo: int) -> tuple[dict[str, Any], str]:
                base_c = merged[idx]
                raw_hunk = str(base_c["diff_hunk"] or "")
                raw_body = str(base_c["body"] or "")
                is_review = base_c["kind"] == "review"

                if ho > len(raw_hunk) or bo > len(raw_body):
                    raise ToolFailure(
                        "invalid_argument",
                        "Comment slice offset exceeds field length.",
                        retryable=False,
                        action="fix_arguments",
                    )

                # Stage 1: Slice diff_hunk first while ho < len(raw_hunk)
                if ho < len(raw_hunk):
                    def probe_hunk(chunk: str, next_end: int) -> dict[str, Any]:
                        if next_end < len(raw_hunk):
                            nxt: tuple[int, int, int] | None = (idx, next_end, 0)
                        elif len(raw_body) > 0:
                            nxt = (idx, len(raw_hunk), 0)
                        elif idx + 1 < total_c:
                            nxt = (idx + 1, 0, 0)
                        else:
                            nxt = None
                        rec = {
                            **base_c,
                            "diff_hunk": chunk,
                            "body": "",
                            "partial": True,
                            "hunk_char_offset": ho,
                            "hunk_char_end": next_end,
                            "hunk_total_chars": len(raw_hunk),
                            "body_char_offset": 0,
                            "body_char_end": 0,
                            "body_total_chars": len(raw_body),
                        }
                        return make_comments_env([rec], nxt)

                    h_end = fit_text_slice(raw_hunk, ho, budget, probe_hunk)
                    h_env = probe_hunk(raw_hunk[ho:h_end], h_end)
                    return h_env, serialize_payload(h_env)

                # Stage 2: diff_hunk already delivered (or absent); slice body
                def probe_body(chunk: str, next_end: int) -> dict[str, Any]:
                    if next_end < len(raw_body):
                        nxt: tuple[int, int, int] | None = (idx, len(raw_hunk), next_end)
                    elif idx + 1 < total_c:
                        nxt = (idx + 1, 0, 0)
                    else:
                        nxt = None
                    rec = {
                        **base_c,
                        "diff_hunk": "" if is_review else None,
                        "body": chunk,
                        "partial": True,
                        "hunk_char_offset": len(raw_hunk),
                        "hunk_char_end": len(raw_hunk),
                        "hunk_total_chars": len(raw_hunk),
                        "body_char_offset": bo,
                        "body_char_end": next_end,
                        "body_total_chars": len(raw_body),
                    }
                    return make_comments_env([rec], nxt)

                if len(raw_body) == 0:
                    nxt_after_empty = (idx + 1, 0, 0) if (idx + 1) < total_c else None
                    empty_rec = {
                        **base_c,
                        "diff_hunk": "" if is_review else None,
                        "body": "",
                        "partial": True,
                    }
                    e_env = make_comments_env([empty_rec], nxt_after_empty)
                    return e_env, serialize_payload(e_env)

                b_end = fit_text_slice(raw_body, bo, budget, probe_body)
                b_env = probe_body(raw_body[bo:b_end], b_end)
                return b_env, serialize_payload(b_env)

            # Resuming mid-comment
            if h_off > 0 or b_off > 0:
                p_env, p_ser = slice_single_comment(c_idx, h_off, b_off)
                return build_success_result(p_env, p_ser, max_chars=budget)

            # Pack whole comments starting at c_idx up to limit
            upper_idx = min(total_c, c_idx + limit)
            packed_comments: list[dict[str, Any]] = []
            last_good: tuple[dict[str, Any], str] | None = None

            for idx in range(c_idx, upper_idx):
                cand = [*packed_comments, {**merged[idx], "partial": False}]
                nxt_pos = (idx + 1, 0, 0) if (idx + 1) < total_c else None
                cand_env = make_comments_env(cand, nxt_pos)
                cand_ser = serialize_payload(cand_env)
                if len(cand_ser) <= budget:
                    packed_comments = cand
                    last_good = (cand_env, cand_ser)
                else:
                    if last_good is not None:
                        return build_success_result(last_good[0], last_good[1], max_chars=budget)
                    # First comment on fresh page exceeds budget -> two-stage slice!
                    s_env, s_ser = slice_single_comment(idx, 0, 0)
                    return build_success_result(s_env, s_ser, max_chars=budget)

            assert last_good is not None
            return build_success_result(last_good[0], last_good[1], max_chars=budget)
        except GitHubAuthError:
            raise
        except ToolFailure as exc:
            return exc.to_call_tool_result()

    @mcp.tool(
        annotations=READ_ONLY_ANNOTATIONS,
        structured_output=False,
        description=(
            "Retrieve pull request commits with pr_revision-bound cursor pagination "
            "and explicit 250-commit upstream truncation flags."
        ),
    )
    async def get_pr_commits(
        owner: str,
        repo: str,
        pull_number: int,
        per_page: int = 30,
        cursor: str | None = None,
        expected_pr_revision: str | None = None,
        max_chars: int | None = None,
    ) -> CallToolResult:
        try:
            v_owner = validate_segment(owner, "owner")
            v_repo = validate_segment(repo, "repo")
            v_pr = validate_pull_number(pull_number)
            if per_page < 1 or per_page > 100:
                raise ToolFailure(
                    "invalid_argument",
                    "per_page must be between 1 and 100.",
                    retryable=False,
                    action="fix_arguments",
                )
            budget = _resolve_budget(max_chars, cfg)
            target_key = f"{v_owner.lower()}/{v_repo.lower()}#{v_pr}"
            f_hash = compute_filter_hash({})

            cursor_rev: str | None = None
            offset = 0
            if cursor is not None:
                cursor_rev, pos = decode_cursor(
                    cursor,
                    expected_tool="get_pr_commits",
                    expected_target=target_key,
                    expected_filter_hash=f_hash,
                )
                raw_off = pos.get("off")
                if not isinstance(raw_off, int) or raw_off < 0:
                    raise ToolFailure(
                        "invalid_argument",
                        "Malformed commits cursor offset.",
                        retryable=False,
                        action="fix_arguments",
                    )
                offset = raw_off
                if expected_pr_revision is not None and expected_pr_revision != cursor_rev:
                    raise ToolFailure(
                        "cursor_mismatch",
                        "expected_pr_revision conflicts with supplied cursor.",
                        retryable=False,
                        action="restart_from_page_1",
                    )

            client = rt.require_client()
            enc_owner = encode_segment(v_owner)
            enc_repo = encode_segment(v_repo)

            pr_before, _ = await client.get_json(f"/repos/{enc_owner}/{enc_repo}/pulls/{v_pr}")
            base_sha, head_sha, rev_before = _extract_pr_revision(pr_before)
            _verify_expected_pr_revision(
                rev_before,
                cursor_rev=cursor_rev,
                expected_pr_revision=expected_pr_revision,
            )

            # GitHub REST caps /pulls/{n}/commits at 250 commits (3 pages of 100)
            commits_page = await client.paginate_json_list(
                f"/repos/{enc_owner}/{enc_repo}/pulls/{v_pr}/commits",
                params={"per_page": 100},
                max_pages=3,
            )

            # Unconditional post-/commits SHA verification
            pr_after, _ = await client.get_json(f"/repos/{enc_owner}/{enc_repo}/pulls/{v_pr}")
            _, _, rev_after = _extract_pr_revision(pr_after)
            if rev_after != rev_before:
                raise ToolFailure(
                    "pr_revision_changed",
                    (
                        f"Pull request updated concurrently during commit scan "
                        f"({rev_before} -> {rev_after}); restart from page 1."
                    ),
                    retryable=True,
                    action="restart_from_page_1",
                    current_revision=rev_after,
                )

            assert isinstance(pr_before, dict)
            total_pr_commits = int(pr_before.get("commits", len(commits_page.items)))
            scanned_commits = len(commits_page.items)
            upstream_truncated = (
                total_pr_commits > 250
                or scanned_commits < total_pr_commits
                or commits_page.has_next_after_cap
            )
            coverage_complete = not upstream_truncated
            coverage_warning = (
                f"GitHub REST /commits endpoint returned {scanned_commits} of {total_pr_commits} "
                "PR commits (250-commit REST ceiling)."
                if upstream_truncated
                else None
            )

            body_cap = max(100, min(2000, budget // 4))
            normalized_commits: list[dict[str, Any]] = []
            for cm in commits_page.items:
                sha = str(cm.get("sha", ""))
                c_inner = cm.get("commit") if isinstance(cm.get("commit"), dict) else {}
                assert isinstance(c_inner, dict)
                git_author = (
                    c_inner.get("author") if isinstance(c_inner.get("author"), dict) else {}
                )
                git_committer = (
                    c_inner.get("committer") if isinstance(c_inner.get("committer"), dict) else {}
                )
                assert isinstance(git_author, dict)
                assert isinstance(git_committer, dict)
                gh_author = cm.get("author")
                raw_msg = str(c_inner.get("message") or "")
                headline, _, rest = raw_msg.partition("\n")
                trimmed_body = rest.strip()
                body_truncated = len(trimmed_body) > body_cap
                parents_raw = cm.get("parents")
                parents = [
                    str(p.get("sha", ""))
                    for p in (parents_raw if isinstance(parents_raw, list) else [])
                    if isinstance(p, dict) and p.get("sha")
                ]
                normalized_commits.append(
                    {
                        "sha": sha,
                        "short_sha": sha[:7],
                        "author_login": (
                            str(gh_author.get("login"))
                            if isinstance(gh_author, dict) and gh_author.get("login")
                            else None
                        ),
                        "author_name": git_author.get("name"),
                        "author_date": git_author.get("date"),
                        "committer_date": git_committer.get("date"),
                        "parents": parents,
                        "headline": headline[:400],
                        "body": trimmed_body[:body_cap],
                        "body_truncated": body_truncated,
                        "html_url": cm.get("html_url"),
                    }
                )

            def build_commits_env(
                chunk: list[dict[str, Any]],
                has_more: bool,
                next_off: int | None,
            ) -> dict[str, Any]:
                nxt_cur = (
                    encode_cursor(
                        "get_pr_commits",
                        target_key,
                        rev_before,
                        f_hash,
                        {"off": next_off},
                    )
                    if has_more and next_off is not None
                    else None
                )
                return {
                    "owner": v_owner,
                    "repo": v_repo,
                    "number": v_pr,
                    "base_sha": base_sha,
                    "head_sha": head_sha,
                    "pr_revision": rev_before,
                    "total_pr_commits": total_pr_commits,
                    "scanned_commits": scanned_commits,
                    "upstream_truncated": upstream_truncated,
                    "coverage_complete": coverage_complete,
                    "coverage_warning": coverage_warning,
                    "commits": chunk,
                    "has_more": has_more,
                    "next_cursor": nxt_cur,
                }

            payload, serialized = _pack_items_within_budget(
                normalized_commits,
                start_offset=offset,
                max_items=per_page,
                budget=budget,
                build_envelope=build_commits_env,
            )
            return build_success_result(payload, serialized, max_chars=budget)
        except GitHubAuthError:
            raise
        except ToolFailure as exc:
            return exc.to_call_tool_result()

    return ReviewASGIApp(mcp.streamable_http_app(), resource_lifespan)
