"""Unified diff hunk parser, [old:new] line formatter, and lossless intra-line slicer."""

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .cursors import fit_text_slice, serialize_payload
from .errors import ToolFailure

_HUNK_HEADER_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")


@dataclass(frozen=True)
class FormattedDiffFile:
    filename: str
    lines: tuple[str, ...]


def format_pr_file_diff(file_entry: Mapping[str, Any]) -> FormattedDiffFile:
    filename = str(file_entry.get("filename", ""))
    status = str(file_entry.get("status", "modified"))
    additions = int(file_entry.get("additions", 0))
    deletions = int(file_entry.get("deletions", 0))
    changes = int(file_entry.get("changes", additions + deletions))
    prev = file_entry.get("previous_filename")
    rename_note = f", from {prev}" if isinstance(prev, str) and prev else ""
    header = f"=== {filename} ({status}, +{additions}/-{deletions}{rename_note}) ==="

    patch = file_entry.get("patch")
    if not isinstance(patch, str) or not patch:
        notice = (
            f"[no inline patch returned by GitHub (status={status}, changes={changes}); "
            "inspect via read_repo_file using base_sha or head_sha if text]"
        )
        return FormattedDiffFile(filename=filename, lines=(header, notice))

    out_lines: list[str] = [header]
    old_ln = 0
    new_ln = 0
    in_hunk = False

    for raw_line in patch.split("\n"):
        hunk_match = _HUNK_HEADER_RE.match(raw_line)
        if hunk_match:
            old_ln = int(hunk_match.group(1))
            new_ln = int(hunk_match.group(3))
            in_hunk = True
            out_lines.append(raw_line)
            continue

        if not in_hunk:
            out_lines.append(raw_line)
            continue

        if raw_line.startswith("+"):
            out_lines.append(f"-:{new_ln} +{raw_line[1:]}")
            new_ln += 1
        elif raw_line.startswith("-"):
            out_lines.append(f"{old_ln}:- -{raw_line[1:]}")
            old_ln += 1
        elif raw_line.startswith(" "):
            out_lines.append(f"{old_ln}:{new_ln}  {raw_line[1:]}")
            old_ln += 1
            new_ln += 1
        elif raw_line.startswith("\\"):
            out_lines.append(f"-:- {raw_line}")
        else:
            out_lines.append(raw_line)

    return FormattedDiffFile(filename=filename, lines=tuple(out_lines))


def _advance_line_pos(
    files: Sequence[FormattedDiffFile],
    file_idx: int,
    line_idx: int,
) -> tuple[int, int, int] | None:
    next_line = line_idx + 1
    if next_line < len(files[file_idx].lines):
        return (file_idx, next_line, 0)
    next_file = file_idx + 1
    while next_file < len(files):
        if files[next_file].lines:
            return (next_file, 0, 0)
        next_file += 1
    return None


def paginate_diff_files(
    files: Sequence[FormattedDiffFile],
    *,
    start_file: int,
    start_line: int,
    start_char: int,
    max_chars: int,
    build_envelope: Callable[
        [str, list[str], dict[str, Any] | None, bool, tuple[int, int, int] | None],
        dict[str, Any],
    ],
) -> tuple[dict[str, Any], str]:
    if not files:
        empty_env = build_envelope("", [], None, False, None)
        empty_ser = serialize_payload(empty_env)
        if len(empty_ser) > max_chars:
            raise ToolFailure(
                "invalid_argument",
                f"max_chars={max_chars} is too small to fit response metadata; increase max_chars.",
                retryable=False,
                action="fix_arguments",
            )
        return empty_env, empty_ser

    if (
        start_file < 0
        or start_file >= len(files)
        or start_line < 0
        or start_line >= len(files[start_file].lines)
        or start_char < 0
        or start_char >= len(files[start_file].lines[start_line])
        and len(files[start_file].lines[start_line]) > 0
    ):
        raise ToolFailure(
            "invalid_argument",
            "Pagination cursor offset is out of bounds for matched diff files.",
            retryable=False,
            action="restart_from_page_1",
        )

    # Case 1: Resuming mid-line (start_char > 0) -> finish or advance this single line slice
    if start_char > 0:
        cur_file = files[start_file]
        line_text = cur_file.lines[start_line]

        def probe_mid(chunk: str, next_end: int) -> dict[str, Any]:
            nxt = (
                (start_file, start_line, next_end)
                if next_end < len(line_text)
                else _advance_line_pos(files, start_file, start_line)
            )
            partial_info = {
                "file": cur_file.filename,
                "line_index": start_line,
                "char_offset": start_char,
                "char_end": next_end,
                "total_chars": len(line_text),
            }
            return build_envelope(chunk, [cur_file.filename], partial_info, nxt is not None, nxt)

        end_off = fit_text_slice(line_text, start_char, max_chars, probe_mid)
        chunk = line_text[start_char:end_off]
        final_env = probe_mid(chunk, end_off)
        return final_env, serialize_payload(final_env)

    # Case 2: Starting at line boundary (start_char == 0)
    emitted_lines: list[str] = []
    included_files: list[str] = []
    cur_pos: tuple[int, int, int] | None = (start_file, start_line, 0)
    last_good: tuple[dict[str, Any], str] | None = None

    while cur_pos is not None:
        f_idx, l_idx, _ = cur_pos
        cur_file = files[f_idx]
        line_text = cur_file.lines[l_idx]

        candidate_lines = [*emitted_lines, line_text]
        candidate_files = list(included_files)
        if cur_file.filename not in candidate_files:
            candidate_files.append(cur_file.filename)
        nxt_pos = _advance_line_pos(files, f_idx, l_idx)
        candidate_text = "\n".join(candidate_lines)
        candidate_env = build_envelope(
            candidate_text,
            candidate_files,
            None,
            nxt_pos is not None,
            nxt_pos,
        )
        candidate_ser = serialize_payload(candidate_env)

        if len(candidate_ser) <= max_chars:
            emitted_lines = candidate_lines
            included_files = candidate_files
            last_good = (candidate_env, candidate_ser)
            cur_pos = nxt_pos
            continue

        # Did not fit whole! If we already emitted at least 1 line, stop cleanly before this line.
        if last_good is not None:
            return last_good

        # Otherwise this very first line on a fresh page exceeds max_chars -> slice intra-line!
        return _slice_first_line_on_page(files, f_idx, l_idx, max_chars, build_envelope)

    assert last_good is not None
    return last_good


def _slice_first_line_on_page(
    files: Sequence[FormattedDiffFile],
    f_idx: int,
    l_idx: int,
    max_chars: int,
    build_envelope: Callable[
        [str, list[str], dict[str, Any] | None, bool, tuple[int, int, int] | None],
        dict[str, Any],
    ],
) -> tuple[dict[str, Any], str]:
    cur_file = files[f_idx]
    line_text = cur_file.lines[l_idx]

    def probe_first(chunk: str, next_end: int) -> dict[str, Any]:
        nxt = (
            (f_idx, l_idx, next_end)
            if next_end < len(line_text)
            else _advance_line_pos(files, f_idx, l_idx)
        )
        partial_info = {
            "file": cur_file.filename,
            "line_index": l_idx,
            "char_offset": 0,
            "char_end": next_end,
            "total_chars": len(line_text),
        }
        return build_envelope(chunk, [cur_file.filename], partial_info, nxt is not None, nxt)

    end_off = fit_text_slice(line_text, 0, max_chars, probe_first)
    chunk = line_text[0:end_off]
    sliced_env = probe_first(chunk, end_off)
    return sliced_env, serialize_payload(sliced_env)
