import asyncio
import hashlib
import json

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from pydantic import Field
from test_worker_plugins import ARGS, FILENAME, wheel

from agentos.deep_graph import ask_user, build_graph, wire_name
from agentos.worker_plugins import WorkerPlugins

pytestmark = pytest.mark.usefixtures("demo_tools")


async def ignore_framework_receipt(*args):
    pass


class ScriptModel(BaseChatModel):
    responses: list
    exposures: list = Field(default_factory=list)

    @property
    def _llm_type(self):
        return "agentos-test"

    def bind_tools(self, tools, **kwargs):
        return self.bind(exposed={t.name for t in tools})

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.exposures.append(kwargs["exposed"])
        response = self.responses.pop(0)
        return ChatResult(generations=[ChatGeneration(message=response)])


def invoke_tool(name, args, key):
    return AIMessage(
        id=f"model-{key}",
        content="",
        tool_calls=[
            {"name": name, "args": args, "id": key},
        ],
    )


def config(thread):
    return {"configurable": {"thread_id": thread}}


@pytest.mark.parametrize("answer", ["上海", "苏州"])
async def test_question_with_suggestions_resumes_with_selected_or_custom_answer(answer):
    prompt = {"text": "你想查哪个城市？", "options": ["上海", "纽约", "伦敦"]}
    model = ScriptModel(responses=[
        invoke_tool("ask_user", prompt, "city"), AIMessage(content="收到"),
    ])

    async def execute(*args):
        raise AssertionError(args)

    graph = build_graph(model, "", [], {}, execute, InMemorySaver(), ignore_framework_receipt)
    waiting = await graph.ainvoke({"messages": [("user", "查天气")]}, config("one"))
    (question,) = waiting["__interrupt__"]
    assert question.value == prompt
    schema = convert_to_openai_tool(ask_user)["function"]["parameters"]
    assert "options" in schema["properties"] and schema["required"] == ["text"]
    resumed = await graph.ainvoke(Command(resume={question.id: answer}), config("one"))
    assert [m.content for m in resumed["messages"] if isinstance(m, ToolMessage)] == [answer]


async def test_business_receipts_follow_model_order_even_when_first_tool_is_slower():
    names = ["Shanghai", "New York"]
    model = ScriptModel(
        responses=[
            AIMessage(
                id="model-1",
                content="",
                tool_calls=[
                    {"id": city, "name": "weather", "args": {"city": city}} for city in names
                ],
            ),
            AIMessage(content="Done"),
        ]
    )
    finished = []

    async def execute(name, args, call_id, model_id):
        if call_id == "Shanghai":
            await asyncio.sleep(0.025)
        finished.append(call_id)
        return {"city": args["city"]}

    graph = build_graph(
        model, "", ["weather"], {}, execute, InMemorySaver(), ignore_framework_receipt
    )
    await graph.ainvoke({"messages": [("user", "Compare these cities")]}, config("one"))
    assert finished == names


async def test_parent_and_child_run_only_authorized_wheel(tmp_path):
    registry = WorkerPlugins(tmp_path)
    artifact = wheel()
    await registry.load(hashlib.sha256(artifact).hexdigest(), FILENAME, artifact)
    model = ScriptModel(
        responses=[
            invoke_tool(
                "task",
                {"description": "Convert time", "subagent_type": "general-purpose"},
                "delegate",
            ),
            invoke_tool("convert_timezone", ARGS, "convert"),
            AIMessage(content="Converted"),
            AIMessage(content="Done"),
        ]
    )
    receipts = []

    async def execute(name, args, call_id, model_id):
        value = await registry.call(name, args)
        receipts.append((name, args, call_id, model_id, value))
        return value

    graph = build_graph(
        model, "Convert time.", ["convert_timezone"], registry.definitions,
        execute, InMemorySaver(), ignore_framework_receipt,
    )
    await graph.ainvoke({"messages": [("user", "Delegate the conversion")]}, config("one"))
    assert receipts == [
        (
            "convert_timezone",
            ARGS,
            "convert",
            "model-convert",
            {"local_time": "2026-01-11 20:00", "timezone": "America/New_York"},
        )
    ]
    assert "task" in model.exposures[0]
    for names in model.exposures:
        assert {"convert_timezone", "read_file", "write_file", "ask_user"} <= names
        assert not {"execute", "write_todos", "github_readme", "weather"} & names

    old_model = ScriptModel(
        responses=[
            invoke_tool(
                "task",
                {"description": "Convert time", "subagent_type": "general-purpose"},
                "delegate",
            ),
            invoke_tool("convert_timezone", ARGS, "forbidden"),
            AIMessage(content="Unavailable"),
            AIMessage(content="Unavailable"),
        ]
    )
    old = build_graph(
        old_model, "Weather only", ["weather"], registry.definitions,
        execute, InMemorySaver(), ignore_framework_receipt,
    )
    await old.ainvoke({"messages": [("user", "Delegate the conversion")]}, config("old"))
    assert len(receipts) == 1
    assert all(
        "convert_timezone" not in names and "weather" in names for names in old_model.exposures
    )


async def test_collision_routes_to_wheel_with_original_name_and_arguments():
    alias = wire_name("ls")
    assert alias != "ls"
    assert alias != wire_name(alias)
    model = ScriptModel(
        responses=[
            invoke_tool(alias, {"runtime": "local"}, "wheel"),
            AIMessage(content="Done"),
        ]
    )
    receipts = []

    async def execute(name, args, call_id, model_id):
        receipts.append((name, args, call_id, model_id))
        return "wheel listing"

    plugin = {
        "description": "Package list",
        "parameters": {
            "type": "object",
            "properties": {"runtime": {"type": "string"}},
            "required": ["runtime"],
        },
    }
    graph = build_graph(
        model, "", ["ls"], {"ls": plugin}, execute, InMemorySaver(), ignore_framework_receipt
    )
    await graph.ainvoke({"messages": [("user", "Use package list")]}, config("one"))
    assert receipts == [("ls", {"runtime": "local"}, "wheel", "model-wheel")]
    assert {"ls", alias} <= model.exposures[0]


async def test_question_resume_and_virtual_files_stay_in_their_thread(tmp_path):
    host = tmp_path / "host.txt"
    host.write_text("host contents")
    model = ScriptModel(
        responses=[
            invoke_tool("ask_user", {"text": "Which city?"}, "question"),
            invoke_tool(
                "write_file", {"file_path": "/note.txt", "content": "thread-one-note"}, "write"
            ),
            AIMessage(content="Done"),
            invoke_tool("read_file", {"file_path": "/note.txt"}, "read-other"),
            invoke_tool("read_file", {"file_path": str(host)}, "read-host"),
            AIMessage(content="Done"),
            invoke_tool("read_file", {"file_path": "/note.txt"}, "read-original"),
            AIMessage(content="Done"),
        ]
    )

    async def execute(*args):
        raise AssertionError(args)

    graph = build_graph(model, "", [], {}, execute, InMemorySaver(), ignore_framework_receipt)
    waiting = await graph.ainvoke({"messages": [("user", "Weather?")]}, config("one"))
    (question,) = waiting["__interrupt__"]
    assert question.value == "Which city?"
    resumed = await graph.ainvoke(Command(resume={question.id: "Shanghai"}), config("one"))
    assert any(isinstance(m, ToolMessage) and "Shanghai" in m.content for m in resumed["messages"])
    other = await graph.ainvoke({"messages": [("user", "Read both files")]}, config("two"))
    results = [m.content for m in other["messages"] if isinstance(m, ToolMessage)]
    assert len(results) == 2
    assert not any(
        "thread-one-note" in json.dumps(x) or "host contents" in json.dumps(x) for x in results
    )
    original = await graph.ainvoke({"messages": [("user", "Read my notes")]}, config("one"))
    assert any(
        isinstance(m, ToolMessage) and "thread-one-note" in m.content
        for m in original["messages"]
        if getattr(m, "tool_call_id", "") == "read-original"
    )
