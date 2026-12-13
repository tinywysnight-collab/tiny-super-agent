"""Preserve boundaries and original positions when projecting a native file view."""

import json

import pytest
from deepagents.backends.utils import file_data_to_string

from agentos.verification_search import EvidenceFiles, InvalidReference


def test_each_block_or_shared_window_is_a_separate_virtual_file():
    text = "identical"
    blocks = json.dumps([{"type": "text", "text": text}] * 2)
    evidence = EvidenceFiles(
        {1: blocks, 2: text + "\n[Undelivered range]\n" + text, 3: text},
        mcp={1}, partial=[2],
    )
    assert set(evidence.files) == {
        f"/evidence/R{receipt}/{segment}.txt"
        for receipt, segment in ((1, 1), (1, 2), (2, 1), (2, 2), (3, 1))
    }
    assert all(file_data_to_string(value) == text for value in evidence.files.values())
    assert text not in evidence.directory
    with pytest.raises(InvalidReference):
        EvidenceFiles({1: blocks}, mcp={1}, answer="Result [R1:L1-L2]")
    with pytest.raises(InvalidReference):
        EvidenceFiles({2: text}, partial=[2], answer="Result [R2:L1-L1]")


def test_long_lines_remain_readable_without_changing_original_citations():
    body = "first" + "x" * 160000 + "last"
    evidence = EvidenceFiles({8: body + "\ncorrection"}, answer="Reported [R8:L2-L2]")
    rows = file_data_to_string(evidence.files["/evidence/R8/1.txt"]).split("\n")
    assert "".join(rows[:-1]) == body and rows[-1] == "correction"
    assert max(map(len, rows)) <= 2000
    assert "correction" in str(evidence.citations) and "first" not in str(evidence.citations)


def test_receipt_paths_do_not_derive_from_source_keys_or_names():
    data = json.dumps({"../../workspace/notes.md": "hidden label\nreal text"})
    evidence = EvidenceFiles({3: data})
    assert list(evidence.files) == ["/evidence/R3/1.txt"]
    assert "workspace" not in evidence.directory
