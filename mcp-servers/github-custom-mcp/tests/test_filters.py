"""Unit tests for filters, cursor tamper detection, and serialized JSON budget fitting."""

import json

import pytest

from github_custom_mcp.cursors import (
    compute_filter_hash,
    decode_cursor,
    encode_cursor,
    fit_text_slice,
    serialized_len,
)
from github_custom_mcp.errors import ToolFailure
from github_custom_mcp.filters import (
    detect_language,
    matches_prefix,
    normalize_language,
    path_matches_filters,
)


def test_directory_boundary_and_language_aliases() -> None:
    assert matches_prefix("src/billing/calc.py", "src") is True
    assert matches_prefix("src/billing/calc.py", "/src/") is True
    assert matches_prefix("src2/billing/calc.py", "src") is False
    assert matches_prefix("src", "src") is True

    assert normalize_language("py") == "python"
    assert normalize_language(".TSX") == "typescript"
    assert normalize_language("yml") == "yaml"
    assert normalize_language("c++") == "cpp"

    assert detect_language("src/app.py") == "python"
    assert detect_language("Dockerfile") == "dockerfile"
    assert detect_language("Makefile") == "makefile"
    assert detect_language("assets/logo.png") is None

    assert path_matches_filters(
        "src/billing/calc.py",
        languages=["py"],
        path_prefixes=["src/"],
        exclude_prefixes=["src/generated/"],
    )
    assert not path_matches_filters(
        "src/generated/proto_pb2.py",
        languages=["py"],
        path_prefixes=["src/"],
        exclude_prefixes=["src/generated/"],
    )
    assert not path_matches_filters("src2/calc.py", path_prefixes=["src"])


def test_cursor_roundtrip_and_tamper_detection() -> None:
    fh_py = compute_filter_hash({"languages": ["python"], "prefixes": ["src"]})
    fh_js = compute_filter_hash({"languages": ["javascript"], "prefixes": ["src"]})
    assert fh_py != fh_js

    cur = encode_cursor("get_pr_overview", "acme/payments#42", "base:head1", fh_py, {"off": 2})
    rev, pos = decode_cursor(
        cur,
        expected_tool="get_pr_overview",
        expected_target="acme/payments#42",
        expected_filter_hash=fh_py,
    )
    assert rev == "base:head1"
    assert pos == {"off": 2}

    with pytest.raises(ToolFailure) as exc_filter:
        decode_cursor(
            cur,
            expected_tool="get_pr_overview",
            expected_target="acme/payments#42",
            expected_filter_hash=fh_js,
        )
    assert exc_filter.value.error_code == "cursor_mismatch"
    assert exc_filter.value.action == "restart_from_page_1"

    with pytest.raises(ToolFailure) as exc_bad:
        decode_cursor(
            "not-valid-base64-json!!!",
            expected_tool="get_pr_overview",
            expected_target="acme/payments#42",
            expected_filter_hash=fh_py,
        )
    assert exc_bad.value.error_code == "invalid_argument"


def test_fit_text_slice_under_heavy_quote_escaping() -> None:
    quote_heavy = ('a"' * 5900) + "QUOTE_TAIL_END"
    pos = 0
    reconstructed: list[str] = []
    while pos < len(quote_heavy):
        end = fit_text_slice(
            quote_heavy,
            pos,
            4000,
            lambda chunk, next_off: {
                "chunk": chunk,
                "has_more": next_off < len(quote_heavy),
                "next_cursor": "x" * 160 if next_off < len(quote_heavy) else None,
            },
        )
        assert end > pos
        slice_str = quote_heavy[pos:end]
        payload = {
            "chunk": slice_str,
            "has_more": end < len(quote_heavy),
            "next_cursor": "x" * 160 if end < len(quote_heavy) else None,
        }
        assert serialized_len(payload) <= 4000
        assert len(json.dumps(payload, ensure_ascii=False)) <= 4000
        reconstructed.append(slice_str)
        pos = end
    assert "".join(reconstructed) == quote_heavy
