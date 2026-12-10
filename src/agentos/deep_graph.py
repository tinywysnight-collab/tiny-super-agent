"""Build the Deep Agents graph for one authorized execution version."""

import hashlib
import json
import re
from collections.abc import Awaitable, Callable
from typing import Any

from deepagents import create_deep_agent
from deepagents.backends import StateBackend
from deepagents.backends.protocol import BackendProtocol
from deepagents.backends.utils import sanitize_tool_call_id
from deepagents.middleware import FilesystemMiddleware
from deepagents.middleware.filesystem import FsToolName
from deepagents.middleware.patch_tool_calls import PatchToolCallsMiddleware
from langchain.agents.middleware import AgentMiddleware, AgentState, ModelRequest, ModelResponse
from langchain.tools import ToolRuntime
from langchain.tools.tool_node import ToolCallRequest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolCall, ToolMessage
from langchain_core.tools import StructuredTool, tool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.errors import GraphBubbleUp
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt

from .delegation_graph import WorkspaceDelegation
from .store import Row

BusinessCall = Callable[[str, Row, str, str], Awaitable[object]]
FrameworkReceipt = Callable[[str, str, str, str, Row], Awaitable[None]]
SavedResult = Callable[[str, str, int], Awaitable[None]]
_FILE_TOOLS: list[FsToolName] = [
    "ls", "read_file", "write_file", "edit_file", "delete", "glob", "grep"
]
_FRAMEWORK_TOOLS = {*_FILE_TOOLS, "task", "track_pull_request"}
_RESERVED = {
    *_FRAMEWORK_TOOLS,
    "read_skill",
    "execute",
    "write_todos",
    "ask_user",
    "delegate_to_agents",
}


class ConversationMiddleware(PatchToolCallsMiddleware):
    @property
    def name(self) -> str:
        # Install in the existing conversation-history slot on both parent and child.
        return "PatchToolCallsMiddleware"

    def __init__(self, supplements: tuple[HumanMessage, ...]):
        self.supplements = supplements

    async def abefore_model(self, state: AgentState[Any], runtime: Runtime[Any]) -> Row | None:
        # Wait for the interrupted tool batch to finish so every provider tool call
        # stays adjacent to its results. The checkpoint keeps the user messages.
        if self.supplements and isinstance(state["messages"][-1], ToolMessage):
            seen = {msg.id for msg in state["messages"]}
            return {"messages": [msg for msg in self.supplements if msg.id not in seen]}
        return None


class ForwardedQuestions(AgentMiddleware[Any, Any, Any]):
    """Present questions already requested by the parent before invoking the child model."""

    def __init__(self, questions: list[ToolCall]) -> None:
        self.questions = questions

    async def awrap_model_call(
        self, request: ModelRequest[Any], handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> AIMessage | ModelResponse[Any]:
        if self.questions:
            questions, self.questions = self.questions, []
            return AIMessage(content="", tool_calls=questions)
        return await handler(request)


class MeteredFilesystemMiddleware(FilesystemMiddleware[Any, Any]):
    # Deep Agents shares this default slot (matched by name) with its delegated agent.
    @property
    def name(self) -> str:
        return "FilesystemMiddleware"

    def __init__(self, backend: StateBackend, receipt: FrameworkReceipt, saved: SavedResult | None) -> None:
        super().__init__(backend=backend, tools=_FILE_TOOLS)
        self.receipt = receipt
        self.saved = saved

    async def _aprocess_large_message(
        self, message: ToolMessage, resolved_backend: BackendProtocol,
    ) -> tuple[ToolMessage, bool]:
        preview, saved = await super()._aprocess_large_message(message, resolved_backend)
        if saved and isinstance(message.content, str):
            path = f"{self._large_tool_results_prefix}/{sanitize_tool_call_id(message.tool_call_id)}"
            if self.saved:
                await self.saved(message.tool_call_id, path, message.content.count("\n") + 1)
            if isinstance(preview.content, str):
                preview.content = (
                    "Search the saved result with grep or read a page with read_file "
                    "before fetching the same data again.\n" + preview.content
                )
        return preview, saved

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        name = request.tool_call["name"]
        if name not in _FRAMEWORK_TOOLS:
            return await super().awrap_tool_call(request, handler)
        message = request.state["messages"][-1]
        call_id = request.tool_call["id"]
        if not isinstance(message, AIMessage) or not message.id or not call_id:
            raise ValueError("invalid_tool_call")
        args = request.tool_call["args"]
        evidence: Row = {}
        path = args.get("file_path" if name == "read_file" else "path")
        if (
            name in {"read_file", "grep"}
            and isinstance(path, str)
            and path.startswith(self._large_tool_results_prefix + "/")
        ):
            evidence = {"path": path}
            if name == "read_file":
                evidence.update({
                    key: args[key] for key in ("offset", "limit") if isinstance(args.get(key), int)
                })
        try:
            result = await super().awrap_tool_call(request, handler)
        except GraphBubbleUp:
            # A child asking for input suspends the parent delegation until resume.
            raise
        except Exception:
            await self.receipt(name, "failed", message.id, call_id, evidence)
            raise
        # Successful delegations return a state update. A refused delegation returns
        # a tool message, even when the underlying framework labels it a success.
        failed = isinstance(result, ToolMessage) and (result.status == "error" or name == "task")
        await self.receipt(name, "failed" if failed else "completed", message.id, call_id, evidence)
        return result


def wire_name(name: str) -> str:
    """Keep provider-compatible business names distinct from framework capabilities."""
    if (
        name in _RESERVED
        or name.startswith("agentos_wheel_")
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name)
    ):
        return "agentos_wheel_" + hashlib.sha256(name.encode()).hexdigest()[:48]
    return name


@tool
def ask_user(text: str, options: list[str] | None = None) -> str:
    """Ask a question and wait for the user's answer.

    Supply the question in text. When specific choices help, put their labels in
    options in display order. The user can select a label or type a different answer.
    """
    return str(interrupt({"text": text, "options": options} if options else text))


def _business_tool(name: str, definition: Row, call: BusinessCall) -> StructuredTool:
    # Framework arguments are injected by the tool node. The original AI message
    # retains all wheel arguments, including a user-defined parameter named runtime.
    async def invoke(runtime: ToolRuntime[Any, Row], **kwargs: Any) -> str:
        message = runtime.state["messages"][-1]
        if not isinstance(message, AIMessage) or not message.id or not runtime.tool_call_id:
            raise ValueError("invalid_tool_call")
        request = next(c for c in message.tool_calls if c["id"] == runtime.tool_call_id)
        value = await call(name, request["args"], runtime.tool_call_id, message.id)
        if isinstance(value, str):
            return value
        if "server" in definition and isinstance(value, list) and value and all(
            isinstance(block, dict) and block.keys() == {"type", "text"}
            and block["type"] == "text" and isinstance(block["text"], str) for block in value
        ):
            return "\n".join(block["text"] for block in value)
        return json.dumps(value, ensure_ascii=False)

    return StructuredTool.from_function(
        coroutine=invoke,
        name=wire_name(name),
        description=definition["description"],
        args_schema=definition["parameters"],
    )


def build_graph(
    model: BaseChatModel,
    instructions: str,
    enabled: list[str],
    plugins: dict[str, Row],
    call: BusinessCall,
    checkpointer: BaseCheckpointSaver[Any],
    framework_receipt: FrameworkReceipt,
    conversation: ConversationMiddleware | None = None,
    delegation: WorkspaceDelegation | None = None,
    forwarded_questions: list[ToolCall] | None = None,
    track_pr: Callable[..., Awaitable[Row]] | None = None,
    saved_result: SavedResult | None = None,
    skill_reader: Callable[[str, str, str, str], Awaitable[str]] | None = None,
) -> CompiledStateGraph[Any, Any, Any, Any]:
    from .runtime import TOOL_PARAMS

    @tool
    async def track_pull_request(
        pr_url: str | None = None, interval_minutes: int | None = None,
    ) -> str:
        """Start or update ongoing GitHub PR tracking when explicitly requested by the user.

        For a new subscription supply the full GitHub pull request URL. For an interval
        change in a thread tracking one PR, omit its URL. Supply a positive interval in
        minutes only if the user specified it. Otherwise omit it to keep the current
        schedule (one minute for new tracking). For a one-time read use a read tool.
        A pause in the result means no polling until the user connects a Sync account.
        """
        if track_pr is None:
            raise ValueError("tracking_unavailable")
        return json.dumps(await track_pr(pr_url=pr_url, interval_minutes=interval_minutes))

    tools = [ask_user, track_pull_request]
    if skill_reader is not None:
        reader = skill_reader

        @tool
        async def read_skill(name: str, runtime: ToolRuntime[Any, Row], path: str = "SKILL.md") -> str:
            """Read a selected skill's instructions or one of its packaged reference files."""
            message = runtime.state["messages"][-1]
            if not isinstance(message, AIMessage) or not message.id or not runtime.tool_call_id:
                raise ValueError("invalid_tool_call")
            return await reader(name, path, message.id, runtime.tool_call_id)

        tools.append(read_skill)
    for name in enabled:
        if name in plugins:
            definition = plugins[name]
        else:
            arg, description = TOOL_PARAMS[name]
            definition = {
                "description": description,
                "parameters": {
                    "type": "object",
                    "properties": {arg: {"type": "string"}},
                    "required": [arg],
                },
            }
        tools.append(_business_tool(name, definition, call))

    backend = StateBackend()
    middleware: list[AgentMiddleware[Any, Any, Any]] = [
        MeteredFilesystemMiddleware(backend, framework_receipt, saved_result),
        conversation or ConversationMiddleware(()),
    ]
    if delegation is not None:
        middleware.append(delegation)
    if forwarded_questions:
        middleware.append(ForwardedQuestions(forwarded_questions))
    return create_deep_agent(
        model=model,
        system_prompt=instructions,
        tools=tools,
        checkpointer=checkpointer,
        backend=backend,
        middleware=middleware,
    ).with_config(max_concurrency=1)  # Commit each batch's receipts in model-declared order.
