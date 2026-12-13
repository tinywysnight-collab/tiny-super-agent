"""BH-13/14. Compare the locked factory and the configured graph without any provider."""

from importlib.metadata import version

import pytest
from deepagents import create_deep_agent
from deepagents.backends import StateBackend
from deepagents.middleware.summarization import SummarizationMiddleware
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from test_deep_graph import ScriptModel, config, invoke_tool

from agentos.deep_graph import build_graph


async def unexpected(*args):
    pytest.fail(f"Unauthorised external action: {args[0]}")


def candidate(model, receipts):
    async def observe(name, status, turn, call, evidence):
        receipts.append((name, status, call))

    return build_graph(
        model, "", [], {}, unexpected, InMemorySaver(), observe, native_harness=True
    )


@pytest.mark.parametrize("integrated", [False, True], ids=["factory", "candidate"])
async def test_direct_and_file_round_trip(integrated):
    for direct in (True, False):
        calls = [] if direct else [
            invoke_tool("write_file", {"file_path": "/note", "content": "4"}, "a"),
            invoke_tool("read_file", {"file_path": "/note"}, "b"),
        ]
        model = ScriptModel(responses=[*calls, AIMessage(content="4")])
        receipts = []
        graph = candidate(model, receipts) if integrated else create_deep_agent(model=model)
        result = await graph.ainvoke({"messages": [("user", "Return four")]}, config("roundtrip"))
        assert result["messages"][-1].content == "4"
        assert len(model.exposures) == len(calls) + 1
        names = model.exposures[0]
        print(version("deepagents"), "integrated", integrated, sorted(names))
        assert {"read_file", "write_file", "task"} <= names
        assert not {"execute", "read_skill"} & names
        if not direct:
            write, read = [m for m in result["messages"] if isinstance(m, ToolMessage)]
            assert write.status == read.status == "success"
            assert read.text.splitlines()[-1] == "4"
        if integrated:
            assert receipts == [
                (m.tool_calls[0]["name"], "completed", m.tool_calls[0]["id"]) for m in calls
            ]


async def test_factory_configured_summary():
    model = ScriptModel(responses=[AIMessage(content="done")])
    backend = StateBackend()
    inputs = []

    async def summarize(messages):
        inputs.append([m.text for m in messages])
        return "The bound is seven."

    summary = SummarizationMiddleware(
        model, backend=backend, trigger=("messages", 4), keep=("messages", 2),
        summarizer=summarize,
    )
    graph = create_deep_agent(model=model, backend=backend, middleware=[summary])
    history = [HumanMessage("Original limit?"), AIMessage("Seven."),
               HumanMessage("Next"), AIMessage("Ready"), HumanMessage("Confirm")]
    result = await graph.ainvoke({"messages": history}, config("summary"))
    print("Reduction inputs", inputs, "files", list(result.get("files", {})))
    assert len(inputs) == 1 and "Seven." in inputs[0] and "Confirm" not in inputs[0]
    assert result["messages"][-2].text == "Confirm"
    assert any(path.startswith("/conversation_history/") for path in result["files"])


@pytest.mark.parametrize("child", [False, True])
async def test_candidate_native_planning_is_optional_and_scoped(child):
    plan = [{"content": "Read the note", "status": "in_progress"}]
    steps = [invoke_tool("write_todos", {"todos": plan}, "plan"), AIMessage(content="done")]
    if child:
        args = {"subagent_type": "general-purpose", "description": "Prepare a plan"}
        steps = [invoke_tool("task", args, "child"), *steps, AIMessage(content="done")]
    model = ScriptModel(responses=steps)
    receipts = []
    result = await candidate(model, receipts).ainvoke(
        {"messages": [("user", "Prepare a plan")]}, config("plan")
    )
    assert all("write_todos" in names for names in model.exposures)
    assert len(model.exposures) == len(steps)
    assert result.get("todos", []) == ([] if child else plan)
    assert receipts == [("write_todos", "completed", "plan")] + (
        [("task", "completed", "child")] if child else []
    )
