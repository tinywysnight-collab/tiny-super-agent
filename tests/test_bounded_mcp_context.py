import json

import httpx
import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from test_deep_graph import ScriptModel, config, ignore_framework_receipt, invoke_tool

from agentos.deep_graph import build_graph
from agentos.runtime import run_failure_code


async def test_medium_github_source_is_saved_and_pageable():
    source = "\n".join(f"line_{i} = 'some content'" for i in range(650))
    blob = [
        {"type": "text", "text": "File acquired"},
        {
            "type": "resource",
            "resource": {
                "uri": "repo://demo/src/demo.py",
                "mimeType": "text/plain",
                "text": source,
            },
        },
    ]

    async def execute(*args):
        return blob

    spec = {
        "server": "gh",
        "github": True,
        "name": "get_file_contents",
        "parameters": {"type": "object", "properties": {}},
        "description": "Read a file",
    }
    model = ScriptModel(
        responses=[
            invoke_tool("lookup", {}, "source"),
            invoke_tool(
                "read_file",
                {"file_path": "/large_tool_results/source", "offset": 601, "limit": 5},
                "page",
            ),
            AIMessage(content="done"),
        ]
    )
    graph = build_graph(
        model, "", ["lookup"], {"lookup": spec}, execute, InMemorySaver(), ignore_framework_receipt
    )
    state = await graph.ainvoke({"messages": [("user", "Review the change")]}, config("bounded"))
    raw_path = "/large_tool_results/raw/source"
    assert json.loads(state["files"][raw_path]["content"]) == blob
    first, page = [m.content for m in state["messages"] if isinstance(m, ToolMessage)]
    assert raw_path in first
    assert "/large_tool_results/source" in first and len(first) < 900
    assert "line_601" in page and "line_200" not in page


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("read_file", {"file_path": "/large_tool_results/a", "offset": 20, "limit": 20}),
        ("grep", {"path": "/large_tool_results", "pattern": "marker", "output_mode": "content"}),
        ("grep", {"path": "/large_tool_results/.", "pattern": "marker", "output_mode": "content"}),
    ],
)
def test_old_evidence_pages_are_retrievable_without_replaying_their_text(name, args):
    from agentos.model_history import compact_history

    history = []
    for i in range(10):
        history.extend(
            [
                invoke_tool(
                    name,
                    args,
                    f"p{i}",
                ),
                ToolMessage(content=str(i) * 5000, tool_call_id=f"p{i}", name=name),
            ]
        )
    history.append(ToolMessage(content="ordinary result", tool_call_id="lookup"))
    projected, count = compact_history(history, 16_000, 0.5)
    assert count > 0
    assert projected[1].tool_call_id == "p0" and "/large_tool_results" in projected[1].content
    assert all(key in projected[1].content for key in args)
    assert (
        sum(
            len(m.content)
            for m in projected
            if isinstance(m, ToolMessage) and m.content.isdecimal()
        )
        <= 24000
    )
    assert projected[-2:] == history[-2:]
    assert sum(len(m.content) for m in projected if isinstance(m, ToolMessage)) < 26000
    assert history[1].content == "0" * 5000


def test_model_read_timeout_is_distinct():
    assert (
        run_failure_code(httpx.ReadTimeout("provider stopped responding")) == "model_read_timeout"
    )


def test_new_graph_restores_opaque_json_from_failed_run_receipts():
    from agentos.deep_execution import graph_input

    raw = [{"filename": "src/a.py", "patch": "+first\n" + "+middle\n" * 1200 + "+last"}]
    history = [
        {
            "role": "tool",
            "id": "p",
            "name": "reader",
            "args": {"method": "get_files"},
            "text": json.dumps([{"type": "text", "text": json.dumps(raw)}]),
        }
    ]
    graph = graph_input(
        {"history": history, "checkpoint_ref": None},
        {"reader": {"server": "documents", "name": "get_page"}},
    )
    path = "/large_tool_results/p"
    assert path in graph["messages"][-1].content
    assert json.loads(graph["files"][path]["content"]) == raw
    assert json.loads(graph["files"]["/large_tool_results/raw/p"]["content"]) == raw
    assert len(graph["messages"][-1].content) < 900


@pytest.mark.parametrize(
    "wrap",
    [
        lambda text: {"body": text},
        lambda text: [{"type": "text", "text": text, "annotations": {"audience": ["assistant"]}}],
    ],
)
def test_wrapped_multiline_content_pages_the_actual_lines(wrap):
    from agentos.deep_graph import evidence_files

    source = "\n".join(
        f"L{i}: arbitrary source material, with a finding at this line." for i in range(1, 401)
    )
    path = "/large_tool_results/record"
    raw = json.dumps(wrap(source))
    files = evidence_files(path, raw)
    assert files["/large_tool_results/raw/record"] == raw
    assert files[path].splitlines()[388] == source.splitlines()[388]
    assert files[path].splitlines() == source.splitlines()


def test_clipped_read_records_real_header_after_framework_notice():
    from agentos.evidence_harness import delivered_window

    text = "[Output was truncated due to size limits.]\n@@ lines 6-37 of 100 | next offset 37 | truncated due to size @@\nbody\n@@ lines 1-100 of 100 @@"
    assert delivered_window(text) == range(6, 38)
    assert not delivered_window(
        "[Notice]\n@@ lines 3-3 of 12 | truncated mid-line | 80 of 200 chars @@\nbody"
    )
    assert not delivered_window("Error: file unavailable\n@@ lines 1-50 of 50 @@")
