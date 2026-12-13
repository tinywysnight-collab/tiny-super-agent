"""BH-03/05/10. Keep native filesystem behavior and account for all tool outcomes."""

import asyncio
import json

from deepagents import create_deep_agent
from deepagents.backends import StateBackend
from deepagents.backends.utils import create_file_data
from deepagents.middleware import FilesystemMiddleware
from langchain.agents.middleware import AgentMiddleware
from langchain.tools import tool
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from test_deep_graph import ScriptModel, config, ignore_framework_receipt, invoke_tool

from agentos.deep_graph import build_graph


def mixed_batch():
    return AIMessage(content="", id="mixed", tool_calls=[
        {"id": "a", "name": "write_file", "args": {"file_path": "/note", "content": "first"}},
        {"id": "b", "name": "write_file", "args": {"file_path": "/note", "content": "second"}},
        {"id": "c", "name": "ls", "args": {"path": "/"}},
    ])


async def test_stock_filesystem_bypasses_later_observers_and_keeps_json_as_one_line():
    seen = []

    class Observer(AgentMiddleware):
        async def awrap_tool_call(self, request, handler):
            seen.append(request.tool_call["id"])
            return await handler(request)

    @tool
    def records() -> str:
        """Return synthetic records."""
        return json.dumps([{"body": str(n) + "x" * 190} for n in range(430)])

    graph = create_deep_agent(
        model=ScriptModel(responses=[
            mixed_batch(), invoke_tool("records", {}, "rows"), AIMessage(content="Done"),
        ]),
        tools=[records], backend=StateBackend(), middleware=[Observer()],
    )
    state = await graph.ainvoke({"messages": [("user", "Collect records.")]})
    results = {m.tool_call_id: m for m in state["messages"] if isinstance(m, ToolMessage)}
    assert results["b"].status == "error" and set(seen) == {"a", "c", "rows"}
    raw = state["files"]["/large_tool_results/rows"]["content"]
    assert len(raw.splitlines()) == 1 and len(json.loads(raw)) == 430


async def test_same_path_rejection_never_strands_next_tool():
    receipts = []

    async def receipt(name, status, turn, key, evidence):
        receipts.append((key, status))

    graph = build_graph(
        ScriptModel(responses=[mixed_batch(), AIMessage(content="Done")]),
        "", [], {}, ignore_framework_receipt, InMemorySaver(), receipt, native_harness=True,
    )
    state = await asyncio.wait_for(
        graph.ainvoke({"messages": [("user", "Write a note.")]}, config("ordered")), timeout=3
    )
    assert receipts == [("a", "completed"), ("b", "failed"), ("c", "completed")]
    assert state["files"]["/note"]["content"] == "first"


async def test_native_plain_offload_is_observed_without_reimplementing_eviction(monkeypatch):
    original = FilesystemMiddleware.awrap_tool_call
    native_results = []
    saved = []

    async def observe(self, request, handler):
        result = await original(self, request, handler)
        if request.tool_call["name"] == "records":
            native_results.append(result)
        return result

    monkeypatch.setattr(FilesystemMiddleware, "awrap_tool_call", observe)
    text = "\n".join(f"Record {n} " + "x" * 60 for n in range(500))

    async def records(*args):
        return text

    async def saved_result(*args):
        saved.append(args)

    graph = build_graph(
        ScriptModel(responses=[invoke_tool("records", {}, "source"), AIMessage(content="Done")]),
        "", ["records"], {"records": {"description": "Read", "parameters": {"type": "object"}}},
        records, InMemorySaver(), ignore_framework_receipt, native_harness=True,
        saved_result=saved_result,
    )
    state = await graph.ainvoke({"messages": [("user", "Collect.")]}, config("native"))
    (result,) = native_results
    path = "/large_tool_results/source"
    assert path in result.text and "Record 499" in result.text
    assert state["files"][path]["content"] == text
    assert saved == [("source", path, 500)]
    assert state["messages"][-2].additional_kwargs["evidence_path"] == path


async def test_private_transcript_stays_in_parent_and_reserved_paths_are_immutable():
    path = "/conversation_history/session_parent.md"
    child = invoke_tool("task", {"subagent_type": "general-purpose", "description": "Search"}, "task")
    writes = [invoke_tool("write_file", {"file_path": f"/{base}/added", "content": "invalid"}, base)
              for base in ("skills", "conversation_history", "large_tool_results")]
    outputs = []

    class Capture(ScriptModel):
        def _generate(self, messages, *args, **kwargs):
            if isinstance(messages[-1], ToolMessage):
                outputs.append(messages[-1])
            return super()._generate(messages, *args, **kwargs)

    graph = build_graph(
        Capture(responses=[
            child, invoke_tool("read_file", {"file_path": path}, "peek"),
            invoke_tool("read_file", {"file_path": "/scratch"}, "parent"), *writes,
            AIMessage(content="Done"), *writes, AIMessage(content="Combined"),
        ]),
        "", [], {}, ignore_framework_receipt, InMemorySaver(), ignore_framework_receipt,
        native_harness=True,
    )
    state = await graph.ainvoke(
        {"messages": [("user", "Delegate.")], "files": {
            path: create_file_data("private"), "/scratch": create_file_data("private notes"),
        }},
        config("private"),
    )
    (peek,) = [r for r in outputs if r.tool_call_id == "peek"]
    assert peek.status == "error" and "private" not in peek.text
    (scratch,) = [r for r in outputs if r.tool_call_id == "parent"]
    assert scratch.status == "error" and "private" not in scratch.text
    assert len([r for r in outputs if r.status == "error"]) == 8
    assert set(state["files"]) == {path, "/scratch"}


async def test_reused_call_id_keeps_distinct_result_handles():
    saved = []
    bodies = iter(["first\n" * 5000, "second\n" * 5000])

    async def records(*args):
        return next(bodies)

    async def saved_result(call, path, lines):
        saved.append(path)

    initial = invoke_tool("records", {}, "reused")
    again = initial.model_copy(update={"id": "another-turn"})
    graph = build_graph(
        ScriptModel(responses=[initial, again, AIMessage(content="Done")]),
        "", ["records"], {"records": {"description": "Read", "parameters": {"type": "object"}}},
        records, InMemorySaver(), ignore_framework_receipt, native_harness=True,
        saved_result=saved_result,
    )
    state = await graph.ainvoke({"messages": [("user", "Collect.")]}, config("reused"))
    assert len(set(saved)) == 2
    assert [state["files"][p]["content"].splitlines()[0] for p in saved] == ["first", "second"]
    assert [m.additional_kwargs["evidence_path"] for m in state["messages"]
            if isinstance(m, ToolMessage)] == saved


async def test_stock_file_limit_couples_initial_eviction_to_readback_width():
    """A tighter native limit saves the payload but clips a requested 180-line window."""
    text = "\n".join(f"Record {n:03} " + "x" * 60 for n in range(200))

    @tool
    def records() -> str:
        """Return a medium-sized source."""
        return text

    async def probe(token_limit):
        backend = StateBackend()
        model = ScriptModel(responses=[
            invoke_tool("records", {}, "source"),
            invoke_tool("read_file", {"file_path": "/note", "offset": 0, "limit": 180}, "read"),
            AIMessage(content="Done"),
        ])
        graph = create_deep_agent(
            model=model, tools=[records], backend=backend,
            middleware=[FilesystemMiddleware(
                backend=backend, tool_token_limit_before_evict=token_limit,
            )],
        )
        state = await graph.ainvoke({
            "messages": [("user", "Check the source.")], "files": {"/note": create_file_data(text)},
        })
        return [m.text for m in state["messages"] if isinstance(m, ToolMessage)]

    initial, page = await probe(6000)
    assert initial == text and "Record 179" in page
    initial, page = await probe(1500)
    assert "/large_tool_results/source" in initial and "Record 179" not in page
