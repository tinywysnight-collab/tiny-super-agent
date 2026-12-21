"""Build the stock Deep Agents graph for one authorized execution version."""

import asyncio
import json
import posixpath
import re
import time
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Annotated, Any, NotRequired

from deepagents import create_deep_agent
from deepagents.backends import CompositeBackend, StateBackend
from deepagents.backends.protocol import BackendProtocol
from deepagents.backends.utils import create_file_data, sanitize_tool_call_id
from deepagents.middleware import FilesystemMiddleware
from deepagents.middleware.filesystem import FilesystemPermission, FilesystemState, FsToolName
from deepagents.middleware.patch_tool_calls import PatchToolCallsMiddleware
from deepagents.middleware.rubric import (
    GRADER_SYSTEM_PROMPT,
    RubricEvaluation,
    RubricMiddleware,
    RubricState,
)
from deepagents.middleware.skills import SkillsMiddleware, disclosed_skill_tool_names
from deepagents.middleware.subagents import GENERAL_PURPOSE_SUBAGENT, SubAgent
from deepagents.middleware.summarization import create_summarization_middleware
from langchain.agents.middleware import (
    AgentMiddleware,
    AgentState,
    ExtendedModelResponse,
    ModelRequest,
    ModelResponse,
    TodoListMiddleware,
    hook_config,
)
from langchain.agents.middleware.types import PrivateStateAttr
from langchain.tools import ToolRuntime
from langchain.tools.tool_node import ToolCallRequest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import BaseTool, StructuredTool, tool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.errors import GraphBubbleUp
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt

from .apply_patch_tool import ScopeFileCoordinator
from .context_tools import AgentOSCompactMiddleware, bind_parent_task_call
from .deep_model import BusinessToolError, FatalRunError, MeteredChatModel, RunBudget, wire_tokens
from .general_tools import (
    MAIN_ONLY_SYSTEM_TOOLS,
    MCP_RESOURCE_GRANT_PREFIX,
    MCP_RESOURCE_TOOL_NAMES,
    READ_ONLY_SYSTEM_TOOLS,
    RESERVED_MODEL_NAMES,
    SYSTEM_TOOL_DEFINITIONS,
    SYSTEM_TOOL_NAMES,
    effective_scope_system_tools,
    external_wire_name,
    sanitize_tool_diagnostic_args,
    sanitize_tool_diagnostic_result,
)
from .model_connections import DEFAULT_CONTEXT_WINDOW
from .pending_writes import RecoverableToolError
from .shared_store import shared_tool_call_context
from .skill_backend import OperationIndex, operation_slug
from .store import Row, Store
from .telemetry import (
    RunTelemetry,
    SpanContext,
    bind_span_context,
    current_span_context,
    extract_virtual_fs_attributes,
    new_span_id,
)
from .thread_files import MEDIA_MARKER_KEY
from .watchdog import (
    InFlightSlowCallMonitor,
    OperationFact,
    TurnFact,
    build_child_early_return_text,
    build_scope_unavailable_response,
    build_watchdog_interrupt_payload,
    build_watchdog_prompt_notice,
    check_virtual_path_availability,
    reconcile_checkpoint_pending_decision,
    resolve_effective_mode,
)

LAZY_MCP_THRESHOLD = 8
TOOL_RESULT_EVICT_TOKENS = 4000
_GRADER_FS_HINT = (
    "\n\nFull untruncated evidence is mounted in your read-only virtual filesystem: "
    "`/final_answer.md` (the complete latest candidate reply), `/tool_receipts/index.json` "
    "and `/tool_receipts/<seq>_<tool>.json` (all recorded business tool receipts, including "
    "early turns older than 30 messages and specialist subagent calls), plus any saved "
    "`/large_tool_results/` or `/conversation_history/` files. Use `read_file`, `grep`, `ls`, "
    "or `glob` whenever `<transcript>` is truncated."
)
BusinessCall = Callable[[str, Row, str, str], Awaitable[object]]
FrameworkReceipt = Callable[[str, str, str, str, Row], Awaitable[None]]
SavedResult = Callable[[str, str, int], Awaitable[None]]
_FILE_TOOLS: list[FsToolName] = [
    "ls",
    "read_file",
    "write_file",
    "edit_file",
    "delete",
    "glob",
    "grep",
]
MAX_VIRTUAL_FILE_BYTES = 5 * 1024 * 1024
_FRAMEWORK_TOOLS = {*_FILE_TOOLS, "task", "write_todos"}
_RESERVED = set(RESERVED_MODEL_NAMES)


@dataclass(frozen=True)
class SpecialistDefinition:
    agent_id: str
    subagent_name: str
    display_name: str
    description: str
    instructions: str
    model: BaseChatModel
    enabled: list[str]
    call: BusinessCall
    skill_mount: BackendProtocol | None = None
    watchdog_mode: str = "inherit"
    system_tools: tuple[str, ...] = SYSTEM_TOOL_NAMES
    system_tools_raw: tuple[str, ...] | None = SYSTEM_TOOL_NAMES
    extra_base_tools: tuple[BaseTool, ...] = ()
    file_coordinator: ScopeFileCoordinator | None = None
    compact_context: tuple[Store, Row] | None = None


def specialist_subagent_names(candidates: list[Row]) -> dict[str, str]:
    pinned: dict[str, str] = {}
    used: set[str] = set()
    for c in candidates:
        existing = c.get("subagent_name")
        if isinstance(existing, str) and existing.strip():
            pinned[str(c["id"])] = existing
            used.add(existing)
    unpinned = [c for c in candidates if str(c["id"]) not in pinned]
    raw_slugs = {
        str(c["id"]): (
            re.sub(r"[^a-z0-9]+", "-", str(c["name"]).lower()).strip("-") or "specialist"
        )
        for c in unpinned
    }
    counts: dict[str, int] = {}
    for slug in raw_slugs.values():
        counts[slug] = counts.get(slug, 0) + 1
    names: dict[str, str] = dict(pinned)
    for cid, slug in raw_slugs.items():
        if slug == "general-purpose" or counts[slug] > 1 or slug in used:
            suffix = re.sub(r"[^a-z0-9]+", "", cid.lower())[:6] or "sub"
            names[cid] = f"{slug}-{suffix}"
        else:
            names[cid] = slug
        used.add(names[cid])
    return names


class ConversationMiddleware(PatchToolCallsMiddleware):
    @property
    def name(self) -> str:
        return "PatchToolCallsMiddleware"

    def __init__(self, supplements: tuple[HumanMessage, ...]) -> None:
        self.supplements = supplements
        self.poll_live_supplements: Callable[[], Awaitable[list[HumanMessage]]] | None = None

    async def abefore_model(self, state: AgentState[Any], runtime: Runtime[Any]) -> Row | None:
        if state["messages"] and isinstance(state["messages"][-1], ToolMessage):
            seen = {msg.id for msg in state["messages"]}
            to_deliver = [msg for msg in self.supplements if msg.id not in seen]
            if self.poll_live_supplements is not None:
                already = seen | {msg.id for msg in to_deliver}
                live_msgs = await self.poll_live_supplements()
                to_deliver.extend(m for m in live_msgs if m.id not in already)
            if to_deliver:
                return {"messages": to_deliver}
        return None


class _ChildConversationMiddleware(PatchToolCallsMiddleware):
    """Deliver static resumed supplements to child scopes without polling main-only live supplements."""

    @property
    def name(self) -> str:
        return "PatchToolCallsMiddleware"

    def __init__(self, supplements: tuple[HumanMessage, ...]) -> None:
        self.supplements = supplements

    async def abefore_model(self, state: AgentState[Any], runtime: Runtime[Any]) -> Row | None:
        if state["messages"] and isinstance(state["messages"][-1], ToolMessage):
            seen = {msg.id for msg in state["messages"]}
            to_deliver = [msg for msg in self.supplements if msg.id not in seen]
            if to_deliver:
                return {"messages": to_deliver}
        return None


class OperationDiscovery(SkillsMiddleware[Any]):
    """Keep disclosed MCP tools bound even after SummarizationMiddleware compacts turns."""

    def __init__(
        self,
        *,
        backend: BackendProtocol,
        sources: list[str | tuple[str, str]],
        tools: list[BaseTool],
        deferred_paths: dict[str, str] | None = None,
    ) -> None:
        super().__init__(backend=backend, sources=sources, tools=tools)
        self._deferred_paths = deferred_paths or {}

    @property
    def name(self) -> str:
        return "SkillsMiddleware"

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        if request.tool is None:
            name = request.tool_call["name"]
            if name in self._deferred_paths and name not in disclosed_skill_tool_names(request.state):
                return ToolMessage(
                    content=json.dumps(
                        {
                            "error": "tool_not_enabled",
                            "message": (
                                f"Tool '{name}' is authorized but not unlocked yet. "
                                f"Read '{self._deferred_paths[name]}' with read_file first, "
                                "then call this tool on the next turn."
                            ),
                        },
                        ensure_ascii=False,
                    ),
                    tool_call_id=request.tool_call["id"],
                    name=name,
                    status="error",
                )
        return await super().awrap_tool_call(request, handler)

    async def awrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any] | ExtendedModelResponse[Any]:
        if not any(
            m.additional_kwargs.get("lc_source") == "summarization" for m in request.messages
        ):
            return await super().awrap_model_call(request, handler)

        async def send(view: ModelRequest[Any]) -> ModelResponse[Any]:
            return await handler(view.override(messages=request.messages))

        transcript = list(request.state["messages"])
        turn = 0
        for index, msg in enumerate(transcript):
            if isinstance(msg, AIMessage) and msg.tool_calls:
                turn = index
                calls = [
                    {**call, "id": f"{turn}:{call['id']}"} if call["id"] else call
                    for call in msg.tool_calls
                ]
                transcript[index] = msg.model_copy(update={"tool_calls": calls})
            elif isinstance(msg, ToolMessage):
                transcript[index] = msg.model_copy(
                    update={"tool_call_id": f"{turn}:{msg.tool_call_id}"}
                )
        return await super().awrap_model_call(request.override(messages=transcript), send)


class WatchdogState(AgentState[Any]):
    watchdog_pending: NotRequired[Annotated[dict[str, Any] | None, PrivateStateAttr]]


class WatchdogDecideMiddleware(AgentMiddleware[WatchdogState, Any, Any]):
    """Pre-model node 1 (`watchdog_decide`): reduce settled tool batch and commit private `watchdog_pending`."""

    state_schema = WatchdogState

    def __init__(
        self,
        telemetry: RunTelemetry,
        *,
        stage: str,
        suggested_alternatives: Sequence[str] = (),
    ) -> None:
        self.telemetry = telemetry
        self.stage = stage
        self.suggested_alternatives: tuple[str, ...] = tuple(suggested_alternatives)
        self._turn_counts: dict[str, int] = {}

    async def abefore_model(
        self,
        state: WatchdogState,
        runtime: Runtime[Any],
    ) -> dict[str, Any] | None:
        if self.telemetry.watchdog is None or self.stage == "grader":
            return None
        messages = state.get("messages", ())
        if not messages:
            return None

        # Walk back past any trailing in-flight live supplements (`input-*`) and ToolMessages to locate the owning AIMessage
        tool_msgs_by_id: dict[str, ToolMessage] = {}
        owning_ai: AIMessage | None = None
        for idx in range(len(messages) - 1, -1, -1):
            msg = messages[idx]
            if (
                not tool_msgs_by_id
                and isinstance(msg, HumanMessage)
                and isinstance(msg.id, str)
                and msg.id.startswith("input-")
            ):
                continue
            if isinstance(msg, ToolMessage):
                if msg.tool_call_id:
                    tool_msgs_by_id[str(msg.tool_call_id)] = msg
            elif isinstance(msg, AIMessage):
                if not tool_msgs_by_id:
                    return None
                owning_ai = msg
                break
            else:
                return None

        if owning_ai is None or not owning_ai.tool_calls:
            return None
        declared_ids = [str(tc["id"]) for tc in owning_ai.tool_calls if tc.get("id")]
        if any(cid not in tool_msgs_by_id for cid in declared_ids):
            # Partially settled tool batch -> defer supervision until all tools settle
            return None

        ctx = current_span_context()
        inv_id = ctx.span_id if ctx is not None else self.telemetry.root_span_id
        inv_wd = self.telemetry.get_active_invocation(
            invocation_id=inv_id,
            stage=self.stage,
            is_child=self.stage.startswith("sub:"),
            suggested_alternatives=self.suggested_alternatives,
        )
        if inv_wd is None:
            return None
        if owning_ai.id and inv_wd.last_reduced_msg_id == owning_ai.id:
            return None
        if owning_ai.id:
            inv_wd.last_reduced_msg_id = owning_ai.id

        recorded_ops = self.telemetry.get_settled_ops(owning_ai.id) if owning_ai.id else []
        ops_out: list[OperationFact] = list(recorded_ops)
        if len(ops_out) < len(owning_ai.tool_calls):
            recorded_span_count = len(ops_out)
            if recorded_span_count == 0:
                for tc in owning_ai.tool_calls:
                    cid = str(tc.get("id") or "")
                    tm = tool_msgs_by_id.get(cid)
                    if tm is None:
                        continue
                    t_name = str(tc.get("name") or tm.name or "tool")
                    t_args = tc.get("args") if isinstance(tc.get("args"), Mapping) else {}
                    t_err: str | None = None
                    if tm.status == "error":
                        t_err = "tool_error"
                        try:
                            parsed = json.loads(str(tm.content))
                            if isinstance(parsed, dict) and parsed.get("error"):
                                t_err = str(parsed["error"])
                        except ValueError:
                            pass
                    ops_out.append(
                        OperationFact(
                            tool_name=t_name,
                            args=t_args,
                            status="error" if tm.status == "error" else "ok",
                            error_class=t_err,
                            result=str(tm.content),
                            is_todo=(t_name == "write_todos"),
                            is_delegation=(t_name == "task"),
                            is_file_mutation=(t_name in {"write_file", "edit_file", "delete"}),
                        )
                    )

        tf_meta = self.telemetry.get_turn_fact(owning_ai.id)
        chat_span_id = str(tf_meta["chat_span_id"]) if tf_meta and tf_meta.get("chat_span_id") else ""
        in_tokens: int | None = (
            int(tf_meta["input_tokens"])
            if tf_meta and isinstance(tf_meta.get("input_tokens"), int)
            else (
                int(owning_ai.usage_metadata["input_tokens"])
                if owning_ai.usage_metadata and isinstance(owning_ai.usage_metadata.get("input_tokens"), int)
                else None
            )
        )
        t_idx = self._turn_counts.get(inv_id, 0) + 1
        self._turn_counts[inv_id] = t_idx

        dec = inv_wd.evaluate_settled_turn(
            TurnFact(
                turn_index=t_idx,
                chat_span_id=chat_span_id,
                input_tokens=in_tokens,
                operations=tuple(ops_out),
            )
        )
        if dec is None:
            return None

        if dec.disposition == "observed":
            self.telemetry.watchdog.record_observation(
                decision_id=dec.decision_id,
                reason=dec.primary_reason,
                stage=self.stage,
            )
            await self.telemetry.emit_watchdog_event(
                parent_span_id=inv_id,
                stage=self.stage,
                reason=dec.primary_reason,
                disposition="observed",
                decision_id=dec.decision_id,
                episode_id=dec.episode_id,
                effective_mode=dec.effective_mode,
                proposed_action=dec.proposed_action,
                reasons=dec.reasons,
                observed_value=dec.observed_value,
                threshold=dec.threshold,
                turn_index=dec.turn_index,
                evidence_span_ids=dec.evidence_span_ids,
            )
            return None

        if dec.disposition == "outcome":
            self.telemetry.watchdog.record_outcome(
                decision_id=dec.decision_id,
                outcome=dec.outcome or "recovered",
            )
            await self.telemetry.emit_watchdog_event(
                parent_span_id=inv_id,
                stage=self.stage,
                reason=dec.primary_reason,
                disposition="outcome",
                decision_id=dec.decision_id,
                episode_id=dec.episode_id,
                effective_mode=dec.effective_mode,
                outcome=dec.outcome,
                reasons=dec.reasons,
                observed_value=dec.observed_value,
                threshold=dec.threshold,
                turn_index=dec.turn_index,
                evidence_span_ids=dec.evidence_span_ids,
            )
            return {"watchdog_pending": None}

        if dec.disposition == "pending_action":
            return {"watchdog_pending": dec.to_pending_state()}
        return None


class WatchdogActMiddleware(AgentMiddleware[WatchdogState, Any, Any]):
    """Pre-model node 2 (`watchdog_act`): enforce budget/lease/write precedence, then stage notice, return child, or pause."""

    state_schema = WatchdogState

    def __init__(
        self,
        telemetry: RunTelemetry,
        *,
        stage: str,
        budget: RunBudget | None = None,
        is_child: bool = False,
        is_rerun: bool = False,
        supplements: tuple[HumanMessage, ...] = (),
        suggested_alternatives: Sequence[str] = (),
    ) -> None:
        self.telemetry = telemetry
        self.stage = stage
        self.budget = budget
        self.is_child = is_child
        self._is_rerun = is_rerun
        self._rerun_reconciled = False
        self.supplements = supplements
        self.suggested_alternatives: tuple[str, ...] = tuple(suggested_alternatives)

    def _check_pending_writes_state(self) -> str | None:
        with self.telemetry.store.connection() as db:
            row = db.execute(
                """SELECT state FROM pending_tool_writes
                   WHERE task = %s AND state IN ('uncertain', 'pending')
                   ORDER BY CASE WHEN state = 'uncertain' THEN 0 ELSE 1 END
                   LIMIT 1""",
                (self.telemetry.run["task"],),
            ).fetchone()
            return str(row["state"]) if row is not None else None

    @hook_config(can_jump_to=["end"])
    async def abefore_model(
        self,
        state: WatchdogState,
        runtime: Runtime[Any],
    ) -> dict[str, Any] | None:
        is_first_rerun = self._is_rerun and not self._rerun_reconciled
        self._rerun_reconciled = True
        raw_pending = state.get("watchdog_pending")
        if raw_pending is None and not is_first_rerun:
            return None

        # Check lease, hard budgets, and uncertain writes BEFORE consuming `watchdog_pending`!
        if raw_pending is not None:
            if not await asyncio.to_thread(self.telemetry.store.renew, self.telemetry.run):
                raise BusinessToolError("superseded")
            if self.budget is not None:
                if time.monotonic() >= self.budget.deadline:
                    raise BusinessToolError("run_deadline")
                if self.budget.calls_reserved >= self.budget.max_model_calls:
                    raise BusinessToolError("run_turn_limit")
                if self.budget.input_tokens_settled >= self.budget.max_input_tokens:
                    raise BusinessToolError("run_input_budget")
            pw_state = await asyncio.to_thread(self._check_pending_writes_state)
            if pw_state == "uncertain":
                raise BusinessToolError("tool_outcome_unknown")
            if pw_state == "pending":
                return None

        ctx = current_span_context()
        inv_id = ctx.span_id if ctx is not None else self.telemetry.root_span_id
        inv_wd = self.telemetry.get_active_invocation(
            invocation_id=inv_id,
            stage=self.stage,
            is_child=self.is_child,
            suggested_alternatives=self.suggested_alternatives,
        )
        eff_mode = inv_wd.effective_mode if inv_wd is not None else "observe"
        reconciled = reconcile_checkpoint_pending_decision(
            raw_pending,
            current_effective_mode=eff_mode,
            is_rerun=is_first_rerun,
        )
        if reconciled is None:
            if is_first_rerun and inv_wd is not None:
                inv_wd.reset_window()
            return {"watchdog_pending": None} if raw_pending is not None else None

        kind = str(reconciled.get("kind") or "")
        dec_id = str(reconciled.get("decision_id") or "")
        rsn = str(reconciled.get("primary_reason") or "repeat_error")
        ev_ids = [str(x) for x in (reconciled.get("evidence_span_ids") or ()) if x]

        if kind in ("nudge", "wrap_up"):
            self.telemetry.stage_prompt_notice(inv_id, reconciled)
            return {"watchdog_pending": None}

        if kind == "child_returned" or (kind == "pause" and self.is_child):
            if self.telemetry.watchdog is not None:
                self.telemetry.watchdog.record_confirmed_action(
                    decision_id=dec_id,
                    action="child_returned",
                    reason=rsn,
                    stage=self.stage,
                    outcome="returned",
                )
            await self.telemetry.emit_watchdog_event(
                parent_span_id=inv_id,
                stage=self.stage,
                reason=rsn,
                disposition="applied",
                decision_id=dec_id,
                episode_id=str(reconciled.get("episode_id") or ""),
                effective_mode=eff_mode,
                action="child_returned",
                outcome="returned",
                reasons=tuple(reconciled.get("reasons") or (rsn,)),
                observed_value=reconciled.get("observed_value"),
                threshold=reconciled.get("threshold"),
                turn_index=reconciled.get("turn_index"),
                evidence_span_ids=ev_ids,
            )
            await asyncio.to_thread(
                self.telemetry.store.trace,
                self.telemetry.run,
                "watchdog_child_returned",
                {
                    "stage": self.stage,
                    "decision_id": dec_id,
                    "reason": rsn,
                    "evidence_span_ids": ev_ids,
                },
            )
            return {
                "messages": [AIMessage(content=build_child_early_return_text(reconciled))],
                "jump_to": "end",
                "watchdog_pending": None,
            }

        if kind == "pause":
            answer = interrupt(build_watchdog_interrupt_payload(reconciled))
            if inv_wd is not None:
                inv_wd.reset_window()
            if self.telemetry.watchdog is not None:
                self.telemetry.watchdog.record_outcome(
                    decision_id=dec_id,
                    outcome="resumed",
                )
                await self.telemetry.emit_watchdog_event(
                    parent_span_id=inv_id,
                    stage=self.stage,
                    reason=rsn,
                    disposition="outcome",
                    decision_id=dec_id,
                    episode_id=str(reconciled.get("episode_id") or ""),
                    effective_mode=eff_mode,
                    outcome="resumed",
                    evidence_span_ids=ev_ids,
                )
            seen_ids = {m.id for m in state.get("messages", ())}
            resumed_messages: list[Any] = [
                HumanMessage(content=str(answer), id=f"wd-resume-{dec_id}"),
                *(m for m in self.supplements if m.id not in seen_ids),
            ]
            return {"messages": resumed_messages, "watchdog_pending": None}

        return {"watchdog_pending": None}


class BudgetNoticeMiddleware(AgentMiddleware[Any, Any, Any]):
    """Inject optional Watchdog guidance plus remaining budget onto the ephemeral tail copy only."""

    def __init__(
        self,
        budget: RunBudget | None = None,
        telemetry: RunTelemetry | None = None,
        *,
        include_watchdog: bool = True,
    ) -> None:
        self.budget = budget
        self.telemetry = telemetry
        self.include_watchdog = include_watchdog

    async def awrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any] | ExtendedModelResponse[Any]:
        budget = self.budget or getattr(request.model, "budget", None)
        if not isinstance(budget, RunBudget) or not request.messages:
            return await handler(request)
        wd_notice = ""
        if self.include_watchdog and self.telemetry is not None:
            ctx = current_span_context()
            inv_id = ctx.span_id if ctx is not None else self.telemetry.root_span_id
            staged = self.telemetry.peek_prompt_notice(inv_id)
            if staged is not None and staged.get("kind") in ("nudge", "wrap_up"):
                wd_notice = build_watchdog_prompt_notice(staged)

        rem_calls, rem_tokens, rem_secs = budget.snapshot()
        profile = getattr(request.model, "profile", None)
        ctx_limit = int((profile or {}).get("max_input_tokens") or DEFAULT_CONTEXT_WINDOW)
        est_turn = wire_tokens(
            [
                request.system_message.content if request.system_message else "",
                *(m.content for m in request.messages),
            ]
        )
        free_ctx = max(0, ctx_limit - est_turn)
        budget_part = (
            f"\n\n[Remaining budget: {rem_calls} model calls | "
            f"~{rem_tokens:,} input tokens | "
            f"~{free_ctx:,} context window tokens available | "
            f"{int(rem_secs)}s]"
        )
        if (
            rem_calls <= 5
            or rem_calls <= budget.max_model_calls * 0.25
            or rem_tokens <= budget.max_input_tokens * 0.25
            or free_ctx <= ctx_limit * 0.25
            or rem_secs <= budget.max_run_seconds * 0.25
        ):
            budget_part += (
                " Budget or context space is running low: prioritize essential evidence "
                "and synthesize your final answer promptly."
            )
        notice = wd_notice + budget_part
        tail = request.messages[-1]
        extra_kw = {**tail.additional_kwargs, "_agentos_ephemeral_notice": notice}
        if isinstance(tail.content, str):
            updated = tail.model_copy(
                update={"content": tail.content + notice, "additional_kwargs": extra_kw}
            )
        elif isinstance(tail.content, list):
            updated = tail.model_copy(
                update={
                    "content": [*tail.content, {"type": "text", "text": notice}],
                    "additional_kwargs": extra_kw,
                }
            )
        else:
            return await handler(request)
        return await handler(request.override(messages=[*request.messages[:-1], updated]))


class TelemetryToolMiddleware(AgentMiddleware[Any, Any, Any]):
    """Record hierarchical `execute_tool` and `SubAgent` `invoke_agent` spans with `ContextVar` isolation."""

    def __init__(
        self,
        telemetry: RunTelemetry,
        *,
        stage: str,
        wire_to_logical: dict[str, tuple[str, str | None]],
        subagent_map: dict[str, tuple[str, str, str]] | None = None,
        read_only_wires: dict[str, bool] | None = None,
    ) -> None:
        self.telemetry = telemetry
        self.stage = stage
        self.wire_to_logical = wire_to_logical
        self.subagent_map = subagent_map or {}
        self.read_only_wires = read_only_wires or {}

    def _resolve_owning_turn(self, request: ToolCallRequest) -> tuple[str, str | None, int]:
        call_id = str(request.tool_call.get("id") or "")
        messages = request.state.get("messages", ()) if isinstance(request.state, dict) else ()
        owning_msg: AIMessage | None = None
        call_order = 0
        if call_id:
            for m in reversed(messages):
                if isinstance(m, AIMessage):
                    for idx_c, c in enumerate(m.tool_calls):
                        if c.get("id") == call_id:
                            owning_msg = m
                            call_order = idx_c
                            break
                    if owning_msg is not None:
                        break
        if owning_msg is None:
            owning_msg = next(
                (m for m in reversed(messages) if isinstance(m, AIMessage)),
                None,
            )
        msg_id = owning_msg.id if owning_msg is not None else None
        from_turn = self.telemetry.turn_span_for_message(msg_id)
        if from_turn is not None:
            return from_turn, msg_id, call_order
        ctx = current_span_context()
        if ctx is not None:
            return ctx.span_id, msg_id, call_order
        return self.telemetry.root_span_id, msg_id, call_order

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        raw_name = str(request.tool_call.get("name") or "tool")
        call_id = str(request.tool_call.get("id") or "")
        raw_args = request.tool_call.get("args")
        args: dict[str, Any] = dict(raw_args) if isinstance(raw_args, dict) else {}
        parent_span_id, owning_msg_id, call_order = self._resolve_owning_turn(request)
        caller_ctx = current_span_context()
        caller_inv_id = caller_ctx.span_id if caller_ctx is not None else self.telemetry.root_span_id
        logical_name, mcp_server_name = self.wire_to_logical.get(raw_name, (raw_name, None))
        tool_span_id = new_span_id()
        started_at = time.time()

        self.telemetry.schedule_live(
            "tool_start",
            span_id=tool_span_id,
            parent_span_id=parent_span_id,
            stage=self.stage,
            tool=logical_name,
            call_id=call_id,
        )

        if raw_name == "task":
            sub_type = str(args.get("subagent_type") or "general-purpose")
            sub_agent_id, sub_display, sub_wd_mode = self.subagent_map.get(
                sub_type, (sub_type, sub_type, "inherit")
            )
            sub_stage = f"sub:{sub_agent_id}"
            sub_span_id = new_span_id()
            sub_eff_mode: str | None = None
            if self.telemetry.watchdog is not None and self.stage != "grader":
                caller_inv = self.telemetry.get_active_invocation(
                    invocation_id=caller_inv_id,
                    stage=self.stage,
                    is_child=self.stage.startswith("sub:"),
                )
                caller_eff = (
                    caller_inv.effective_mode
                    if caller_inv is not None
                    else self.telemetry.watchdog.main_effective_mode
                )
                resolved_sub = resolve_effective_mode(
                    self.telemetry.watchdog.worker_mode,
                    sub_wd_mode,
                    caller_effective_mode=caller_eff,
                    is_general_purpose_subagent=(sub_type == "general-purpose"),
                )
                sub_eff_mode = resolved_sub
                self.telemetry.watchdog.get_or_create_invocation(
                    sub_span_id,
                    stage=sub_stage,
                    effective_mode=resolved_sub,
                    is_child=True,
                )
            sub_ctx = SpanContext(
                trace_id=self.telemetry.trace_id,
                span_id=sub_span_id,
                run_id=str(self.telemetry.run["id"]),
                task_id=str(self.telemetry.run["task"]),
                ws=str(self.telemetry.run.get("ws") or "workspace"),
                attempt=self.telemetry.attempt,
                lease=self.telemetry.lease,
                stage_scope=sub_stage,
            )
            status = "ok"
            err_code: str | None = None
            sub_result_text: str | None = None
            try:
                with (
                    bind_span_context(sub_ctx),
                    bind_parent_task_call(owning_msg_id or "turn", call_id or "task"),
                ):
                    result = await handler(request)
                if isinstance(result, ToolMessage):
                    status = "error"
                    err_code = "subagent_error"
                    sub_result_text = str(result.content)
                elif isinstance(result, Command) and isinstance(result.update, dict):
                    msgs_out = result.update.get("messages")
                    if isinstance(msgs_out, (list, tuple)) and msgs_out:
                        last_m = msgs_out[-1]
                        if isinstance(last_m, ToolMessage):
                            sub_result_text = str(last_m.content)
                            if last_m.status == "error":
                                status = "error"
                                err_code = "subagent_error"
                return result
            except FatalRunError as exc:
                status = "superseded" if exc.code == "superseded" else "error"
                err_code = None if exc.code == "superseded" else exc.code
                raise
            except GraphBubbleUp:
                status = "interrupted"
                err_code = None
                raise
            except Exception as exc:
                status = "error"
                err_code = str(getattr(exc, "code", None) or type(exc).__name__)
                raise
            finally:
                end_ts = time.time()
                dur_ms = max(0, round((end_ts - started_at) * 1000))
                child_early = (
                    isinstance(sub_result_text, str)
                    and sub_result_text.startswith("[Watchdog partial subagent return")
                )
                sub_attrs: dict[str, Any] = {
                    "gen_ai.operation.name": "invoke_agent",
                    "gen_ai.agent.id": sub_agent_id,
                    "gen_ai.agent.name": sub_display,
                    "agentos.subagent.type": sub_type,
                    **({"agentos.watchdog.mode": sub_eff_mode} if sub_eff_mode else {}),
                    **(
                        {
                            "agentos.watchdog.action": "child_returned",
                            "agentos.watchdog.outcome": "returned",
                        }
                        if child_early
                        else {}
                    ),
                }
                task_attrs: dict[str, Any] = {
                    "gen_ai.tool.name": "task",
                    "gen_ai.tool.call.id": call_id or None,
                    "agentos.tool.framework": True,
                    "agentos.subagent.type": sub_type,
                    "agentos.subagent.id": sub_agent_id,
                    "agentos.watchdog.call_order": call_order,
                    "agentos.watchdog.immutable_read": True,
                    "agentos.watchdog.polling": False,
                    **(
                        {"agentos.watchdog.action": "child_returned"}
                        if child_early
                        else {}
                    ),
                }
                if (
                    self.telemetry.watchdog is not None
                    and self.stage != "grader"
                    and status in ("ok", "error")
                ):
                    parent_inv = self.telemetry.get_active_invocation(
                        invocation_id=caller_inv_id,
                        stage=self.stage,
                        is_child=self.stage.startswith("sub:"),
                    )
                    if parent_inv is not None:
                        op_f = OperationFact(
                            tool_name="task",
                            args=args,
                            status="ok" if status == "ok" else "error",
                            error_class=err_code,
                            result=sub_result_text,
                            span_id=tool_span_id,
                            read_only=True,
                            immutable_read=True,
                            is_delegation=True,
                        )
                        norm_op = parent_inv.normalize_operation(op_f)
                        task_attrs["agentos.watchdog.target_label"] = norm_op.target_label
                        task_attrs["agentos.watchdog.outcome_label"] = norm_op.outcome_label
                        if owning_msg_id and call_id:
                            self.telemetry.record_settled_op(
                                message_id=owning_msg_id,
                                call_id=call_id,
                                call_order=call_order,
                                op=OperationFact(
                                    tool_name="task",
                                    args=args,
                                    status="ok" if status == "ok" else "error",
                                    error_class=err_code,
                                    result=sub_result_text,
                                    span_id=tool_span_id,
                                    read_only=True,
                                    immutable_read=True,
                                    is_delegation=True,
                                    target_label=norm_op.target_label,
                                    outcome_label=norm_op.outcome_label,
                                ),
                            )
                    self.telemetry.watchdog.drop_invocation(sub_span_id)
                await asyncio.to_thread(
                    self.telemetry.store.record_trace_span,
                    self.telemetry.run,
                    span_id=sub_span_id,
                    parent_span_id=tool_span_id,
                    operation="invoke_agent",
                    stage=sub_stage,
                    name=f"invoke_agent {sub_display}",
                    status=status,
                    error_code=err_code,
                    started_at=started_at,
                    ended_at=end_ts,
                    duration_ms=dur_ms,
                    attributes=sub_attrs,
                    payload={
                        "content": sub_result_text,
                        "tool_args": sanitize_tool_diagnostic_args("task", args),
                    },
                )
                await asyncio.to_thread(
                    self.telemetry.store.record_trace_span,
                    self.telemetry.run,
                    span_id=tool_span_id,
                    parent_span_id=parent_span_id,
                    operation="execute_tool",
                    stage=self.stage,
                    name="task",
                    status=status,
                    error_code=err_code,
                    started_at=started_at,
                    ended_at=end_ts,
                    duration_ms=dur_ms,
                    attributes=task_attrs,
                    payload={
                        "tool_args": sanitize_tool_diagnostic_args("task", args),
                        "tool_result": sanitize_tool_diagnostic_result("task", sub_result_text),
                    },
                )
                self.telemetry.schedule_live(
                    "tool_end",
                    span_id=tool_span_id,
                    parent_span_id=parent_span_id,
                    stage=self.stage,
                    tool="task",
                    call_id=call_id,
                    status=status,
                )
                await self.telemetry.flush_live()

        status = "ok"
        err_code = None
        result_text: str | None = None
        tool_slow_call = False
        scope_miss = self.telemetry.pop_scope_miss(owning_msg_id, call_id)
        slow_mon: InFlightSlowCallMonitor | None = None
        if (
            self.telemetry.watchdog is not None
            and self.stage != "grader"
            and (scope_miss is None or scope_miss[2] is None)
        ):
            async def _on_slow_tool(elapsed: float) -> None:
                nonlocal tool_slow_call
                tool_slow_call = True
                if self.telemetry.watchdog is None:
                    return
                obs_id = f"wd_slow_{tool_span_id[:10]}"
                self.telemetry.watchdog.record_observation(
                    decision_id=obs_id,
                    reason="slow_call",
                    stage=self.stage,
                    span_id=tool_span_id,
                )
                await self.telemetry.emit_watchdog_event(
                    parent_span_id=caller_inv_id,
                    stage=self.stage,
                    reason="slow_call",
                    disposition="observed",
                    decision_id=obs_id,
                    observed_value=round(elapsed),
                    threshold=round(self.telemetry.slow_call_seconds),
                    evidence_span_ids=(tool_span_id,),
                )

            slow_mon = InFlightSlowCallMonitor(
                threshold_seconds=self.telemetry.slow_call_seconds,
                on_slow=_on_slow_tool,
                clock=self.telemetry.slow_call_clock,
            )
            slow_mon.start()
        try:
            if scope_miss is not None and scope_miss[2] is not None:
                result = ToolMessage(
                    content=scope_miss[2],
                    tool_call_id=call_id,
                    name=raw_name,
                )
            else:
                result = await handler(request)
            if isinstance(result, ToolMessage):
                result_text = str(result.content)
                if result.status == "error":
                    status = "error"
                    try:
                        parsed_err = json.loads(result_text)
                        if isinstance(parsed_err, dict) and parsed_err.get("error"):
                            err_code = str(parsed_err["error"])
                    except ValueError:
                        pass
                    if err_code is None:
                        err_code = "tool_error"
            elif isinstance(result, Command):
                result_text = "command_update"
            else:
                result_text = (
                    result
                    if isinstance(result, str)
                    else json.dumps(result, ensure_ascii=False, default=str)
                )
            return result
        except FatalRunError as exc:
            status = "superseded" if exc.code == "superseded" else "error"
            err_code = None if exc.code == "superseded" else exc.code
            raise
        except GraphBubbleUp:
            status = "interrupted"
            err_code = None
            raise
        except Exception as exc:
            status = "error"
            err_code = str(getattr(exc, "code", None) or type(exc).__name__)
            raise
        finally:
            if slow_mon is not None:
                await slow_mon.aclose()
            end_ts = time.time()
            dur_ms = max(0, round((end_ts - started_at) * 1000))
            is_fw = bool(
                raw_name not in self.wire_to_logical
                and (raw_name in SYSTEM_TOOL_DEFINITIONS or raw_name in MCP_RESOURCE_TOOL_NAMES)
            )
            attrs: dict[str, Any] = {
                "gen_ai.tool.name": logical_name,
                "gen_ai.tool.call.id": call_id or None,
                "agentos.tool.wire_name": raw_name,
                "agentos.tool.framework": is_fw,
                "agentos.watchdog.call_order": call_order,
                **({"agentos.watchdog.slow_call": True} if tool_slow_call else {}),
            }
            if mcp_server_name:
                attrs["agentos.mcp.server"] = mcp_server_name
            if raw_name in _FILE_TOOLS:
                attrs.update(extract_virtual_fs_attributes(raw_name, args, result_text))

            if scope_miss is None:
                scope_miss = self.telemetry.pop_scope_miss(owning_msg_id, call_id)
            unavail_root = scope_miss[0] if scope_miss is not None else None
            scope_act = scope_miss[1] if scope_miss is not None else None
            if raw_name in {"ls", "read_file", "grep", "glob"}:
                attrs["agentos.watchdog.scope_available"] = unavail_root is None
                if unavail_root is not None:
                    attrs["agentos.watchdog.unavailable_root"] = unavail_root
                    attrs["agentos.watchdog.reason"] = "scope_unavailable"
                if scope_act:
                    attrs["agentos.watchdog.action"] = scope_act

            if (
                self.telemetry.watchdog is not None
                and self.stage != "grader"
                and raw_name != "ask_user"
                and status in ("ok", "error")
            ):
                inv_wd = self.telemetry.get_active_invocation(
                    invocation_id=caller_inv_id,
                    stage=self.stage,
                    is_child=self.stage.startswith("sub:"),
                )
                if inv_wd is not None:
                    is_ro = self.read_only_wires.get(
                        raw_name,
                        raw_name in {"ls", "read_file", "grep", "glob"},
                    )
                    parsed_res: Any = result_text
                    if isinstance(result_text, str):
                        try:
                            parsed_res = json.loads(result_text)
                        except ValueError:
                            parsed_res = result_text
                    op_f2 = OperationFact(
                        tool_name=logical_name,
                        args=args,
                        status="ok" if status == "ok" else "error",
                        error_class=err_code,
                        result=parsed_res,
                        span_id=tool_span_id,
                        mcp_server=mcp_server_name,
                        read_only=is_ro,
                        immutable_read=bool(
                            is_ro and raw_name not in {"current_time", "context_info", "read_todos"}
                        ),
                        is_todo=(raw_name in {"write_todos", "send_update"}),
                        is_file_mutation=(
                            raw_name in {"write_file", "edit_file", "delete", "apply_patch"}
                        ),
                        is_polling_or_transient=(raw_name == "sleep"),
                        scope_unavailable_root=unavail_root,
                    )
                    norm2 = inv_wd.normalize_operation(op_f2)
                    attrs["agentos.watchdog.target_label"] = norm2.target_label
                    attrs["agentos.watchdog.outcome_label"] = norm2.outcome_label
                    attrs["agentos.watchdog.immutable_read"] = norm2.immutable_read
                    attrs["agentos.watchdog.polling"] = norm2.is_polling_or_transient
                    if owning_msg_id and call_id:
                        self.telemetry.record_settled_op(
                            message_id=owning_msg_id,
                            call_id=call_id,
                            call_order=call_order,
                            op=OperationFact(
                                tool_name=logical_name,
                                args=args,
                                status="ok" if status == "ok" else "error",
                                error_class=err_code,
                                result=parsed_res,
                                span_id=tool_span_id,
                                mcp_server=mcp_server_name,
                                read_only=is_ro,
                                immutable_read=norm2.immutable_read,
                                is_todo=(raw_name in {"write_todos", "send_update"}),
                                is_file_mutation=(
                                    raw_name in {"write_file", "edit_file", "delete", "apply_patch"}
                                ),
                                scope_unavailable_root=unavail_root,
                                is_polling_or_transient=norm2.is_polling_or_transient,
                                target_label=norm2.target_label,
                                outcome_label=norm2.outcome_label,
                            ),
                        )
            is_fw = bool(attrs.get("agentos.tool.framework"))
            payload_dict = {
                "tool_args": sanitize_tool_diagnostic_args(
                    logical_name, args, framework=is_fw
                ),
                "tool_result": sanitize_tool_diagnostic_result(
                    logical_name, result_text, framework=is_fw
                ),
            }
            await asyncio.to_thread(
                self.telemetry.store.record_trace_span,
                self.telemetry.run,
                span_id=tool_span_id,
                parent_span_id=parent_span_id,
                operation="execute_tool",
                stage=self.stage,
                name=logical_name,
                status=status,
                error_code=err_code,
                started_at=started_at,
                ended_at=end_ts,
                duration_ms=dur_ms,
                attributes=attrs,
                payload=payload_dict,
            )
            self.telemetry.schedule_live(
                "tool_end",
                span_id=tool_span_id,
                parent_span_id=parent_span_id,
                stage=self.stage,
                tool=logical_name,
                call_id=call_id,
                status=status,
            )
            await self.telemetry.flush_live()


def _extract_media_marker_from_tool_message(
    result: ToolMessage, path: object, attachments: str, generated: str
) -> dict[str, Any] | None:
    if not isinstance(path, str) or not path.startswith((attachments + "/", generated + "/")):
        return None
    # Text attachments can contain arbitrary JSON, including a copy of the marker.
    if path.startswith(attachments + "/") and not path.endswith((".pdf", ".png", ".jpg")):
        return None
    candidates: list[str] = []
    if isinstance(result.content, str):
        candidates.append(result.content)
    elif isinstance(result.content, list):
        for blk in result.content:
            if isinstance(blk, Mapping):
                for field_key in ("base64", "data", "text"):
                    fval = blk.get(field_key)
                    if isinstance(fval, str):
                        candidates.append(fval)
    for raw in candidates:
        if MEDIA_MARKER_KEY not in raw:
            continue
        start_idx = raw.find("{")
        end_idx = raw.rfind("}")
        if start_idx < 0 or end_idx <= start_idx:
            continue
        try:
            parsed = json.loads(raw[start_idx : end_idx + 1])
        except ValueError:
            continue
        if isinstance(parsed, Mapping) and isinstance(parsed.get(MEDIA_MARKER_KEY), Mapping):
            marker = dict(parsed[MEDIA_MARKER_KEY])
            if marker.get("virtual_path") == path:
                return marker
    return None


class MeteredFilesystemMiddleware(FilesystemMiddleware[Any, Any]):
    @property
    def name(self) -> str:
        return "FilesystemMiddleware"

    def __init__(
        self,
        backend: BackendProtocol,
        receipt: FrameworkReceipt,
        saved: SavedResult | None,
    ) -> None:
        super().__init__(
            backend=backend,
            tools=list(_FILE_TOOLS),
            tool_token_limit_before_evict=TOOL_RESULT_EVICT_TOKENS,
        )
        self.receipt = receipt
        self.saved = saved
        self.telemetry: RunTelemetry | None = None
        self.stage: str = "agent"
        self.authorized_mounts: set[str] = set()
        self.denied_globs: tuple[str, ...] = ()
        self.enabled_tools: tuple[str, ...] = ()
        self.read_only_tools: set[str] | None = None
        self.allowed_system_tools: frozenset[str] = frozenset(SYSTEM_TOOL_NAMES)
        self.attachments_root = "/attachments"
        self.generated_root = "/generated"
        self.file_coordinator: ScopeFileCoordinator | None = None
        self.get_active_checkpoint_ref: Callable[[], Awaitable[dict[str, Any] | None]] | None = None

    def configure_watchdog(
        self,
        *,
        telemetry: RunTelemetry | None = None,
        stage: str = "agent",
        authorized_mounts: set[str] | None = None,
        denied_globs: Sequence[str] = (),
        enabled_tools: Sequence[str] = (),
        read_only_tools: set[str] | None = None,
        allowed_system_tools: Collection[str] | None = None,
        attachments_root: str = "/attachments",
        generated_root: str = "/generated",
        file_coordinator: ScopeFileCoordinator | None = None,
        get_active_checkpoint_ref: Callable[[], Awaitable[dict[str, Any] | None]] | None = None,
    ) -> None:
        self.telemetry = telemetry
        self.stage = stage
        self.authorized_mounts = set(authorized_mounts or ())
        self.denied_globs = tuple(denied_globs)
        self.enabled_tools = tuple(enabled_tools)
        self.read_only_tools = set(read_only_tools) if read_only_tools is not None else None
        if allowed_system_tools is not None:
            self.allowed_system_tools = frozenset(allowed_system_tools)
        self.attachments_root = attachments_root.rstrip("/") or "/attachments"
        self.generated_root = generated_root.rstrip("/") or "/generated"
        self.file_coordinator = file_coordinator
        self.get_active_checkpoint_ref = get_active_checkpoint_ref

    async def _aprocess_large_message(
        self,
        message: ToolMessage,
        resolved_backend: BackendProtocol,
    ) -> tuple[ToolMessage, bool]:
        preview, saved = await super()._aprocess_large_message(message, resolved_backend)
        if saved and isinstance(message.content, str):
            path = f"{self._large_tool_results_prefix}/{sanitize_tool_call_id(message.tool_call_id)}"
            if self.saved:
                await self.saved(message.tool_call_id, path, message.content.count("\n") + 1)
            if isinstance(preview.content, str):
                has_read = "read_file" in self.allowed_system_tools
                has_grep = "grep" in self.allowed_system_tools
                if has_read and has_grep:
                    hint = (
                        "Search the saved result with grep or read a page with read_file "
                        "before fetching the same data again.\n"
                    )
                    preview.content = hint + preview.content
                elif has_read:
                    cleaned = "\n".join(
                        line
                        for line in preview.content.splitlines()
                        if "grep" not in line
                    )
                    preview.content = (
                        "Read a page of the saved result with read_file before fetching the same data again.\n"
                        + cleaned
                    )
                elif has_grep:
                    cleaned = "\n".join(
                        line
                        for line in preview.content.splitlines()
                        if "read_file" not in line
                    )
                    preview.content = (
                        "Search the saved result with grep before fetching the same data again.\n"
                        + cleaned
                    )
                else:
                    line_total = message.content.count("\n") + 1
                    char_total = len(message.content)
                    preview.content = (
                        f"Large tool output ({char_total} chars, {line_total} lines) exceeded the inline limit "
                        "and was truncated because file inspection tools are disabled for this Agent."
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
        owning_msgs = [m for m in reversed(request.state["messages"]) if isinstance(m, AIMessage)]
        message = owning_msgs[0] if owning_msgs else None
        call_id = request.tool_call["id"]
        if not isinstance(message, AIMessage) or not message.id or not call_id:
            raise ValueError("invalid_tool_call")
        if name not in self.allowed_system_tools:
            return ToolMessage(
                content=f"Error: {name} is not a valid tool.",
                tool_call_id=call_id,
                name=name,
                status="error",
            )
        args = request.tool_call["args"]
        evidence: Row = {}
        path = args.get("file_path" if name in {"read_file", "write_file", "edit_file", "delete"} else "path")
        if (
            name in {"read_file", "grep"}
            and isinstance(path, str)
            and path.startswith(
                (
                    self._large_tool_results_prefix + "/",
                    "/skills/",
                    "/mcp-tools/",
                    self.attachments_root + "/",
                    self.generated_root + "/",
                )
            )
        ):
            evidence = {"path": path}
            if name == "read_file":
                evidence.update(
                    {
                        key: args[key]
                        for key in ("offset", "limit")
                        if isinstance(args.get(key), int)
                    }
                )
        raw_files = request.state.get("files") if isinstance(request.state, dict) else None
        state_files: Mapping[str, Any] = raw_files if isinstance(raw_files, Mapping) else {}
        if name == "write_file":
            content_val = args.get("content") if isinstance(args, Mapping) else None
            if isinstance(content_val, str) and len(content_val.encode("utf-8")) > MAX_VIRTUAL_FILE_BYTES:
                await self.receipt(name, "failed", message.id, call_id, evidence)
                return ToolMessage(
                    content="Error: file content exceeds the 5 MiB virtual file size limit.",
                    tool_call_id=call_id,
                    name=name,
                    status="error",
                )
            if "edit_file" not in self.allowed_system_tools and isinstance(path, str) and path.strip():
                norm_p = posixpath.normpath("/" + path.strip().lstrip("/"))
                if norm_p in state_files and state_files[norm_p] is not None:
                    await self.receipt(name, "failed", message.id, call_id, evidence)
                    return ToolMessage(
                        content=f"Error: cannot overwrite existing file '{norm_p}' while edit_file is disabled.",
                        tool_call_id=call_id,
                        name=name,
                        status="error",
                    )
        elif name == "edit_file":
            new_str = args.get("new_string") if isinstance(args, Mapping) else None
            old_str = args.get("old_string") if isinstance(args, Mapping) else None
            if isinstance(new_str, str) and len(new_str.encode("utf-8")) > MAX_VIRTUAL_FILE_BYTES:
                await self.receipt(name, "failed", message.id, call_id, evidence)
                return ToolMessage(
                    content="Error: edited file exceeds the 5 MiB virtual file size limit.",
                    tool_call_id=call_id,
                    name=name,
                    status="error",
                )
            if isinstance(path, str) and isinstance(old_str, str) and isinstance(new_str, str):
                norm_p = posixpath.normpath("/" + path.strip().lstrip("/"))
                existing_entry = state_files.get(norm_p)
                existing_lines = (
                    existing_entry.get("content")
                    if isinstance(existing_entry, Mapping)
                    else None
                )
                if isinstance(existing_lines, (list, str)):
                    existing_text = (
                        existing_lines
                        if isinstance(existing_lines, str)
                        else "\n".join(str(x) for x in existing_lines)
                    )
                    replace_all = bool(args.get("replace_all")) if isinstance(args, Mapping) else False
                    projected = (
                        existing_text.replace(old_str, new_str)
                        if replace_all
                        else existing_text.replace(old_str, new_str, 1)
                    )
                    if len(projected.encode("utf-8")) > MAX_VIRTUAL_FILE_BYTES:
                        await self.receipt(name, "failed", message.id, call_id, evidence)
                        return ToolMessage(
                            content="Error: edited file exceeds the 5 MiB virtual file size limit.",
                            tool_call_id=call_id,
                            name=name,
                            status="error",
                        )
        if (
            name in {"ls", "read_file", "grep", "glob"}
            and self.telemetry is not None
            and self.telemetry.watchdog is not None
        ):
            avail = check_virtual_path_availability(
                tool_name=name,
                args=args if isinstance(args, Mapping) else {},
                state_files=state_files,
                authorized_mounts=self.authorized_mounts,
                denied_globs=self.denied_globs,
                enabled_tools=self.enabled_tools,
                read_only_tools=self.read_only_tools,
            )
            if not avail.available:
                ctx = current_span_context()
                inv_id = ctx.span_id if ctx is not None else self.telemetry.root_span_id
                inv_wd = self.telemetry.get_active_invocation(
                    invocation_id=inv_id,
                    stage=self.stage,
                    is_child=self.stage.startswith("sub:"),
                )
                unavail_root = avail.unavailable_root or "/"
                if inv_wd is not None:
                    apply_rewrite, disp = inv_wd.should_correct_unavailable_root(unavail_root)
                    if disp == "observed":
                        obs_id = inv_wd._next_id("wd")
                        self.telemetry.watchdog.record_observation(
                            decision_id=obs_id,
                            reason="scope_unavailable",
                            stage=self.stage,
                        )
                        await self.telemetry.emit_watchdog_event(
                            parent_span_id=inv_id,
                            stage=self.stage,
                            reason="scope_unavailable",
                            disposition="observed",
                            decision_id=obs_id,
                            effective_mode=inv_wd.effective_mode,
                            proposed_action="path_correction",
                            observed_value=1,
                            threshold=1,
                        )
                        self.telemetry.record_scope_miss(message.id, call_id, unavail_root, None)
                    elif apply_rewrite:
                        req_path = str(path) if isinstance(path, str) else "/"
                        corrected_text = build_scope_unavailable_response(
                            requested_path=req_path,
                            availability=avail,
                        )
                        if disp == "path_correction":
                            dec_id = inv_wd._next_id("wd")
                            self.telemetry.watchdog.record_confirmed_action(
                                decision_id=dec_id,
                                action="path_correction",
                                reason="scope_unavailable",
                                stage=self.stage,
                            )
                            await self.telemetry.emit_watchdog_event(
                                parent_span_id=inv_id,
                                stage=self.stage,
                                reason="scope_unavailable",
                                disposition="applied",
                                decision_id=dec_id,
                                effective_mode=inv_wd.effective_mode,
                                action="path_correction",
                                observed_value=1,
                                threshold=1,
                            )
                            self.telemetry.record_scope_miss(
                                message.id,
                                call_id,
                                unavail_root,
                                "path_correction",
                                corrected_text,
                            )
                        else:
                            self.telemetry.record_scope_miss(
                                message.id,
                                call_id,
                                unavail_root,
                                None,
                                corrected_text,
                            )
        is_fs_mut = name in {"write_file", "edit_file", "delete"}
        shared_eff_key = f"shared:{name}:{message.id}:{call_id}" if is_fs_mut else None
        allow_shared_overwrite = "edit_file" in self.allowed_system_tools
        active_cp_ref = (
            await self.get_active_checkpoint_ref()
            if (is_fs_mut and self.get_active_checkpoint_ref is not None)
            else None
        )
        try:
            with shared_tool_call_context(
                model_turn=message.id,
                call_id=call_id,
                effect_key=shared_eff_key,
                allow_overwrite=allow_shared_overwrite,
                active_checkpoint_ref=active_cp_ref,
            ):
                if is_fs_mut and self.file_coordinator is not None:
                    async with self.file_coordinator.lock:
                        self.file_coordinator.ensure_turn(message.id)
                        result = await super().awrap_tool_call(request, handler)
                        if (
                            isinstance(result, Command)
                            and isinstance(result.update, Mapping)
                            and isinstance(result.update.get("files"), Mapping)
                        ):
                            self.file_coordinator.apply_delta(
                                result.update["files"], turn_id=message.id
                            )
                else:
                    result = await super().awrap_tool_call(request, handler)
        except GraphBubbleUp:
            raise
        except Exception:
            await self.receipt(name, "failed", message.id, call_id, evidence)
            raise
        finally:
            if is_fs_mut and self.file_coordinator is not None:
                self.file_coordinator.mark_done(message.id, call_id)
        if (
            name == "read_file"
            and isinstance(result, ToolMessage)
            and result.status != "error"
        ):
            marker = _extract_media_marker_from_tool_message(
                result, path, self.attachments_root, self.generated_root
            )
            if marker is not None:
                marker["offset"] = evidence.get("offset", 0)
                marker["limit"] = evidence.get("limit", 2000)
                marker["call_id"] = call_id
                dim_desc = (
                    f"{marker['width']}x{marker['height']} px"
                    if marker.get("width") and marker.get("height")
                    else (
                        f"{marker['page_count']} pages"
                        if marker.get("page_count")
                        else str(marker.get("modality") or "media")
                    )
                )
                result = ToolMessage(
                    content=(
                        f"Loaded {marker.get('modality', 'media')} reference {marker.get('virtual_path')} "
                        f"({marker.get('display_name')}, {marker.get('mime_type')}, "
                        f"{dim_desc}, {marker.get('size_bytes')} bytes)."
                    ),
                    tool_call_id=call_id,
                    name="read_file",
                    additional_kwargs={"_agentos_media_ref": marker},
                )
        failed = isinstance(result, ToolMessage) and (result.status == "error" or name == "task")
        await self.receipt(name, "failed" if failed else "completed", message.id, call_id, evidence)
        return result


def _make_metered_fs_middleware(
    backend: BackendProtocol,
    receipt: FrameworkReceipt,
    saved: SavedResult | None,
    *,
    telemetry: RunTelemetry | None = None,
    stage: str = "agent",
    authorized_mounts: set[str] | None = None,
    denied_globs: Sequence[str] = (),
    enabled_tools: Sequence[str] = (),
    read_only_tools: set[str] | None = None,
    allowed_system_tools: Collection[str] | None = None,
    attachments_root: str = "/attachments",
    generated_root: str = "/generated",
    file_coordinator: ScopeFileCoordinator | None = None,
    get_active_checkpoint_ref: Callable[[], Awaitable[dict[str, Any] | None]] | None = None,
) -> FilesystemMiddleware[Any, Any]:
    mw = MeteredFilesystemMiddleware(backend, receipt, saved)
    configure = getattr(mw, "configure_watchdog", None)
    if callable(configure):
        configure(
            telemetry=telemetry,
            stage=stage,
            authorized_mounts=authorized_mounts,
            denied_globs=denied_globs,
            enabled_tools=enabled_tools,
            read_only_tools=read_only_tools,
            allowed_system_tools=allowed_system_tools,
            attachments_root=attachments_root,
            generated_root=generated_root,
            file_coordinator=file_coordinator,
            get_active_checkpoint_ref=get_active_checkpoint_ref,
        )
    return mw


def _extract_offered_tool_name(tool_obj: Any) -> str | None:
    if isinstance(tool_obj, Mapping):
        fn = tool_obj.get("function")
        if isinstance(fn, Mapping) and isinstance(fn.get("name"), str):
            return str(fn["name"])
        name = tool_obj.get("name")
        return str(name) if isinstance(name, str) else None
    name = getattr(tool_obj, "name", None)
    return str(name) if isinstance(name, str) else None


class _ScopeToolFilterMiddleware(AgentMiddleware[Any, Any, Any]):
    """Late-stage scope tool filter and dispatch barrier for main, general-purpose and specialists."""

    def __init__(
        self,
        *,
        allowed_eager_wires: frozenset[str],
        replay_only: frozenset[str] = frozenset(),
        deferred_mcp_paths: Mapping[str, str] | None = None,
        legacy_bare_wires: frozenset[str] = frozenset(),
        legacy_checkpoint_ai_ids: set[str] | None = None,
    ) -> None:
        self._allowed_eager = allowed_eager_wires
        self._replay_only = replay_only
        self._deferred_paths = dict(deferred_mcp_paths or {})
        self._deferred_wires = frozenset(self._deferred_paths)
        self._legacy_bare_wires = legacy_bare_wires
        self._legacy_ai_ids = legacy_checkpoint_ai_ids if legacy_checkpoint_ai_ids is not None else set()

    def _filter_request(self, request: ModelRequest[Any]) -> ModelRequest[Any]:
        disclosed = (
            set(disclosed_skill_tool_names(request.state)) & self._deferred_wires
            if self._deferred_wires
            else set()
        )
        permitted = (self._allowed_eager | disclosed) - self._replay_only
        filtered = [t for t in request.tools if _extract_offered_tool_name(t) in permitted]
        return request.override(tools=filtered)

    def wrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], ModelResponse[Any]],
    ) -> ModelResponse[Any]:
        return handler(self._filter_request(request))

    async def awrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any] | AIMessage | ExtendedModelResponse[Any]:
        return await handler(self._filter_request(request))

    def _check_dispatch(self, request: ToolCallRequest) -> ToolMessage | None:
        name = request.tool_call["name"]
        if name in self._allowed_eager:
            return None
        if name in self._deferred_wires:
            if name in disclosed_skill_tool_names(request.state):
                return None
            deferred_path = self._deferred_paths[name]
            payload = json.dumps(
                {
                    "error": "tool_not_enabled",
                    "message": (
                        f"Tool '{name}' is authorized but not unlocked yet. "
                        f"Read '{deferred_path}' with read_file first; it will become callable on the next turn."
                    ),
                    "path": deferred_path,
                },
                ensure_ascii=False,
            )
            return ToolMessage(
                content=payload,
                tool_call_id=request.tool_call["id"] or "",
                name=name,
                status="error",
            )
        if name in self._legacy_bare_wires:
            owning_ai = next(
                (m for m in reversed(request.state.get("messages", ())) if isinstance(m, AIMessage)),
                None,
            )
            if owning_ai is not None and owning_ai.id and owning_ai.id in self._legacy_ai_ids:
                return None
        return ToolMessage(
            content=f"Error: {name} is not a valid tool.",
            tool_call_id=request.tool_call["id"] or "",
            name=name,
            status="error",
        )

    def wrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], ToolMessage | Command[Any]],
    ) -> ToolMessage | Command[Any]:
        early = self._check_dispatch(request)
        return early if early is not None else handler(request)

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        early = self._check_dispatch(request)
        return early if early is not None else await handler(request)


def wire_name(name: str) -> str:
    """Keep provider-compatible business names distinct from framework capabilities."""
    return external_wire_name(name)


@tool
def ask_user(text: str, options: list[str] | None = None) -> str:
    """Ask a question and wait for the user's answer.

    Supply the question in text. When specific choices help, put their labels in
    options in display order. The user can select a label or type a different answer.
    """
    return str(interrupt({"text": text, "options": options} if options else text))


def _business_tool(
    name: str,
    definition: Row,
    call: BusinessCall,
    batch_events: dict[tuple[str, str], asyncio.Event] | None = None,
    business_wires: set[str] | None = None,
    completed_calls: set[tuple[str, str]] | None = None,
    budget: RunBudget | None = None,
) -> StructuredTool:
    wire = wire_name(name)

    async def invoke(runtime: ToolRuntime[Any, Row], **kwargs: Any) -> str | ToolMessage:
        if not runtime.tool_call_id:
            raise ValueError("invalid_tool_call")
        messages = runtime.state["messages"]
        msg_idx, message = next(
            (
                (idx, m)
                for idx in range(len(messages) - 1, -1, -1)
                if isinstance((m := messages[idx]), AIMessage)
                and any(c.get("id") == runtime.tool_call_id for c in m.tool_calls)
            ),
            (-1, None),
        )
        if message is None or not message.id:
            raise ValueError("invalid_tool_call")
        cur_key = (message.id, runtime.tool_call_id)
        if batch_events is not None and business_wires is not None:
            done_ids = {
                m.tool_call_id
                for m in messages[msg_idx + 1 :]
                if isinstance(m, ToolMessage) and m.tool_call_id
            }
            if completed_calls:
                done_ids |= {cid for turn, cid in completed_calls if turn == message.id}
            batch_ids = [
                str(c["id"])
                for c in message.tool_calls
                if c.get("id")
                and c.get("name") in business_wires
                and str(c["id"]) not in done_ids
            ]
            pos = batch_ids.index(runtime.tool_call_id) if runtime.tool_call_id in batch_ids else 0
            if pos > 0:
                prev_ev = batch_events.setdefault((message.id, batch_ids[pos - 1]), asyncio.Event())
                if budget is not None:
                    remaining = budget.deadline - time.monotonic()
                    if remaining <= 0:
                        raise BusinessToolError("run_deadline")
                    try:
                        async with asyncio.timeout(remaining):
                            await prev_ev.wait()
                    except TimeoutError as exc:
                        raise BusinessToolError("run_deadline") from exc
                else:
                    await prev_ev.wait()
        try:
            request = next(c for c in message.tool_calls if c["id"] == runtime.tool_call_id)
            try:
                value = await call(name, request["args"], runtime.tool_call_id, message.id)
            except RecoverableToolError as exc:
                return ToolMessage(
                    content=exc.payload(),
                    tool_call_id=runtime.tool_call_id,
                    name=wire,
                    status="error",
                )
            if isinstance(value, str):
                return value
            if (
                "server" in definition
                and isinstance(value, list)
                and value
                and all(
                    isinstance(block, dict)
                    and block.keys() == {"type", "text"}
                    and block["type"] == "text"
                    and isinstance(block["text"], str)
                    for block in value
                )
            ):
                return "\n".join(block["text"] for block in value)
            return json.dumps(value, ensure_ascii=False)
        finally:
            if batch_events is not None:
                batch_events.setdefault(cur_key, asyncio.Event()).set()

    metadata: Row = {"read_only": bool(definition.get("read_only"))}
    if "server" in definition:
        metadata.update(
            mcp_server=definition["server"],
            server_name=definition.get("server_name", definition["server"]),
            mcp_usage=definition.get("mcp_usage"),
        )
    return StructuredTool.from_function(
        coroutine=invoke,
        name=wire,
        description=str(definition.get("description") or definition.get("label") or name),
        args_schema=definition["parameters"],
        metadata=metadata,
    )


def configure_agent_scope(
    *,
    scope: str,
    enabled: list[str],
    plugins: dict[str, Row],
    call: BusinessCall,
    base_tools: list[BaseTool],
    routes: dict[str, BackendProtocol],
    skill_mount: BackendProtocol | None = None,
    completed_calls: set[tuple[str, str]] | None = None,
    budget: RunBudget | None = None,
    allowed_system_tools: Collection[str] | None = None,
    system_tools_raw: Sequence[str] | None = SYSTEM_TOOL_NAMES,
    attachments_root: str = "/attachments",
    generated_root: str = "/generated",
    shared_root: str = "/shared",
    main_gen_scope: str = "main",
) -> tuple[
    list[BaseTool],
    list[FilesystemPermission],
    list[str | tuple[str, str]],
    list[BaseTool],
    frozenset[str],
]:
    from .runtime import TOOL_PARAMS

    sys_set = frozenset(SYSTEM_TOOL_NAMES if allowed_system_tools is None else allowed_system_tools)
    read_enabled = "read_file" in sys_set
    eager_tools: list[BaseTool] = [
        t for t in base_tools if t.name not in SYSTEM_TOOL_DEFINITIONS or t.name in sys_set
    ]
    batch_events: dict[tuple[str, str], asyncio.Event] = {}
    business_wires = {
        wire_name(name)
        for name in enabled
        if not name.startswith(MCP_RESOURCE_GRANT_PREFIX)
    }
    mcp_defs: list[tuple[str, Row]] = []
    legacy_bare_wires: set[str] = set()
    for name in enabled:
        if name.startswith(MCP_RESOURCE_GRANT_PREFIX):
            continue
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
        if "server" in definition:
            mcp_defs.append((name, definition))
        else:
            wrapped = _business_tool(
                name, definition, call, batch_events, business_wires, completed_calls, budget
            )
            eager_tools.append(wrapped)
            if (
                system_tools_raw is None
                and name in RESERVED_MODEL_NAMES
                and name not in sys_set
                and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name)
            ):
                legacy_tool = StructuredTool.from_function(
                    coroutine=wrapped.coroutine,
                    name=name,
                    description=wrapped.description,
                    args_schema=wrapped.args_schema,
                    infer_schema=False,
                    metadata=dict(wrapped.metadata or {}) | {"legacy_bare_checkpoint": True},
                )
                eager_tools.append(legacy_tool)
                legacy_bare_wires.add(name)

    deferred_mcp: list[BaseTool] = []
    if not read_enabled or len(mcp_defs) < LAZY_MCP_THRESHOLD:
        for name, definition in mcp_defs:
            eager_tools.append(
                _business_tool(
                    name, definition, call, batch_events, business_wires, completed_calls, budget
                )
            )
    else:
        deferred_mcp = [
            _business_tool(
                name, definition, call, batch_events, business_wires, completed_calls, budget
            )
            for name, definition in mcp_defs
        ]
        routes[f"/mcp-tools/{scope}/"] = OperationIndex(
            {
                wire_name(name): (
                    f"{definition.get('label', name)} — "
                    f"{definition.get('description') or 'No description provided.'}"
                )
                for name, definition in mcp_defs
            }
        )

    sources: list[str | tuple[str, str]] = []
    allow_rules: list[FilesystemPermission] = []
    if skill_mount is not None and read_enabled:
        skill_prefix = f"/skills/{scope}"
        routes[f"{skill_prefix}/"] = skill_mount
        sources.append((f"{skill_prefix}/", "Bound"))
        allow_rules.append(
            FilesystemPermission(
                operations=["read"],
                paths=[skill_prefix, f"{skill_prefix}/**"],
                mode="allow",
            )
        )
    if deferred_mcp:
        mcp_prefix = f"/mcp-tools/{scope}"
        sources.append((f"{mcp_prefix}/", "MCP Operation"))
        allow_rules.append(
            FilesystemPermission(
                operations=["read"],
                paths=[mcp_prefix, f"{mcp_prefix}/**"],
                mode="allow",
            )
        )

    att_root = attachments_root.rstrip("/") or "/attachments"
    gen_root = generated_root.rstrip("/") or "/generated"
    shared_clean = shared_root.rstrip("/") or "/shared"
    gen_scope_name = main_gen_scope if scope == "main" else scope
    gen_allowed_paths = [
        f"{gen_root}/{gen_scope_name}",
        f"{gen_root}/{gen_scope_name}/**",
    ]
    if scope == "main" and gen_scope_name != "main":
        gen_allowed_paths.extend([f"{gen_root}/main", f"{gen_root}/main/**"])
    media_rules: list[FilesystemPermission] = []
    if read_enabled:
        media_rules.append(
            FilesystemPermission(
                operations=["read"],
                paths=[att_root, f"{att_root}/**", *gen_allowed_paths],
                mode="allow",
            )
        )
        media_rules.append(
            FilesystemPermission(
                operations=["read", "write"],
                paths=[gen_root, f"{gen_root}/**"],
                mode="deny",
            )
        )
        media_rules.append(
            FilesystemPermission(
                operations=["write"],
                paths=[att_root, f"{att_root}/**"],
                mode="deny",
            )
        )
    else:
        media_rules.append(
            FilesystemPermission(
                operations=["read", "write"],
                paths=[att_root, f"{att_root}/**", gen_root, f"{gen_root}/**"],
                mode="deny",
            )
        )

    shared_read_ok = bool(sys_set & {"read_file", "ls", "glob", "grep"})
    shared_write_ok = bool(sys_set & {"write_file", "edit_file", "delete"})
    shared_rules: list[FilesystemPermission] = []
    if f"{shared_clean}/" in routes:
        if shared_read_ok and shared_write_ok:
            shared_rules.append(
                FilesystemPermission(
                    operations=["read", "write"],
                    paths=[shared_clean, f"{shared_clean}/**"],
                    mode="allow",
                )
            )
        elif shared_read_ok:
            shared_rules.append(
                FilesystemPermission(
                    operations=["read"],
                    paths=[shared_clean, f"{shared_clean}/**"],
                    mode="allow",
                )
            )
            shared_rules.append(
                FilesystemPermission(
                    operations=["write"],
                    paths=[shared_clean, f"{shared_clean}/**"],
                    mode="deny",
                )
            )
        elif shared_write_ok:
            shared_rules.append(
                FilesystemPermission(
                    operations=["write"],
                    paths=[shared_clean, f"{shared_clean}/**"],
                    mode="allow",
                )
            )
            shared_rules.append(
                FilesystemPermission(
                    operations=["read"],
                    paths=[shared_clean, f"{shared_clean}/**"],
                    mode="deny",
                )
            )
        else:
            shared_rules.append(
                FilesystemPermission(
                    operations=["read", "write"],
                    paths=[shared_clean, f"{shared_clean}/**"],
                    mode="deny",
                )
            )

    permissions: list[FilesystemPermission] = [
        *allow_rules,
        *shared_rules,
        *media_rules,
        FilesystemPermission(
            operations=["read", "write"],
            paths=["/skills", "/skills/**", "/mcp-tools", "/mcp-tools/**"],
            mode="deny",
        ),
        FilesystemPermission(
            operations=["write"],
            paths=[
                "/large_tool_results",
                "/large_tool_results/**",
                "/conversation_history",
                "/conversation_history/**",
            ],
            mode="deny",
        ),
    ]
    return eager_tools, permissions, sources, deferred_mcp, frozenset(legacy_bare_wires)


def build_graph(
    model: BaseChatModel,
    instructions: str,
    enabled: list[str],
    plugins: dict[str, Row],
    call: BusinessCall,
    checkpointer: BaseCheckpointSaver[Any],
    framework_receipt: FrameworkReceipt,
    conversation: ConversationMiddleware | None = None,
    saved_result: SavedResult | None = None,
    skill_mount: BackendProtocol | None = None,
    extra_routes: Mapping[str, BackendProtocol] | None = None,
    specialists: list[SpecialistDefinition] | None = None,
    subagents: list[SubAgent] | None = None,
    budget: RunBudget | None = None,
    grader_model: BaseChatModel | None = None,
    tool_receipts_loader: Callable[[], list[Row]] | None = None,
    on_rubric_evaluation: Callable[[RubricEvaluation], None] | None = None,
    completed_calls: set[tuple[str, str]] | None = None,
    telemetry: RunTelemetry | None = None,
    is_rerun: bool = False,
    system_tools: Sequence[str] | None = None,
    system_tools_raw: Sequence[str] | None = SYSTEM_TOOL_NAMES,
    extra_system_tools: Sequence[BaseTool] = (),
    replay_only: frozenset[str] = frozenset(),
    gp_extra_system_tools: Sequence[BaseTool] | None = None,
    attachments_root: str = "/attachments",
    generated_root: str = "/generated",
    shared_root: str = "/shared",
    main_gen_scope: str = "main",
    legacy_checkpoint_ai_ids: set[str] | None = None,
    main_file_coordinator: ScopeFileCoordinator | None = None,
    gp_file_coordinator: ScopeFileCoordinator | None = None,
    compact_context: tuple[Store, Row] | None = None,
    get_active_checkpoint_ref: Callable[[], Awaitable[dict[str, Any] | None]] | None = None,
) -> CompiledStateGraph[Any, Any, Any, Any]:
    main_sys = frozenset(SYSTEM_TOOL_NAMES if system_tools is None else system_tools)
    gp_sys = frozenset(effective_scope_system_tools(list(main_sys), is_child=True))
    active_specialists = list(specialists or ()) if "task" in main_sys else []

    routes: dict[str, BackendProtocol] = dict(extra_routes or {})
    main_base_tools: list[BaseTool] = [ask_user, *extra_system_tools]
    tools, permissions, sources, deferred_mcp, main_legacy_bare = configure_agent_scope(
        scope="main",
        enabled=enabled,
        plugins=plugins,
        call=call,
        base_tools=main_base_tools,
        routes=routes,
        skill_mount=skill_mount,
        completed_calls=completed_calls,
        budget=budget,
        allowed_system_tools=main_sys,
        system_tools_raw=system_tools_raw,
        attachments_root=attachments_root,
        generated_root=generated_root,
        shared_root=shared_root,
        main_gen_scope=main_gen_scope,
    )
    if isinstance(model, MeteredChatModel):
        model.run["deferred_mcp_wires"] = [t.name for t in deferred_mcp]

    prepared_specialists: list[
        tuple[
            SpecialistDefinition,
            list[BaseTool],
            list[FilesystemPermission],
            list[str | tuple[str, str]],
            list[BaseTool],
            frozenset[str],
            frozenset[str],
        ]
    ] = []
    for spec in active_specialists:
        sub_sys = frozenset(effective_scope_system_tools(list(spec.system_tools), is_child=True))
        sub_base_tools: list[BaseTool] = [ask_user, *spec.extra_base_tools]
        sub_tools, sub_perms, sub_sources, sub_deferred, sub_legacy_bare = configure_agent_scope(
            scope=f"sub-{spec.agent_id}",
            enabled=spec.enabled,
            plugins=plugins,
            call=spec.call,
            base_tools=sub_base_tools,
            routes=routes,
            skill_mount=spec.skill_mount,
            completed_calls=completed_calls,
            budget=budget,
            allowed_system_tools=sub_sys,
            system_tools_raw=spec.system_tools_raw,
            attachments_root=attachments_root,
            generated_root=generated_root,
            shared_root=shared_root,
            main_gen_scope=main_gen_scope,
        )
        if isinstance(spec.model, MeteredChatModel):
            spec.model.run["deferred_mcp_wires"] = [t.name for t in sub_deferred]
        prepared_specialists.append(
            (spec, sub_tools, sub_perms, sub_sources, sub_deferred, sub_sys, sub_legacy_bare)
        )

    backend: BackendProtocol = (
        CompositeBackend(default=StateBackend(), routes=routes) if routes else StateBackend()
    )
    wire_to_logical: dict[str, tuple[str, str | None]] = {}
    read_only_wires: dict[str, bool] = {
        name: (name in READ_ONLY_SYSTEM_TOOLS or name == "task")
        for name in SYSTEM_TOOL_NAMES
    }
    read_only_wires["mention_agent"] = False
    for res_tool_name in MCP_RESOURCE_TOOL_NAMES:
        read_only_wires[res_tool_name] = True
    for tool_id, tool_def in plugins.items():
        disp = str(tool_def.get("remote_name") or tool_def.get("name") or tool_id)
        srv_disp = str(tool_def["server_name"]) if tool_def.get("server_name") else None
        w_id = wire_name(tool_id)
        wire_to_logical[w_id] = (disp, srv_disp)
        ro_flag = bool(tool_def.get("read_only", False))
        read_only_wires[w_id] = ro_flag
        if tool_id not in RESERVED_MODEL_NAMES:
            wire_to_logical[tool_id] = (disp, srv_disp)
            read_only_wires[tool_id] = ro_flag
    from .runtime import TOOL_PARAMS

    for builtin_id in TOOL_PARAMS:
        read_only_wires.setdefault(wire_name(builtin_id), True)
        read_only_wires.setdefault(builtin_id, True)

    subagent_map: dict[str, tuple[str, str, str]] = {
        "general-purpose": ("general-purpose", "general-purpose", "inherit"),
        **{
            spec.subagent_name: (spec.agent_id, spec.display_name, spec.watchdog_mode)
            for spec in active_specialists
        },
    }
    budget_notice = BudgetNoticeMiddleware(budget, telemetry, include_watchdog=True)
    grader_budget_notice = BudgetNoticeMiddleware(budget, telemetry, include_watchdog=False)
    conv = conversation or ConversationMiddleware(())
    att_clean = attachments_root.rstrip("/") or "/attachments"
    gen_clean = generated_root.rstrip("/") or "/generated"
    shared_clean = shared_root.rstrip("/") or "/shared"

    def _scope_mounts_and_alts(
        scope_name: str,
        scope_enabled: list[str],
        scope_sys: frozenset[str],
        has_skill: bool,
        has_deferred_mcp: bool,
    ) -> tuple[set[str], list[str], set[str], list[str]]:
        mounts: set[str] = set()
        read_ok = "read_file" in scope_sys
        shared_read_ok = bool(scope_sys & {"read_file", "ls", "glob", "grep"})
        if has_skill and read_ok:
            mounts.add(f"/skills/{scope_name}/")
        if has_deferred_mcp and read_ok:
            mounts.add(f"/mcp-tools/{scope_name}/")
        if read_ok:
            mounts.add(f"{att_clean}/")
            eff_gen_sc = main_gen_scope if scope_name == "main" else scope_name
            mounts.add(f"{gen_clean}/{eff_gen_sc}/")
            if scope_name == "main" and eff_gen_sc != "main":
                mounts.add(f"{gen_clean}/main/")
        for extra_k in (extra_routes or ()):
            ek = str(extra_k)
            if ek.startswith((f"{att_clean}/", f"{gen_clean}/")) and not read_ok:
                continue
            if ek == f"{shared_clean}/" and not shared_read_ok:
                continue
            mounts.add(ek)
        ro_logical: set[str] = {s for s in scope_sys if read_only_wires.get(s, False)}
        for tid in scope_enabled:
            disp_n = wire_to_logical.get(tid, (tid, None))[0]
            if read_only_wires.get(tid, False):
                ro_logical.add(disp_n)
        denied = ["/skills/**", "/mcp-tools/**", f"{gen_clean}/**"]
        if not read_ok:
            denied.append(f"{att_clean}/**")
        if f"{shared_clean}/" in (extra_routes or ()) and not shared_read_ok:
            denied.append(f"{shared_clean}/**")
        return mounts, denied, ro_logical, sorted(ro_logical)[:4]

    main_mounts, main_denied, main_ro_set, main_alts = _scope_mounts_and_alts(
        "main",
        enabled,
        main_sys,
        skill_mount is not None,
        bool(deferred_mcp),
    )
    main_disp_enabled = [
        *sorted(main_sys),
        *(wire_to_logical.get(t, (t, None))[0] for t in enabled),
    ]

    middleware: list[AgentMiddleware[Any, Any, Any]] = [
        *(
            [
                TelemetryToolMiddleware(
                    telemetry,
                    stage="agent",
                    wire_to_logical=wire_to_logical,
                    subagent_map=subagent_map,
                    read_only_wires=read_only_wires,
                )
            ]
            if telemetry is not None
            else []
        ),
        _make_metered_fs_middleware(
            backend,
            framework_receipt,
            saved_result,
            telemetry=telemetry,
            stage="agent",
            authorized_mounts=main_mounts,
            denied_globs=main_denied,
            enabled_tools=main_disp_enabled,
            read_only_tools=main_ro_set,
            allowed_system_tools=main_sys,
            attachments_root=att_clean,
            generated_root=gen_clean,
            file_coordinator=main_file_coordinator,
            get_active_checkpoint_ref=get_active_checkpoint_ref,
        ),
        *(
            [
                WatchdogDecideMiddleware(
                    telemetry,
                    stage="agent",
                    suggested_alternatives=main_alts,
                ),
                WatchdogActMiddleware(
                    telemetry,
                    stage="agent",
                    budget=budget,
                    is_child=False,
                    is_rerun=is_rerun,
                    supplements=tuple(getattr(conv, "supplements", ())),
                    suggested_alternatives=main_alts,
                ),
            ]
            if telemetry is not None
            else []
        ),
        conv,
        *([TodoListMiddleware()] if "write_todos" in main_sys else []),
        budget_notice,
    ]
    if "compact_conversation" in main_sys and compact_context is not None:
        main_summ = create_summarization_middleware(model, backend)
        middleware.extend(
            [
                main_summ,
                AgentOSCompactMiddleware(
                    main_summ,
                    store=compact_context[0],
                    run=compact_context[1],
                ),
            ]
        )
    main_deferred_paths: dict[str, str] = {}
    if sources:
        main_deferred_paths = {
            t.name: f"/mcp-tools/main/{operation_slug(t.name)}/SKILL.md" for t in deferred_mcp
        }
        middleware.append(
            OperationDiscovery(
                backend=backend,
                sources=sources,
                tools=deferred_mcp,
                deferred_paths=main_deferred_paths,
            )
        )
    if grader_model is not None:
        readonly_fs_tools = [
            t
            for t in FilesystemMiddleware(backend=StateBackend()).tools
            if t.name in {"ls", "read_file", "grep", "glob"}
        ]

        def build_grader_state(state: RubricState, iteration: int) -> dict[str, Any]:
            raw_files = state.get("files")
            files: dict[str, Any] = {
                k: v
                for k, v in (raw_files.items() if isinstance(raw_files, dict) else ())
                if not k.startswith(("/skills/", "/mcp-tools/"))
            }
            latest_answer = next(
                (
                    m.text
                    for m in reversed(state.get("messages", ()))
                    if isinstance(m, AIMessage) and not m.tool_calls
                ),
                "",
            )
            files["/final_answer.md"] = create_file_data(latest_answer)
            receipts = tool_receipts_loader() if tool_receipts_loader is not None else []
            index_entries: list[Row] = []
            for idx, rec in enumerate(receipts, start=1):
                seq_num = int(rec.get("seq") or idx)
                safe = re.sub(r"[^A-Za-z0-9_-]+", "_", str(rec.get("tool") or "tool"))[:48]
                file_path = f"/tool_receipts/{seq_num:04d}_{safe}.json"
                index_entries.append(
                    {
                        "seq": seq_num,
                        "tool": rec.get("tool"),
                        "status": rec.get("status"),
                        "path": file_path,
                    }
                )
                files[file_path] = create_file_data(
                    json.dumps(rec, ensure_ascii=False, indent=2)
                )
            files["/tool_receipts/index.json"] = create_file_data(
                json.dumps(index_entries, ensure_ascii=False, indent=2)
            )
            return {"files": files}

        grader_mw: list[AgentMiddleware[Any, Any, Any]] = [
            *(
                [
                    TelemetryToolMiddleware(
                        telemetry,
                        stage="grader",
                        wire_to_logical=wire_to_logical,
                    )
                ]
                if telemetry is not None
                else []
            ),
            grader_budget_notice,
        ]
        middleware.append(
            RubricMiddleware(
                model=grader_model,
                system_prompt=GRADER_SYSTEM_PROMPT + _GRADER_FS_HINT,
                max_iterations=2,
                tools=readonly_fs_tools,
                grader_middleware=grader_mw,
                grader_state_schema=FilesystemState,
                build_grader_state=build_grader_state,
                on_evaluation=on_rubric_evaluation,
            )
        )

    main_allowed_eager_wires = frozenset(
        {
            *main_sys,
            *(t.name for t in tools if t.name not in main_legacy_bare),
        }
    )
    middleware.append(
        _ScopeToolFilterMiddleware(
            allowed_eager_wires=main_allowed_eager_wires,
            replay_only=replay_only,
            deferred_mcp_paths=main_deferred_paths,
            legacy_bare_wires=main_legacy_bare,
            legacy_checkpoint_ai_ids=legacy_checkpoint_ai_ids,
        )
    )

    gp_mounts, gp_denied, gp_ro_set, gp_alts = _scope_mounts_and_alts(
        "main",
        enabled,
        gp_sys,
        skill_mount is not None,
        bool(deferred_mcp),
    )
    gp_disp_enabled = [
        *sorted(gp_sys),
        *(wire_to_logical.get(t, (t, None))[0] for t in enabled),
    ]
    gp_overrides = {t.name: t for t in (gp_extra_system_tools or ())}
    gp_tools = [
        gp_overrides.get(t.name, t)
        for t in tools
        if t.name not in MAIN_ONLY_SYSTEM_TOOLS and t.name != "mention_agent"
    ]
    gp_middleware: list[AgentMiddleware[Any, Any, Any]] = [
        *(
            [
                TelemetryToolMiddleware(
                    telemetry,
                    stage="sub:general-purpose",
                    wire_to_logical=wire_to_logical,
                    subagent_map=subagent_map,
                    read_only_wires=read_only_wires,
                )
            ]
            if telemetry is not None
            else []
        ),
        _make_metered_fs_middleware(
            backend,
            framework_receipt,
            saved_result,
            telemetry=telemetry,
            stage="sub:general-purpose",
            authorized_mounts=gp_mounts,
            denied_globs=gp_denied,
            enabled_tools=gp_disp_enabled,
            read_only_tools=gp_ro_set,
            allowed_system_tools=gp_sys,
            attachments_root=att_clean,
            generated_root=gen_clean,
            file_coordinator=gp_file_coordinator,
        ),
        *(
            [
                WatchdogDecideMiddleware(
                    telemetry,
                    stage="sub:general-purpose",
                    suggested_alternatives=gp_alts,
                ),
                WatchdogActMiddleware(
                    telemetry,
                    stage="sub:general-purpose",
                    budget=budget,
                    is_child=True,
                    is_rerun=is_rerun,
                    suggested_alternatives=gp_alts,
                ),
            ]
            if telemetry is not None
            else []
        ),
        _ChildConversationMiddleware(tuple(getattr(conv, "supplements", ()))),
        *([TodoListMiddleware()] if "write_todos" in gp_sys else []),
        budget_notice,
    ]
    if "compact_conversation" in gp_sys and compact_context is not None:
        gp_summ = create_summarization_middleware(model, backend)
        gp_middleware.extend(
            [
                gp_summ,
                AgentOSCompactMiddleware(
                    gp_summ,
                    store=compact_context[0],
                    run=compact_context[1],
                ),
            ]
        )
    if sources:
        gp_middleware.append(
            OperationDiscovery(
                backend=backend,
                sources=sources,
                tools=deferred_mcp,
                deferred_paths=main_deferred_paths,
            )
        )
    gp_allowed_eager_wires = frozenset(
        {
            *(gp_sys - {"task"}),
            *(t.name for t in gp_tools if t.name not in main_legacy_bare),
        }
    )
    gp_middleware.append(
        _ScopeToolFilterMiddleware(
            allowed_eager_wires=gp_allowed_eager_wires,
            deferred_mcp_paths=main_deferred_paths,
            legacy_bare_wires=main_legacy_bare,
            legacy_checkpoint_ai_ids=legacy_checkpoint_ai_ids,
        )
    )
    all_subagents: list[SubAgent] = [
        {**GENERAL_PURPOSE_SUBAGENT, "tools": gp_tools, "middleware": gp_middleware},
        *(subagents or []),
    ]
    for (
        spec,
        sub_tools,
        sub_perms,
        sub_sources,
        sub_deferred,
        sub_sys,
        sub_legacy_bare,
    ) in prepared_specialists:
        sub_mounts, sub_denied, sub_ro_set, sub_alts = _scope_mounts_and_alts(
            f"sub-{spec.agent_id}",
            spec.enabled,
            sub_sys,
            spec.skill_mount is not None,
            bool(sub_deferred),
        )
        sub_disp_enabled = [
            *sorted(sub_sys),
            *(wire_to_logical.get(t, (t, None))[0] for t in spec.enabled),
        ]
        sub_stage_name = f"sub:{spec.agent_id}"
        sub_mw: list[AgentMiddleware[Any, Any, Any]] = [
            *(
                [
                    TelemetryToolMiddleware(
                        telemetry,
                        stage=sub_stage_name,
                        wire_to_logical=wire_to_logical,
                        subagent_map=subagent_map,
                        read_only_wires=read_only_wires,
                    )
                ]
                if telemetry is not None
                else []
            ),
            _make_metered_fs_middleware(
                backend,
                framework_receipt,
                saved_result,
                telemetry=telemetry,
                stage=sub_stage_name,
                authorized_mounts=sub_mounts,
                denied_globs=sub_denied,
                enabled_tools=sub_disp_enabled,
                read_only_tools=sub_ro_set,
                allowed_system_tools=sub_sys,
                attachments_root=att_clean,
                generated_root=gen_clean,
                file_coordinator=spec.file_coordinator,
            ),
            *(
                [
                    WatchdogDecideMiddleware(
                        telemetry,
                        stage=sub_stage_name,
                        suggested_alternatives=sub_alts,
                    ),
                    WatchdogActMiddleware(
                        telemetry,
                        stage=sub_stage_name,
                        budget=budget,
                        is_child=True,
                        is_rerun=is_rerun,
                        suggested_alternatives=sub_alts,
                    ),
                ]
                if telemetry is not None
                else []
            ),
            _ChildConversationMiddleware(tuple(getattr(conv, "supplements", ()))),
            *([TodoListMiddleware()] if "write_todos" in sub_sys else []),
            budget_notice,
        ]
        if "compact_conversation" in sub_sys and spec.compact_context is not None:
            sub_summ = create_summarization_middleware(spec.model, backend)
            sub_mw.extend(
                [
                    sub_summ,
                    AgentOSCompactMiddleware(
                        sub_summ,
                        store=spec.compact_context[0],
                        run=spec.compact_context[1],
                    ),
                ]
            )
        sub_deferred_paths: dict[str, str] = {}
        if sub_sources:
            sub_deferred_paths = {
                t.name: f"/mcp-tools/sub-{spec.agent_id}/{operation_slug(t.name)}/SKILL.md"
                for t in sub_deferred
            }
            sub_mw.append(
                OperationDiscovery(
                    backend=backend,
                    sources=sub_sources,
                    tools=sub_deferred,
                    deferred_paths=sub_deferred_paths,
                )
            )
        sub_allowed_eager_wires = frozenset(
            {
                *(sub_sys - {"task"}),
                *(t.name for t in sub_tools if t.name not in sub_legacy_bare),
            }
        )
        sub_mw.append(
            _ScopeToolFilterMiddleware(
                allowed_eager_wires=sub_allowed_eager_wires,
                deferred_mcp_paths=sub_deferred_paths,
                legacy_bare_wires=sub_legacy_bare,
                legacy_checkpoint_ai_ids=legacy_checkpoint_ai_ids,
            )
        )
        all_subagents.append(
            {
                "name": spec.subagent_name,
                "description": spec.description,
                "system_prompt": spec.instructions,
                "model": spec.model,
                "tools": sub_tools,
                "permissions": sub_perms,
                "middleware": sub_mw,
            }
        )
    return create_deep_agent(
        model=model,
        system_prompt=instructions,
        tools=tools,
        subagents=all_subagents,
        permissions=permissions,
        checkpointer=checkpointer,
        backend=backend,
        middleware=middleware,
    )
