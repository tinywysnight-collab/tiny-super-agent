"""Decode frozen observations without making display-only material searchable."""

import json
from collections.abc import Iterator
from itertools import chain, islice, zip_longest
from typing import Any, TypeGuard

EVIDENCE_INLINE_LIMIT = 6000
MAX_CITATION_LINES = 40
MAX_CITATION_CHARS = 2200
MAX_DIRECTORY_ENTRIES = 64
MAX_DIRECTORY_CHARS = 1024


def plain_mcp_text(value: object) -> TypeGuard[list[dict[str, str]]]:
    """Only unadorned text blocks are flattened by the business tool."""
    return (
        isinstance(value, list)
        and bool(value)
        and all(
            isinstance(block, dict)
            and block.keys() == {"type", "text"}
            and block["type"] == "text"
            and isinstance(block["text"], str)
            for block in value
        )
    )


def mcp_blocks(value: object) -> list[tuple[str | None, str]]:
    """Keep source bodies distinct from the URI lines added to the file view."""
    if not isinstance(value, list):
        return []
    blocks: list[tuple[str | None, str]] = []
    for block in value:
        if not isinstance(block, dict) or not block.keys() <= {
            "type",
            "text",
            "resource",
            "annotations",
            "_meta",
        }:
            return []
        if block.get("type") == "text" and isinstance(block.get("text"), str):
            blocks.append((None, block["text"]))
        elif block.get("type") == "resource" and isinstance(
            resource := block.get("resource"), dict
        ):
            if not isinstance(resource.get("text"), str):
                return []
            blocks.append((str(resource.get("uri", "")), resource["text"]))
        else:
            return []
    return blocks


def structured_records(value: object) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Recognize a record collection with optional scalar fields around it."""
    if isinstance(value, list) and len(value) >= 2 and all(isinstance(x, dict) for x in value):
        return value, {}
    if isinstance(value, dict):
        fields = [
            k
            for k, v in value.items()
            if isinstance(v, list) and len(v) >= 2 and all(isinstance(x, dict) for x in v)
        ]
        if len(fields) == 1 and all(
            v is None or isinstance(v, (str, int, float, bool))
            for k, v in value.items()
            if k != fields[0]
        ):
            return value[fields[0]], {k: v for k, v in value.items() if k != fields[0]}
    return [], {}


def record_fields(record: dict[str, Any]) -> Iterator[tuple[Any, list[str]]]:
    """Yield the source value and its physical lines in the saved record view."""
    for key, val in record.items():
        if isinstance(val, str) and "\n" in val:
            yield val, [f"{key}:", *val.splitlines()]
        elif isinstance(val, (dict, list)):
            dumped = json.dumps(val, ensure_ascii=False, indent=2).splitlines()
            if len(dumped) <= 1:
                yield val, [f"{key}: {dumped[0] if dumped else 'null'}"]
            else:
                yield val, [f"{key}:", *("  " + row for row in dumped)]
        else:
            yield val, [f"{key}: {json.dumps(val, ensure_ascii=False)}"]


def _unpositioned(value: object) -> Iterator[tuple[int, str]]:
    """Separate structured fields whose decoded text has no direct display range."""
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, (dict, list, str)):
                yield from _unpositioned(item)
            else:
                yield 0, json.dumps({key: item}, ensure_ascii=False)[1:-1]
    elif isinstance(value, list):
        for item in value:
            yield from _unpositioned(item)
    elif isinstance(value, str):
        yield 0, value
    else:
        yield 0, json.dumps(value)


def _record_segments(records: list[dict[str, Any]], meta: dict[str, Any]) -> list[tuple[int, str]]:
    # Unescaped newlines in field names change both headers and source line numbers.
    if any("\n" in key for record in chain((meta,), records) for key in record):
        return [*_unpositioned(meta), *_unpositioned(records)]
    segments: list[tuple[int, str]] = []
    line = 1
    for index, record in enumerate(chain((meta,), records)):
        if index:
            line += 1  # Generated record header, never an observation.
        for value, lines in record_fields(record):
            if isinstance(value, str) and "\n" in value:
                segments.append((line + 1, "\n".join(lines[1:])))
            elif isinstance(value, (dict, list)) or (
                isinstance(value, str) and not lines[0].endswith(f'"{value}"')
            ):
                segments.extend(_unpositioned(value))
            else:
                segments.append((line, lines[0]))
            line += len(lines)
    return segments


def _embedded(text: str) -> object | None:
    if text.startswith(("[", "{")):
        try:
            decoded: object = json.loads(text)
            return decoded
        except ValueError:
            pass  # Plain text can start with a bracket too.
    return None


def source_segments(
    body: str,
    *,
    partial: bool = False,
    mcp: bool = False,
) -> list[tuple[int, str]]:
    """Return one-based root lines and original text. Zero denotes search-only material."""
    if partial:
        # A received slice may look like complete JSON by accident.
        return [(0, part) for part in body.split("\n[Undelivered range]\n") if part]
    try:
        value = json.loads(body)
    except ValueError:
        return [(1, body)]

    if mcp and plain_mcp_text(value) and len(value) == 1:
        value = value[0]["text"]
    if isinstance(value, str):
        body = value
        value = _embedded(body)
        if value is None:
            return [(1, body)]

    saved = len(body) > EVIDENCE_INLINE_LIMIT
    if blocks := mcp_blocks(value):
        # A saved resource view adds a heading and a URI before each resource body.
        resources = saved and any(uri is not None for uri, _ in blocks)
        line = 2 if resources else 1
        segments: list[tuple[int, str]] = []
        for uri, text in blocks:
            if resources and uri is not None:
                line += 1 + uri.count("\n")
            if (nested := _embedded(text)) is not None:
                segments.extend(_unpositioned(nested))
            else:
                segments.append((line, text))
            line += 1 + text.count("\n")
        return segments
    if (
        mcp
        and isinstance(value, list)
        and all(
            isinstance(block, dict)
            and block.get("type") in ("text", "resource", "resource_link", "audio", "image")
            for block in value
        )
    ):
        # Mixed media lacks a common text view. Exclude binary data and annotations.
        return [(0, text) for block in value for _, text in mcp_blocks([block])]
    if isinstance(value, dict) and len(value) == 1:
        document = next(iter(value.values()))
        if isinstance(document, str):
            return [(1 if not saved or "\n" in document else 0, document)]
    if saved:
        records, meta = structured_records(value)
        if records:
            return _record_segments(records, meta)
        if isinstance(value, dict) and any(
            isinstance(v, str) and "\n" in v for v in value.values()
        ):
            return _record_segments([], value)
    return list(_unpositioned(value))


def evidence_directory(sources: dict[int, list[tuple[int, str]]]) -> str:
    """List numeric positions only, taking one entry per receipt each round."""
    rows: list[list[str]] = []
    total = 0
    for seq, segments in sources.items():
        entries: list[str] = []
        for index, (line, text) in enumerate(segments, 1):
            if not text or text.isspace():
                continue
            total += 1
            if len(rows) < MAX_DIRECTORY_ENTRIES and len(entries) < MAX_DIRECTORY_ENTRIES:
                end = line + text.count("\n") - text.endswith("\n")
                span = f"@L{line}-L{end}" if line else ""
                entries.append(f"/evidence/R{seq}/{index}.txt{span}")
        if entries and len(rows) < MAX_DIRECTORY_ENTRIES:
            rows.append(entries)

    positions = (entry for group in zip_longest(*rows) for entry in group if entry)
    shown = list(islice(positions, MAX_DIRECTORY_ENTRIES))
    while True:
        omitted = total - len(shown)
        directory = " ".join(shown) + (f" … {omitted} omitted" if omitted else "")
        if len(directory) <= MAX_DIRECTORY_CHARS:
            return directory
        shown.pop()


def cited_lines(segments: list[tuple[int, str]], start: int, end: int) -> str | None:
    """Resolve one complete, bounded range inside a single source segment."""
    if start < 1 or end < start or end - start >= MAX_CITATION_LINES:
        return None
    for line, text in segments:
        if not line or line > start or end > line + text.count("\n"):
            continue
        offset = 0
        for _ in range(start - line):
            offset = text.index("\n", offset) + 1
        # Bound the temporary slice even when an individual line is very long.
        count = end - start + 1
        lines = text[offset : offset + MAX_CITATION_CHARS + 1].split("\n", count)
        excerpt = "\n".join(lines[:count])
        if len(excerpt) <= MAX_CITATION_CHARS and excerpt.strip():
            return excerpt
        return None
    return None
