"""Collision-proof thread @handle allocation and offset-bound @mention resolution."""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from .store import Problem

RESERVED_HANDLES: frozenset[str] = frozenset({"all", "here", "everyone", "router", "system"})

_SLUG_CLEAN_RE = re.compile(r"[^a-z0-9]+")
_MENTION_AT_RE = re.compile(r"(?<![\w@])@")
_BOUNDARY_RE = r"(?=$|[\s,:;，：；。！？!?)\]}>\"'])"


def _slugify(name: str) -> str:
    cleaned = _SLUG_CLEAN_RE.sub("-", name.strip().lower()).strip("-")
    slug = cleaned[:40].strip("-")
    return slug or "agent"


def allocate_handle(name: str, agent_id: str, taken_handles: Collection[str]) -> str:
    """Allocate a collision-proof, non-reserved @handle unique within a thread."""
    taken = {str(h).lower() for h in taken_handles if h}
    slug = _slugify(name)
    if slug not in RESERVED_HANDLES and slug not in taken:
        return slug

    safe_id = re.sub(r"[^a-z0-9]", "", agent_id.lower()) or "id"
    for prefix_len in (6, 10):
        suffix = safe_id[:prefix_len]
        candidate = f"{slug[: max(1, 40 - len(suffix) - 1)]}-{suffix}"
        if candidate not in RESERVED_HANDLES and candidate not in taken:
            return candidate

    counter = 2
    while True:
        suffix = str(counter)
        candidate = f"{slug[: max(1, 40 - len(suffix) - 1)]}-{suffix}"
        if candidate not in RESERVED_HANDLES and candidate not in taken:
            return candidate
        counter += 1


def find_code_ranges(text: str) -> list[tuple[int, int]]:
    """Return sorted [start, end) code-point ranges covering fenced and inline Markdown code."""
    ranges: list[tuple[int, int]] = []
    n = len(text)
    pos = 0
    line_start = True

    while pos < n:
        if line_start:
            # Check for fenced code block opening (up to 3 leading spaces, 3+ ` or ~)
            scan = pos
            spaces = 0
            while scan < n and text[scan] == " " and spaces < 3:
                scan += 1
                spaces += 1
            if scan < n and text[scan] in ("`", "~"):
                ch = text[scan]
                fence_end = scan
                while fence_end < n and text[fence_end] == ch:
                    fence_end += 1
                fence_len = fence_end - scan
                if fence_len >= 3:
                    # For backtick fences, info string must not contain backticks (CommonMark)
                    nl = text.find("\n", fence_end)
                    info = text[fence_end : (n if nl == -1 else nl)]
                    if ch == "~" or "`" not in info:
                        block_start = pos
                        if nl == -1:
                            ranges.append((block_start, n))
                            break
                        cur = nl + 1
                        closed_end = n
                        while cur < n:
                            next_nl = text.find("\n", cur)
                            line_end = n if next_nl == -1 else next_nl
                            line = text[cur:line_end]
                            stripped = line.lstrip(" ")
                            lead = len(line) - len(stripped)
                            if (
                                lead <= 3
                                and stripped.startswith(ch * fence_len)
                                and stripped.rstrip(" \t\r").strip(ch) == ""
                            ):
                                closed_end = line_end + (1 if next_nl != -1 else 0)
                                break
                            cur = n if next_nl == -1 else next_nl + 1
                        ranges.append((block_start, closed_end))
                        pos = closed_end
                        line_start = True
                        continue

        ch = text[pos]
        if ch == "`":
            tick_end = pos
            while tick_end < n and text[tick_end] == "`":
                tick_end += 1
            ticks = tick_end - pos
            # Search for matching exact-length closing backtick run
            search = tick_end
            matched_end = -1
            while search < n:
                idx = text.find("`", search)
                if idx == -1:
                    break
                close_end = idx
                while close_end < n and text[close_end] == "`":
                    close_end += 1
                if close_end - idx == ticks:
                    matched_end = close_end
                    break
                search = close_end
            if matched_end != -1:
                ranges.append((pos, matched_end))
                pos = matched_end
                line_start = pos > 0 and text[pos - 1] == "\n"
                continue
            pos = tick_end
            line_start = False
            continue

        line_start = ch == "\n"
        pos += 1

    return ranges


def _overlaps_any(start: int, end: int, ranges: Sequence[tuple[int, int]]) -> bool:
    for r_start, r_end in ranges:
        if start < r_end and end > r_start:
            return True
    return False


def _match_candidate(
    tail: str,
    candidates: Sequence[Mapping[str, Any]],
    *,
    by_handle_first: bool,
) -> tuple[list[Mapping[str, Any]], int]:
    """Match the longest candidate handle (if enabled) or display name at the start of `tail`."""
    if by_handle_first:
        handle_matches: list[tuple[Mapping[str, Any], int]] = []
        for cand in candidates:
            handle = str(cand.get("handle") or "").strip()
            if not handle:
                continue
            m = re.match(re.escape(handle) + _BOUNDARY_RE, tail, re.IGNORECASE)
            if m is not None:
                handle_matches.append((cand, len(handle)))
        if handle_matches:
            longest = max(length for _, length in handle_matches)
            best = [c for c, length in handle_matches if length == longest]
            return best, longest

    name_matches: list[tuple[Mapping[str, Any], int]] = []
    for cand in candidates:
        name = str(cand.get("name") or cand.get("display_name") or "").strip()
        if not name:
            continue
        m = re.match(re.escape(name) + _BOUNDARY_RE, tail, re.IGNORECASE)
        if m is not None:
            name_matches.append((cand, len(name)))
    if name_matches:
        longest = max(length for _, length in name_matches)
        best = [c for c, length in name_matches if length == longest]
        return best, longest
    return [], 0


def resolve_mentions(
    text: str,
    mention_tokens: Sequence[Mapping[str, Any]] | None,
    candidates: Sequence[Mapping[str, Any]],
    *,
    in_thread: bool = False,
    inactive_candidates: Sequence[Mapping[str, Any]] = (),
    workspace_candidates: Sequence[Mapping[str, Any]] = (),
    strict_unknown_in_thread: bool = True,
) -> list[str]:
    """Resolve offset-bound `mention_tokens` and unbound non-code `@mentions` in left-to-right order.

    Deduplicates repeated Agent IDs at their first occurrence offset.
    """
    code_ranges = find_code_ranges(text)
    by_id: dict[str, Mapping[str, Any]] = {str(c["id"]): c for c in candidates}
    ordered_hits: list[tuple[int, str]] = []
    claimed_spans: list[tuple[int, int]] = []

    prev_end = 0
    for tok in mention_tokens or ():
        raw_start = tok.get("start")
        raw_end = tok.get("end")
        raw_agent_id = tok.get("agent_id")
        raw_text = tok.get("text")
        if (
            isinstance(raw_start, bool)
            or isinstance(raw_end, bool)
            or not isinstance(raw_start, int)
            or not isinstance(raw_end, int)
            or not isinstance(raw_agent_id, str)
            or not raw_agent_id.strip()
            or not isinstance(raw_text, str)
            or not raw_text.startswith("@")
        ):
            raise Problem(422, "invalid_mention_span")
        if raw_start < 0 or raw_end <= raw_start or raw_end > len(text):
            raise Problem(422, "invalid_mention_span")
        if raw_start < prev_end:
            raise Problem(422, "invalid_mention_span")
        if text[raw_start:raw_end] != raw_text:
            raise Problem(422, "invalid_mention_span")
        if _overlaps_any(raw_start, raw_end, code_ranges):
            raise Problem(422, "invalid_mention_span")
        agent_id = raw_agent_id.strip()
        if agent_id not in by_id:
            raise Problem(422, "agent_not_in_thread" if in_thread else "unknown_mention")
        claimed_spans.append((raw_start, raw_end))
        ordered_hits.append((raw_start, agent_id))
        prev_end = raw_end

    # Scan unbound `@` occurrences outside code ranges and outside claimed mention_token spans.
    scan_pos = 0
    while scan_pos < len(text):
        match = _MENTION_AT_RE.search(text, scan_pos)
        if match is None:
            break
        at_idx = match.start()
        if _overlaps_any(at_idx, at_idx + 1, code_ranges) or _overlaps_any(
            at_idx, at_idx + 1, claimed_spans
        ):
            scan_pos = at_idx + 1
            continue
        tail = text[at_idx + 1 :]
        if not tail or tail[0].isspace():
            if not in_thread:
                raise Problem(422, "unknown_mention")
            scan_pos = at_idx + 1
            continue

        matched, length = _match_candidate(tail, candidates, by_handle_first=in_thread)
        if matched:
            if len(matched) != 1:
                raise Problem(409, "ambiguous_agent")
            ordered_hits.append((at_idx, str(matched[0]["id"])))
            scan_pos = at_idx + 1 + length
            continue

        if in_thread:
            # Check if it targeted an inactive thread Agent or an uninvited workspace Agent
            inactive_matched, _ = _match_candidate(tail, inactive_candidates, by_handle_first=True)
            ws_matched, _ = _match_candidate(tail, workspace_candidates, by_handle_first=False)
            if inactive_matched or ws_matched:
                raise Problem(422, "agent_not_in_thread")
            if strict_unknown_in_thread:
                raise Problem(422, "agent_not_in_thread")
            scan_pos = at_idx + 1
            continue

        raise Problem(422, "unknown_mention")

    ordered_hits.sort(key=lambda pair: pair[0])
    deduped: list[str] = []
    seen: set[str] = set()
    for _offset, aid in ordered_hits:
        if aid not in seen:
            seen.add(aid)
            deduped.append(aid)
    return deduped
