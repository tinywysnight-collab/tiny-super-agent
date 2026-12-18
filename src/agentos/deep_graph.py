"""Build the stock Deep Agents graph for one authorized execution version."""

import asyncio
import hashlib
import json
import re
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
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

from .deep_model import BusinessToolError, FatalRunError, RunBudget, wire_tokens
from .model_connections import DEFAULT_CONTEXT_WINDOW
from .pending_writes import RecoverableToolError
from .skill_backend import OperationIndex, operation_slug
from .store import Row
from .telemetry import (
    RunTelemetry,
    SpanContext,
    bind_span_context,
    current_span_context,
    extract_virtual_fs_attributes,
    new_span_id,
)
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
_FRAMEWORK_TOOLS = {*_FILE_TOOLS, "task", "write_todos"}
_RESERVED = {
    *_FRAMEWORK_TOOLS,
    "read_skill",
    "execute",
    "ask_user",
    "delegate_to_agents",
}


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

    async def abefore_model(self, state: AgentState[Any], runtime: Runtime[Any]) -> Row | None:
        if self.supplements and isinstance(state["messages"][-1], ToolMessage):
            seen = {msg.id for msg in state["messages"]}
            return {"messages": [msg for msg in self.supplements if msg.id not in seen]}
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
        if not messages or not isinstance(messages[-1], ToolMessage):
            return None

        # Walk back past trailing ToolMessages to locate the owning AIMessage
        tool_msgs_by_id: dict[str, ToolMessage] = {}
        owning_ai: AIMessage | None = None
        for idx in range(len(messages) - 1, -1, -1):
            msg = messages[idx]
            if isinstance(msg, ToolMessage):
                if msg.tool_call_id:
                    tool_msgs_by_id[str(msg.tool_call_id)] = msg
            elif isinstance(msg, AIMessage):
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
                with bind_span_context(sub_ctx):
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
                        "tool_args": args,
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
                        "tool_args": args,
                        "tool_result": sub_result_text,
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
            attrs: dict[str, Any] = {
                "gen_ai.tool.name": logical_name,
                "gen_ai.tool.call.id": call_id or None,
                "agentos.tool.wire_name": raw_name,
                "agentos.tool.framework": bool(
                    raw_name in _FRAMEWORK_TOOLS or raw_name == "ask_user"
                ),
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
                        immutable_read=is_ro,
                        is_todo=(raw_name == "write_todos"),
                        is_file_mutation=(raw_name in {"write_file", "edit_file", "delete"}),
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
                                is_todo=(raw_name == "write_todos"),
                                is_file_mutation=(
                                    raw_name in {"write_file", "edit_file", "delete"}
                                ),
                                scope_unavailable_root=unavail_root,
                                is_polling_or_transient=norm2.is_polling_or_transient,
                                target_label=norm2.target_label,
                                outcome_label=norm2.outcome_label,
                            ),
                        )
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
                payload={
                    "tool_args": args,
                    "tool_result": result_text,
                },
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


class MeteredFilesystemMiddleware(FilesystemMiddleware[Any, Any]):
    @property
    def name(self) -> str:
        return "FilesystemMiddleware"

    def __init__(
        self,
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
    ) -> None:
        super().__init__(
            backend=backend,
            tools=_FILE_TOOLS,
            tool_token_limit_before_evict=TOOL_RESULT_EVICT_TOKENS,
        )
        self.receipt = receipt
        self.saved = saved
        self.telemetry = telemetry
        self.stage = stage
        self.authorized_mounts: set[str] = set(authorized_mounts or ())
        self.denied_globs: tuple[str, ...] = tuple(denied_globs)
        self.enabled_tools: tuple[str, ...] = tuple(enabled_tools)
        self.read_only_tools: set[str] | None = (
            set(read_only_tools) if read_only_tools is not None else None
        )

    def configure_watchdog(
        self,
        *,
        telemetry: RunTelemetry | None = None,
        stage: str = "agent",
        authorized_mounts: set[str] | None = None,
        denied_globs: Sequence[str] = (),
        enabled_tools: Sequence[str] = (),
        read_only_tools: set[str] | None = None,
    ) -> None:
        self.telemetry = telemetry
        self.stage = stage
        self.authorized_mounts = set(authorized_mounts or ())
        self.denied_globs = tuple(denied_globs)
        self.enabled_tools = tuple(enabled_tools)
        self.read_only_tools = set(read_only_tools) if read_only_tools is not None else None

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
            and path.startswith((self._large_tool_results_prefix + "/", "/skills/", "/mcp-tools/"))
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
        if (
            name in {"ls", "read_file", "grep", "glob"}
            and self.telemetry is not None
            and self.telemetry.watchdog is not None
        ):
            raw_files = request.state.get("files") if isinstance(request.state, dict) else None
            state_files: Mapping[str, Any] = raw_files if isinstance(raw_files, Mapping) else {}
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
        try:
            result = await super().awrap_tool_call(request, handler)
        except GraphBubbleUp:
            raise
        except Exception:
            await self.receipt(name, "failed", message.id, call_id, evidence)
            raise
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
        )
    return mw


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
        description=definition["description"],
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
) -> tuple[
    list[BaseTool],
    list[FilesystemPermission],
    list[str | tuple[str, str]],
    list[BaseTool],
]:
    from .runtime import TOOL_PARAMS

    eager_tools: list[BaseTool] = list(base_tools)
    batch_events: dict[tuple[str, str], asyncio.Event] = {}
    business_wires = {wire_name(name) for name in enabled}
    mcp_defs: list[tuple[str, Row]] = []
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
        if "server" in definition:
            mcp_defs.append((name, definition))
        else:
            eager_tools.append(
                _business_tool(
                    name, definition, call, batch_events, business_wires, completed_calls, budget
                )
            )

    deferred_mcp: list[BaseTool] = []
    if len(mcp_defs) < LAZY_MCP_THRESHOLD:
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
                wire_name(name): f"{definition.get('label', name)} — {definition['description']}"
                for name, definition in mcp_defs
            }
        )

    sources: list[str | tuple[str, str]] = []
    allow_rules: list[FilesystemPermission] = []
    if skill_mount is not None:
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

    permissions: list[FilesystemPermission] = [
        *allow_rules,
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
    return eager_tools, permissions, sources, deferred_mcp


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
    extra_routes: dict[str, BackendProtocol] | None = None,
    specialists: list[SpecialistDefinition] | None = None,
    subagents: list[SubAgent] | None = None,
    budget: RunBudget | None = None,
    grader_model: BaseChatModel | None = None,
    tool_receipts_loader: Callable[[], list[Row]] | None = None,
    on_rubric_evaluation: Callable[[RubricEvaluation], None] | None = None,
    completed_calls: set[tuple[str, str]] | None = None,
    telemetry: RunTelemetry | None = None,
    is_rerun: bool = False,
) -> CompiledStateGraph[Any, Any, Any, Any]:
    routes: dict[str, BackendProtocol] = dict(extra_routes or {})
    tools, permissions, sources, deferred_mcp = configure_agent_scope(
        scope="main",
        enabled=enabled,
        plugins=plugins,
        call=call,
        base_tools=[ask_user],
        routes=routes,
        skill_mount=skill_mount,
        completed_calls=completed_calls,
        budget=budget,
    )
    prepared_specialists: list[
        tuple[
            SpecialistDefinition,
            list[BaseTool],
            list[FilesystemPermission],
            list[str | tuple[str, str]],
            list[BaseTool],
        ]
    ] = []
    for spec in specialists or ():
        sub_tools, sub_perms, sub_sources, sub_deferred = configure_agent_scope(
            scope=f"sub-{spec.agent_id}",
            enabled=spec.enabled,
            plugins=plugins,
            call=spec.call,
            base_tools=[ask_user],
            routes=routes,
            skill_mount=spec.skill_mount,
            completed_calls=completed_calls,
            budget=budget,
        )
        prepared_specialists.append((spec, sub_tools, sub_perms, sub_sources, sub_deferred))

    backend: BackendProtocol = (
        CompositeBackend(default=StateBackend(), routes=routes) if routes else StateBackend()
    )
    wire_to_logical: dict[str, tuple[str, str | None]] = {}
    read_only_wires: dict[str, bool] = {
        "ls": True,
        "read_file": True,
        "grep": True,
        "glob": True,
        "write_file": False,
        "edit_file": False,
        "delete": False,
        "write_todos": False,
        "task": True,
    }
    for tool_id, tool_def in plugins.items():
        disp = str(tool_def.get("remote_name") or tool_def.get("name") or tool_id)
        srv_disp = str(tool_def["server_name"]) if tool_def.get("server_name") else None
        w_id = wire_name(tool_id)
        wire_to_logical[w_id] = (disp, srv_disp)
        wire_to_logical[tool_id] = (disp, srv_disp)
        ro_flag = bool(tool_def.get("read_only", False))
        read_only_wires[w_id] = ro_flag
        read_only_wires[tool_id] = ro_flag
    from .runtime import TOOL_PARAMS

    for builtin_id in TOOL_PARAMS:
        read_only_wires.setdefault(wire_name(builtin_id), True)
        read_only_wires.setdefault(builtin_id, True)

    subagent_map: dict[str, tuple[str, str, str]] = {
        "general-purpose": ("general-purpose", "general-purpose", "inherit"),
        **{
            spec.subagent_name: (spec.agent_id, spec.display_name, spec.watchdog_mode)
            for spec in (specialists or ())
        },
    }
    budget_notice = BudgetNoticeMiddleware(budget, telemetry, include_watchdog=True)
    grader_budget_notice = BudgetNoticeMiddleware(budget, telemetry, include_watchdog=False)
    conv = conversation or ConversationMiddleware(())

    def _scope_mounts_and_alts(
        scope_name: str,
        scope_enabled: list[str],
        has_skill: bool,
        has_deferred_mcp: bool,
    ) -> tuple[set[str], list[str], set[str], list[str]]:
        mounts: set[str] = set()
        if has_skill:
            mounts.add(f"/skills/{scope_name}/")
        if has_deferred_mcp:
            mounts.add(f"/mcp-tools/{scope_name}/")
        for extra_k in (extra_routes or ()):
            mounts.add(str(extra_k))
        ro_logical: set[str] = set()
        disp_enabled: list[str] = []
        for tid in scope_enabled:
            disp_n = wire_to_logical.get(tid, (tid, None))[0]
            disp_enabled.append(disp_n)
            if read_only_wires.get(tid, False):
                ro_logical.append(disp_n) if isinstance(ro_logical, list) else ro_logical.add(disp_n)
        return mounts, ["/skills/**", "/mcp-tools/**"], ro_logical, sorted(ro_logical)[:4]

    main_mounts, main_denied, main_ro_set, main_alts = _scope_mounts_and_alts(
        "main",
        enabled,
        skill_mount is not None,
        bool(deferred_mcp),
    )
    main_disp_enabled = [wire_to_logical.get(t, (t, None))[0] for t in enabled]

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
                    supplements=conv.supplements,
                    suggested_alternatives=main_alts,
                ),
            ]
            if telemetry is not None
            else []
        ),
        conv,
        TodoListMiddleware(),
        budget_notice,
    ]
    if sources:
        deferred_paths = {
            t.name: f"/mcp-tools/main/{operation_slug(t.name)}/SKILL.md" for t in deferred_mcp
        }
        middleware.append(
            OperationDiscovery(
                backend=backend,
                sources=sources,
                tools=deferred_mcp,
                deferred_paths=deferred_paths,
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
            authorized_mounts=main_mounts,
            denied_globs=main_denied,
            enabled_tools=main_disp_enabled,
            read_only_tools=main_ro_set,
        ),
        *(
            [
                WatchdogDecideMiddleware(
                    telemetry,
                    stage="sub:general-purpose",
                    suggested_alternatives=main_alts,
                ),
                WatchdogActMiddleware(
                    telemetry,
                    stage="sub:general-purpose",
                    budget=budget,
                    is_child=True,
                    is_rerun=is_rerun,
                    suggested_alternatives=main_alts,
                ),
            ]
            if telemetry is not None
            else []
        ),
        conv,
        TodoListMiddleware(),
        budget_notice,
    ]
    if sources:
        deferred_paths = {
            t.name: f"/mcp-tools/main/{operation_slug(t.name)}/SKILL.md" for t in deferred_mcp
        }
        gp_middleware.append(
            OperationDiscovery(
                backend=backend,
                sources=sources,
                tools=deferred_mcp,
                deferred_paths=deferred_paths,
            )
        )
    all_subagents: list[SubAgent] = [
        {**GENERAL_PURPOSE_SUBAGENT, "middleware": gp_middleware},
        *(subagents or []),
    ]
    for spec, sub_tools, sub_perms, sub_sources, sub_deferred in prepared_specialists:
        sub_mounts, sub_denied, sub_ro_set, sub_alts = _scope_mounts_and_alts(
            f"sub-{spec.agent_id}",
            spec.enabled,
            spec.skill_mount is not None,
            bool(sub_deferred),
        )
        sub_disp_enabled = [wire_to_logical.get(t, (t, None))[0] for t in spec.enabled]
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
            conv,
            TodoListMiddleware(),
            budget_notice,
        ]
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
