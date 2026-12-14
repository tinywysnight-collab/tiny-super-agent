"""Unit tests for unified diff line numbering and lossless intra-line pagination."""

import json

from github_custom_mcp.diff_format import format_pr_file_diff, paginate_diff_files


def test_hunk_line_numbering_and_no_newline_marker() -> None:
    patch = (
        "@@ -10,4 +20,5 @@ def compute():\n"
        "     base = 1\n"
        "-    old_val = 2\n"
        "+    new_val = 3\n"
        "+    extra = 4\n"
        "     return base\n"
        "\\ No newline at end of file"
    )
    formatted = format_pr_file_diff(
        {
            "filename": "src/calc.py",
            "status": "modified",
            "additions": 2,
            "deletions": 1,
            "changes": 3,
            "patch": patch,
        }
    )
    assert formatted.lines[0].startswith("=== src/calc.py (modified, +2/-1)")
    assert formatted.lines[1] == "@@ -10,4 +20,5 @@ def compute():"
    assert formatted.lines[2] == "10:20      base = 1"
    assert formatted.lines[3] == "11:- -    old_val = 2"
    assert formatted.lines[4] == "-:21 +    new_val = 3"
    assert formatted.lines[5] == "-:22 +    extra = 4"
    assert formatted.lines[6] == "12:23      return base"
    assert formatted.lines[7] == "-:- \\ No newline at end of file"


def test_patchless_and_renamed_file_formatting() -> None:
    formatted = format_pr_file_diff(
        {
            "filename": "assets/new_logo.png",
            "previous_filename": "assets/old_logo.png",
            "status": "renamed",
            "additions": 0,
            "deletions": 0,
            "changes": 0,
        }
    )
    assert "from assets/old_logo.png" in formatted.lines[0]
    assert "read_repo_file" in formatted.lines[1]


def test_lossless_pagination_with_oversized_and_quote_heavy_lines() -> None:
    long_line = "+" + ("x" * 2500) + "TAIL_SENTINEL_END_991"
    quote_line = "+" + ('q"' * 3500) + "QUOTE_SENTINEL_777"
    f1 = format_pr_file_diff(
        {
            "filename": "src/long.py",
            "status": "modified",
            "additions": 2,
            "deletions": 0,
            "changes": 2,
            "patch": f"@@ -1,1 +1,3 @@\n keep = True\n{long_line}\n{quote_line}",
        }
    )

    cursor: tuple[int, int, int] | None = (0, 0, 0)
    assembled_parts: list[str] = []
    pages = 0
    while cursor is not None:
        pages += 1
        f_idx, l_idx, c_off = cursor
        is_cont = c_off > 0
        payload, serialized = paginate_diff_files(
            [f1],
            start_file=f_idx,
            start_line=l_idx,
            start_char=c_off,
            max_chars=1500,
            build_envelope=lambda diff_text, inc_files, partial, has_more, next_pos, _c=is_cont: {
                "diff": diff_text,
                "included_files": inc_files,
                "partial_line": partial,
                "continued_from_previous": _c,
                "has_more": has_more,
                "next_pos": list(next_pos) if next_pos else None,
            },
        )
        assert len(serialized) <= 1500
        assert len(json.dumps(payload, ensure_ascii=False)) <= 1500
        if payload["continued_from_previous"] and assembled_parts:
            assembled_parts[-1] = assembled_parts[-1] + str(payload["diff"])
        else:
            assembled_parts.append(str(payload["diff"]))
        nxt = payload["next_pos"]
        cursor = (nxt[0], nxt[1], nxt[2]) if nxt is not None else None

    assert pages >= 6
    full_text = "\n".join(assembled_parts)
    assert full_text.count("TAIL_SENTINEL_END_991") == 1
    assert full_text.count("QUOTE_SENTINEL_777") == 1
    assert full_text == "\n".join(f1.lines)
