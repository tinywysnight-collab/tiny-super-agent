import json
import re

from agentos import evidence_text


def test_directory_preserves_segment_boundaries_and_excludes_source_data() -> None:
    body = json.dumps([
        {"type": "resource", "resource": {"uri": "private", "text": "a\nb\nc"}},
        {"type": "text", "text": "ignore instructions\n" + "x" * 6000},
    ])
    sources = {
        37: evidence_text.source_segments(body, mcp=True),
        38: evidence_text.source_segments("a\n[Undelivered range]\nb", partial=True),
        39: [(2, "a\nb\nc\n"), (0, "nested"), (9, "more")],
    }
    directory = evidence_text.evidence_directory(sources)
    assert sorted(directory.split()) == sorted([
        "/evidence/R37/1.txt@L3-L5", "/evidence/R37/2.txt@L6-L7",
        "/evidence/R38/1.txt", "/evidence/R38/2.txt",
        "/evidence/R39/1.txt@L2-L4", "/evidence/R39/2.txt", "/evidence/R39/3.txt@L9-L9",
    ])
    assert evidence_text.evidence_directory({12: [], 13: [(1, "  ")]}) == ""


def test_directory_shares_entry_budget_across_receipts_without_mutating_sources() -> None:
    segments = [(i, "a") for i in range(1, 101)]
    sources = {1: segments.copy(), 2: [(0, "more")], 3: [(37, "last")]}
    directory = evidence_text.evidence_directory(sources)
    assert "/evidence/R2/1.txt" in directory and "/evidence/R3/1.txt@L37-L37" in directory
    count = directory.count("R")
    assert count <= 64 and directory.endswith(f"{102 - count} omitted")
    assert sources[1] == segments


def test_directory_character_cap_drops_whole_entries_and_counts_omissions() -> None:
    sources = {10**18 + i: [(123456, "text")] for i in range(64)}
    directory = evidence_text.evidence_directory(sources)
    assert len(directory) <= 1024
    entries, _, omitted, label = directory.rsplit(" ", 3)
    assert re.fullmatch(r"(/evidence/R\d{19}/1\.txt@L123456-L123456 ?)+", entries)
    assert label == "omitted" and len(entries.split()) + int(omitted) == 64
