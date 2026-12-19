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
        assert {"convert_timezone", "read_file", "write_file", "write_todos", "ask_user"} <= names
        assert not {"execute", "read_skill", "github_readme", "weather"} & names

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


async def test_lazy_mcp_disclosure_survives_summarization_compaction():
    from langchain_core.messages import HumanMessage

    from agentos.skill_backend import operation_slug

    mcp_plugins = {
        f"mcp_item_{i}": {
            "server": "srv_large",
            "server_name": "Large",
            "label": f"Large · op_{i}",
            "description": f"Execute remote operation {i}",
            "read_only": True,
            "parameters": {
                "type": "object",
                "properties": {"item_id": {"type": "string"}},
                "required": ["item_id"],
            },
        }
        for i in range(10)
    }
    target_tool = "mcp_item_3"
    slug = operation_slug(target_tool)
    calls = []

    async def execute(name, args, call_id, model_id):
        calls.append((name, args))
        return {"ok": args["item_id"], "pad": "x" * 10_000}

    class CompactModel(ScriptModel):
        profile: dict = Field(default_factory=lambda: {"max_input_tokens": 8_000})
        seen_summaries: list = Field(default_factory=list)

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            if "exposed" not in kwargs:
                # SummarizationMiddleware internal summary call (no tools bound).
                return ChatResult(
                    generations=[ChatGeneration(message=AIMessage(content="Compacted summary."))]
                )
            self.seen_summaries.append(
                any(m.additional_kwargs.get("lc_source") == "summarization" for m in messages)
            )
            return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)

    model = CompactModel(
        responses=[
            invoke_tool(
                "read_file",
                {"file_path": f"/mcp-tools/main/{slug}/SKILL.md"},
                "unlock-3",
            ),
            invoke_tool(target_tool, {"item_id": "first"}, "call-1"),
            invoke_tool(target_tool, {"item_id": "second"}, "call-2"),
            invoke_tool(target_tool, {"item_id": "after-summary"}, "call-3"),
            AIMessage(content="Completed with lazy MCP tool"),
        ]
    )
    graph = build_graph(
        model,
        "Use MCP tools lazily.",
        list(mcp_plugins),
        mcp_plugins,
        execute,
        InMemorySaver(),
        ignore_framework_receipt,
    )
    res = await graph.ainvoke(
        {"messages": [HumanMessage(content="Run item 3 twice " + "context " * 120)]},
        config("lazy-mcp"),
    )
    assert res["messages"][-1].content == "Completed with lazy MCP tool"
    # Turn 1 exposes 0 of the 10 MCP tools eagerly.
    assert not (set(mcp_plugins) & model.exposures[0])
    # Turns 2..4 expose ONLY mcp_item_3 (even after SummarizationMiddleware compacts history!).
    for exposed in model.exposures[1:]:
        assert set(mcp_plugins) & exposed == {target_tool}
    assert any(model.seen_summaries), "Expected SummarizationMiddleware to compact earlier turns"
    assert [c[0] for c in calls] == [target_tool, target_tool, target_tool]


async def test_budget_notice_appends_to_ephemeral_tail_only_preserving_prefix():
    from langchain_core.messages import HumanMessage

    from agentos.deep_model import RunBudget

    seen_requests = []

    class RecordingModel(ScriptModel):
        profile: dict = Field(default_factory=lambda: {"max_input_tokens": 32_000})

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            seen_requests.append([(type(m).__name__, m.content) for m in messages])
            return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)

    budget = RunBudget(max_input_tokens=100_000, max_model_calls=4, max_run_seconds=300)
    model = RecordingModel(
        responses=[
            invoke_tool("write_file", {"file_path": "/draft.txt", "content": "hello"}, "w1"),
            AIMessage(content="All set"),
        ]
    )
    saver = InMemorySaver()
    graph = build_graph(
        model,
        "Keep prefix stable.",
        [],
        {},
        lambda *a: None,
        saver,
        ignore_framework_receipt,
        budget=budget,
    )
    out = await graph.ainvoke(
        {"messages": [HumanMessage(content="Prepare draft")]},
        config("budget-tail"),
    )
    assert len(seen_requests) == 2
    # Turn 1: SystemMessage untouched; tail HumanMessage gets budget + context window cue.
    sys_1, user_1 = seen_requests[0][0][1], seen_requests[0][-1][1]
    assert "[Remaining budget:" not in str(sys_1)
    assert "[Remaining budget: 4 model calls |" in str(user_1)
    assert "context window tokens available |" in str(user_1)
    assert "Budget or context space is running low" in str(user_1)
    # Turn 2: SystemMessage AND earlier HumanMessage in messages[:-1] have NO dynamic budget text!
    for _, earlier_content in seen_requests[1][:-1]:
        assert "[Remaining budget:" not in str(earlier_content)
    assert "[Remaining budget:" in str(seen_requests[1][-1][1])
    # Persisted checkpoint messages contain zero dynamic budget strings.
    for msg in out["messages"]:
        assert "[Remaining budget:" not in str(msg.content)


async def test_eight_mcp_tools_bind_directly_without_deferred_index_when_read_file_off():
    mcp_plugins = {
        f"mcp_op_{i}": {
            "id": f"mcp_op_{i}",
            "server": "srv-1",
            "server_name": "Demo MCP",
            "name": f"op_{i}",
            "label": f"Demo MCP · op_{i}",
            "description": f"Operation {i}",
            "parameters": {"type": "object", "properties": {"x": {"type": "string"}}},
            "read_only": True,
        }
        for i in range(8)
    }
    dispatched = []

    async def call_mcp(name, args, call_id, model_id):
        dispatched.append((name, args))
        return "X" * 20_000

    model = ScriptModel(
        responses=[
            invoke_tool("ls", {"path": "/"}, "ls-root"),
            invoke_tool("mcp_op_7", {"x": "direct"}, "call-direct"),
            AIMessage(content="Direct MCP succeeded without read_file"),
        ]
    )
    graph = build_graph(
        model,
        "No read_file.",
        list(mcp_plugins),
        mcp_plugins,
        call_mcp,
        InMemorySaver(),
        ignore_framework_receipt,
        system_tools=["ls"],
    )
    res = await graph.ainvoke({"messages": [("user", "Call op_7")]}, config("direct-mcp"))
    # All 8 MCP tools bound directly on Turn 1; read_file, task and write_todos excluded!
    assert set(mcp_plugins) <= model.exposures[0]
    assert "read_file" not in model.exposures[0]
    assert "task" not in model.exposures[0]
    assert "write_todos" not in model.exposures[0]
    assert dispatched == [("mcp_op_7", {"x": "direct"})]
    tool_msgs = {m.tool_call_id: m for m in res["messages"] if isinstance(m, ToolMessage)}
    assert "/mcp-tools" not in str(tool_msgs["ls-root"].content)
    # Offloaded large tool result preview must NOT suggest disabled read_file or grep, nor leak raw content
    preview_text = str(tool_msgs["call-direct"].content)
    assert "read_file" not in preview_text
    assert "grep" not in preview_text
    assert "XXXXX" not in preview_text

