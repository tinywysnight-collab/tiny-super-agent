"""Search uses decoded observations and the same root lines as the native file view."""

import json

import pytest

from agentos import deep_graph
from agentos.evidence_text import cited_lines, source_segments


def render(value):
    root = "/large_tool_results/example"
    actual = deep_graph.tool_evidence({"server": "test"}, value)
    return deep_graph.evidence_files(root, actual)[root].split("\n")


@pytest.mark.parametrize("size", [1, 7_000])
@pytest.mark.parametrize(
    "wrap",
    [
        lambda text: text,
        lambda text: {"text": text},
        lambda text: [{"type": "text", "text": text}],
        lambda text: [{"type": "text", "text": text, "annotations": {"priority": 1}}],
    ],
)
def test_decoded_document_uses_real_one_based_lines(wrap, size):
    document = 'Intro\nregion["East"]\nwas retired\nReplacement applies\n' + "x" * size
    segments = source_segments(json.dumps(wrap(document)), mcp=True)
    assert segments == [(1, document)]
    assert cited_lines(segments, 2, 4) == 'region["East"]\nwas retired\nReplacement applies'


def test_separate_blocks_never_form_a_new_phrase_or_one_citation():
    parts = [{"type": "text", "text": "North\nEast"}, {"type": "text", "text": "West"}]
    segments = source_segments(json.dumps(parts), mcp=True)
    assert segments == [(1, "North\nEast"), (3, "West")]
    assert cited_lines(segments, 3, 3) == "West"
    assert cited_lines(segments, 2, 3) is None


def test_large_resource_blocks_skip_generated_header_and_uri_lines():
    blocks = [
        {"type": "resource", "resource": {"uri": "doc://a", "text": "a\n" + "x" * 6100}},
        {"type": "text", "text": "original"},
        {"type": "resource", "resource": {"uri": "doc://b", "text": "replacement\nactive"}},
    ]
    root = render(blocks)
    segments = source_segments(json.dumps(blocks), mcp=True)
    assert segments == [(3, "a\n" + "x" * 6100), (5, "original"), (7, "replacement\nactive")]
    assert cited_lines(segments, 7, 8) == "\n".join(root[6:8]) == "replacement\nactive"
    for line in [1, 2, 6]:
        assert cited_lines(segments, line, line) is None


@pytest.mark.parametrize(
    "wrap",
    [
        lambda rows: rows,
        lambda rows: {"count": len(rows), "records": rows},
        lambda rows: [{"type": "text", "text": json.dumps(rows)}],
    ],
)
def test_large_records_preserve_display_positions_without_duplicate_search_text(wrap):
    old = 'region["East"]\nretired'
    replacement = 'region["East"]\nactive'
    rows = [
        {"label": "first", "detail": old, "padding": "x" * 160_000, "extra": {"count": 2}},
        {"label": "second", "detail": replacement},
    ]
    value = wrap(rows)
    root = render(value)
    segments = source_segments(json.dumps(value), mcp=True)
    assert sum(text.count('region["East"]') for _, text in segments) == 2
    assert not any("=== [" in text or "/large_tool_results" in text for _, text in segments)
    for text in [old, replacement]:
        line = root.index(text.split("\n")[1])
        assert (line, text) in segments
        assert cited_lines(segments, line, line + 1) == text
        assert cited_lines(segments, line - 1, line + 1) is None
    for line, row in enumerate(root, 1):
        if row.startswith("=== ["):
            assert cited_lines(segments, line, line) is None


def test_small_structured_result_keeps_decoded_fields_separate():
    value = {"row": {"key": 'region["East"]', "body": "inactive\nnew rule"}, "other": "West"}
    segments = source_segments(json.dumps(value), mcp=True)
    assert any('region["East"]' in text for _, text in segments)
    assert any("inactive\nnew rule" in text for _, text in segments)
    assert not any("West" in text and "new rule" in text for _, text in segments)
    assert all(start == 0 for start, _ in segments)


def test_partial_received_windows_are_never_decoded_or_cited():
    first = json.dumps({"text": "looks\ncomplete"})
    body = first + "\n[Undelivered range]\n" + "remaining"
    segments = source_segments(body, mcp=True, partial=True)
    assert segments == [(0, first), (0, "remaining")]
    assert cited_lines(segments, 1, 1) is None


def test_ranges_are_bounded_without_truncating_or_accepting_empty_lines():
    segments = [(1, "x\n" * 41 + "x" * 2200 + "\n" + "z" * 2201 + "\n  ")]
    assert cited_lines(segments, 1, 40) == "\n".join(["x"] * 40)
    assert cited_lines(segments, 42, 42) == "x" * 2200
    for start, end in [(0, 1), (2, 1), (1, 41), (43, 43), (44, 44), (44, 45), (99, 99)]:
        assert cited_lines(segments, start, end) is None


def test_mixed_mcp_media_only_searches_real_text_and_never_invents_display_lines():
    value = [
        {"type": "image", "data": "do not index", "mimeType": "image/png"},
        {"type": "text", "text": "actual text", "_meta": {"note": "do not index"}},
    ]
    assert source_segments(json.dumps(value), mcp=True) == [(0, "actual text")]


def test_resource_containing_encoded_values_is_searchable_without_inventing_lines():
    block = {
        "type": "resource",
        "resource": {
            "uri": "doc://test",
            "text": json.dumps({"value": 'region["East"]\nactive'}),
        },
    }
    assert source_segments(json.dumps([block]), mcp=True) == [(0, 'region["East"]\nactive')]


def test_newline_in_generated_record_label_cannot_shift_a_citation():
    rows = [{"key\nwrap": "first", "other": "x" * 6100}, {"body": "old\nnew"}]
    segments = source_segments(json.dumps(rows), mcp=True)
    assert any(text == "old\nnew" for _, text in segments)
    assert all(line == 0 for line, _ in segments)
