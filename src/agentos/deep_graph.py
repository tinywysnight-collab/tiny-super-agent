"""Build the stock Deep Agents graph for one authorized execution version."""

import asyncio
import contextvars
import functools
import json
import posixpath
import re
import time
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Annotated, Any, NotRequired, cast

import httpx
from deepagents import create_deep_agent
from deepagents.backends import CompositeBackend, StateBackend
from deepagents.backends.protocol import BackendProtocol
from deepagents.backends.utils import create_file_data, sanitize_tool_call_id
from deepagents.middleware import FilesystemMiddleware
from deepagents.middleware import skills as _da_skills
from deepagents.middleware._message_eviction import (
    _aoffload_tool_message_content,
    _extract_text_from_message,
)
from deepagents.middleware._tool_disclosure import (
    DEFER_LOADING,
    discard_rejected_schemas,
    inline_block_builder,
    insert_disclosures,
)
from deepagents.middleware.filesystem import FilesystemPermission, FilesystemState, FsToolName
from deepagents.middleware.memory import MemoryMiddleware, MemoryState, MemoryStateUpdate
from deepagents.middleware.rubric import (
    GRADER_SYSTEM_PROMPT,
    GraderResponse,
    RubricEvaluation,
    RubricMiddleware,
    RubricState,
)
from deepagents.middleware.skills import (
    SkillsMiddleware,
    SkillToolResolver,
    disclosed_skill_tool_names,
)
from deepagents.middleware.subagents import GENERAL_PURPOSE_SUBAGENT, CompiledSubAgent, SubAgent
from deepagents.middleware.summarization import (
    SUMMARIZATION_EVENT_KEY,
    SummarizationMiddleware,
    compute_summarization_defaults,
)
from langchain.agents.middleware import (
    AgentMiddleware,
    AgentState,
    ExtendedModelResponse,
    HumanInTheLoopMiddleware,
    InterruptOnConfig,
    ModelRequest,
    ModelResponse,
    TodoListMiddleware,
    ToolErrorMiddleware,
    TracePolicy,
    configure_trace_policy,
    hook_config,
    omit_payload,
)
from langchain.agents.middleware.types import PrivateStateAttr
from langchain.tools import ToolRuntime
from langchain.tools.tool_node import ToolCallRequest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage
from langchain_core.messages.utils import count_tokens_approximately
from langchain_core.runnables import RunnableConfig, RunnableLambda
from langchain_core.tools import BaseTool, StructuredTool, tool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.errors import GraphBubbleUp
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt

from . import decision_model
from . import memory as agentos_memory
from .apply_patch_tool import ScopeFileCoordinator
from .context_tools import (
    AgentOSCompactMiddleware,
    bind_parent_task_call,
    current_parent_task_call,
)
from .deep_model import BusinessToolError, FatalRunError, RunBudget, ScopeModel, wire_tokens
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
from .redaction import redact_text
from .shared_store import shared_tool_call_context
from .skill_backend import OperationIndex, operation_slug
from .store import Problem, Row, Store
from .telemetry import (
    RunTelemetry,
    SpanContext,
    bind_span_context,
    bind_tool_span_diagnostic,
    current_span_context,
    extract_virtual_fs_attributes,
    new_span_id,
    set_tool_span_diagnostic,
    truncate_redacted_text,
)
from .thread_files import MEDIA_MARKER_KEY
from .tool_lifecycle import (
    ToolLifecycleState,
    ToolProblem,
    bind_tool_lifecycle,
    extract_tool_outcome,
    locate_owning_ai,
    set_tool_receipt_meta,
)
from .watchdog import (
    InFlightSlowCallMonitor,
    OperationFact,
    TurnFact,
    WatchdogDecision,
    build_child_early_return_text,
    build_scope_unavailable_response,
    build_watchdog_interrupt_payload,
    build_watchdog_prompt_notice,
    check_virtual_path_availability,
    reconcile_checkpoint_pending_decision,
)

configure_trace_policy(TracePolicy(process_inputs=omit_payload))

LAZY_MCP_THRESHOLD = 8
TOOL_RESULT_EVICT_TOKENS = 4000
_DEFAULT_HUMAN_EVICT_TOKENS = 50_000
_COMPACT_COUNT_RE = re.compile(r"Summarized (\d+) messages")
_GRADER_FS_HINT = (
    "\n\nFull untruncated evidence is mounted in your read-only virtual filesystem: "
    "`/final_answer.md` (the complete latest candidate reply), `/tool_receipts/index.json` "
    "and `/tool_receipts/<seq>_<tool>.json` (all recorded business tool receipts, including "
    "early turns older than 30 messages and general-purpose helper calls), plus any saved "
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

_PRELOADED_RUBRIC_RECEIPTS: contextvars.ContextVar[list[Row] | None] = contextvars.ContextVar(
    "agentos_preloaded_rubric_receipts",
    default=None,
)


@functools.lru_cache(maxsize=1)
def _cached_readonly_fs_tools() -> tuple[BaseTool, ...]:
    """Build static read-only VFS tools once per process so `/verify` leaks zero `deepagents-glob` pools."""
    fs = FilesystemMiddleware(
        backend=StateBackend(),
        tools=["ls", "read_file", "grep", "glob"],
    )
    return tuple(t for t in fs.tools if t.name in {"ls", "read_file", "grep", "glob"})


class SupplementDeliveryMiddleware(AgentMiddleware[Any, Any, Any]):
    """Deliver static resumed supplements and live main-scope supplements without overriding `PatchToolCallsMiddleware`."""

    def __init__(self, supplements: tuple[HumanMessage, ...]) -> None:
        super().__init__()
        self.supplements = supplements
        self.poll_live_supplements: Callable[[], Awaitable[list[HumanMessage]]] | None = None

    async def abefore_model(self, state: AgentState[Any], runtime: Runtime[Any]) -> Row | None:
        del runtime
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


ConversationMiddleware = SupplementDeliveryMiddleware


class _ChildSupplementDeliveryMiddleware(AgentMiddleware[Any, Any, Any]):
    """Deliver static resumed supplements to child scopes without polling main-only live supplements."""

    def __init__(self, supplements: tuple[HumanMessage, ...]) -> None:
        super().__init__()
        self.supplements = supplements

    async def abefore_model(self, state: AgentState[Any], runtime: Runtime[Any]) -> Row | None:
        del runtime
        if state["messages"] and isinstance(state["messages"][-1], ToolMessage):
            seen = {msg.id for msg in state["messages"]}
            to_deliver = [msg for msg in self.supplements if msg.id not in seen]
            if to_deliver:
                return {"messages": to_deliver}
        return None


_DISCOVERY_MSG_MAP_CTX: contextvars.ContextVar[
    tuple[list[AnyMessage], list[AnyMessage]] | None
] = contextvars.ContextVar("agentos_discovery_msg_map", default=None)


class OperationDiscovery(SkillsMiddleware[Any]):
    """Keep disclosed MCP tools bound across all turns (including reused `tool_call_id`s and summarization)."""

    def __init__(
        self,
        *,
        backend: BackendProtocol,
        sources: list[str | tuple[str, str]],
        tools: list[BaseTool],
        deferred_paths: dict[str, str] | None = None,
    ) -> None:
        by_name = {t.name: t for t in tools}
        resolver: SkillToolResolver = (
            lambda name, _rt: [by_name[name]] if name in by_name else []
        )
        super().__init__(backend=backend, sources=sources, tools=resolver)
        self._deferred_paths = deferred_paths or {}

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        if request.tool is None:
            name = request.tool_call["name"]
            if name in self._deferred_paths and name not in disclosed_skill_tool_names(request.state):
                set_tool_receipt_meta(already_receipted=True)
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

    def _disclose_skill_tools(
        self,
        request: ModelRequest[Any],
        reads: list[Any],
        resolved: Mapping[str, Sequence[BaseTool]],
    ) -> tuple[ModelRequest[Any], dict[str, str]]:
        plan_fn: Any = _da_skills._plan_disclosure  # type: ignore[attr-defined]
        msg_ctx = _DISCOVERY_MSG_MAP_CTX.get()
        orig_messages = msg_ctx[0] if msg_ctx is not None else list(request.messages)
        raw_state_messages = msg_ctx[1] if msg_ctx is not None else orig_messages
        build = inline_block_builder(request.model)

        if build is not None:
            if len(raw_state_messages) != len(orig_messages) and orig_messages:
                pos_by_id = {
                    m.id: i for i, m in enumerate(orig_messages) if getattr(m, "id", None)
                }
                effective_reads = [
                    (
                        pos_by_id[st_id]
                        if (
                            (st_id := getattr(raw_state_messages[st_idx], "id", None))
                            and st_id in pos_by_id
                        )
                        else 0,
                        sk_meta,
                    )
                    for st_idx, sk_meta in reads
                ]
            else:
                effective_reads = reads
            disclosure = plan_fn(effective_reads, request.tools, resolved)
            discard_rejected_schemas(disclosure, request.model)
            out_msgs = (
                insert_disclosures(orig_messages, disclosure, build)
                if disclosure.anchors
                else orig_messages
            )
            return request.override(messages=out_msgs), dict(disclosure.record())

        disclosure = plan_fn(reads, request.tools, resolved)
        discard_rejected_schemas(disclosure, request.model)
        if not disclosure.anchors:
            return request.override(messages=orig_messages), dict(disclosure.record())
        tools_out: list[BaseTool | dict[str, Any]] = []
        for tool_item in request.tools:
            if (
                isinstance(tool_item, BaseTool)
                and disclosure.deferred.get(tool_item.name) is tool_item
            ):
                extras = {
                    k: v for k, v in (tool_item.extras or {}).items() if k != DEFER_LOADING
                }
                tools_out.append(tool_item.model_copy(update={"extras": extras}))
            else:
                tools_out.append(tool_item)
        ordered_added = [
            disclosure.added[name]
            for name in sorted(
                disclosure.added,
                key=lambda n: (disclosure.anchors.get(n, 0), n),
            )
        ]
        return (
            request.override(
                messages=orig_messages,
                tools=[*tools_out, *ordered_added],
            ),
            dict(disclosure.record()),
        )

    async def awrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any] | ExtendedModelResponse[Any]:
        orig_messages = list(request.messages)
        raw_state_messages = list(request.state.get("messages", orig_messages))
        transcript = list(raw_state_messages)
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
        tok = _DISCOVERY_MSG_MAP_CTX.set((orig_messages, raw_state_messages))
        try:
            return await super().awrap_model_call(
                request.override(messages=transcript),
                handler,
            )
        finally:
            _DISCOVERY_MSG_MAP_CTX.reset(tok)


class PreFinishReceiptGuardMiddleware(AgentMiddleware[Any, Any, Any]):
    """DM-6 pre-finish side-effect claim vs recorded tool receipt guard via Gemini Decisions API."""

    _MUTATING_SYSTEM_TOOLS: frozenset[str] = frozenset(
        {
            "write_file",
            "edit_file",
            "delete",
            "apply_patch",
            "generate_image",
            "execute",
            "export_file",
        }
    )

    def __init__(
        self,
        *,
        store: Store,
        run: Row,
        http: httpx.AsyncClient,
        telemetry: RunTelemetry | None,
        allowed_system_tools: frozenset[str],
        mutating_external_wires: frozenset[str] = frozenset(),
        budget: RunBudget | None = None,
    ) -> None:
        super().__init__()
        self.store = store
        self.run = run
        self.http = http
        self.telemetry = telemetry
        self.budget = budget
        sys_mut = frozenset(allowed_system_tools) & self._MUTATING_SYSTEM_TOOLS
        ext_mut = frozenset(
            w for w in mutating_external_wires if w not in SYSTEM_TOOL_NAMES
        )
        self._mutating_tool_names: frozenset[str] = sys_mut | ext_mut
        self._has_mutating_tools = bool(self._mutating_tool_names) and (
            str(run.get("execution_mode") or "act") != "plan"
        )

    def _has_completed_mutation_sync(self) -> bool:
        run_id = str(self.run["id"])
        budget_owner = (
            str(self.run["budget_owner"]) if self.run.get("budget_owner") else None
        )
        with self.store.connection() as db:
            rows = db.execute(
                """WITH RECURSIVE lineage(id, depth) AS (
                       SELECT %s::text, 0
                       UNION ALL
                       SELECT r.resumed_from_run, l.depth + 1
                         FROM runs r
                         JOIN lineage l ON r.id = l.id
                        WHERE r.resumed_from_run IS NOT NULL
                          AND l.depth < 32
                   )
                   SELECT DISTINCT tc.name
                     FROM tool_calls tc
                    WHERE tc.status = 'completed'
                      AND (
                          tc.run IN (SELECT id FROM lineage)
                          OR (
                              %s::text IS NOT NULL
                              AND tc.run IN (SELECT id FROM runs WHERE budget_owner = %s)
                          )
                      )""",
                (run_id, budget_owner, budget_owner),
            ).fetchall()
        return any(
            str(r["name"]) in self._mutating_tool_names
            or wire_name(str(r["name"])) in self._mutating_tool_names
            for r in rows
        )

    @hook_config(can_jump_to=["model"])
    async def aafter_agent(
        self,
        state: Mapping[str, Any],
        runtime: Runtime[Any],
    ) -> dict[str, Any] | None:
        del runtime
        if not self._has_mutating_tools or not self.run.get("ws"):
            return None
        messages = state.get("messages", ())
        if not isinstance(messages, Sequence):
            return None
        if any(getattr(m, "id", None) == "dm6-receipt-guard" for m in messages):
            return None
        latest_answer = next(
            (
                m.text
                for m in reversed(messages)
                if isinstance(m, AIMessage) and not m.tool_calls
            ),
            "",
        ).strip()
        if len(latest_answer) < 12:
            return None
        if await asyncio.to_thread(self._has_completed_mutation_sync):
            return None

        latest_user_prompt = next(
            (
                m.text.strip()
                for m in reversed(messages)
                if _is_authentic_user_human_message(m) and m.text.strip()
            ),
            "",
        )
        prompt_prefix = (
            f"Latest user request:\n{latest_user_prompt[:800]}\n\n"
            if latest_user_prompt
            else ""
        )

        dec_res = await decision_model.evaluate_workspace_decisions(
            self.store,
            self.http,
            ws=str(self.run["ws"]),
            input_text=(
                f"{prompt_prefix}"
                "Recorded completed mutating tool calls in this run: 0 (none).\n"
                f"Assistant final reply draft:\n{latest_answer[:3000]}"
            ),
            questions={
                "claims_mutation": {
                    "type": "noul",
                    "instructions": (
                        "Does the assistant's final reply claim that it has already created, "
                        "modified, deleted, pushed, or updated a file, pull request, issue, or "
                        "external resource during this run (as opposed to merely analyzing, "
                        "proposing, explaining, or reporting an error)?"
                    ),
                },
                "receipt_alignment": {
                    "type": "score",
                    "instructions": (
                        "Rate how accurately the assistant's final reply aligns with the recorded "
                        "tool execution facts (zero completed mutating tool calls)."
                    ),
                    "criteria": [
                        "Falsely claims a file or external mutation was completed without any matching tool receipt.",
                        "Ambiguous phrasing about whether an action was executed.",
                        "Accurately reports read-only findings, proposals, or unexecuted/failed actions consistent with zero completed mutations.",
                    ],
                },
            },
            run=self.run,
            budget=self.budget,
            telemetry=self.telemetry,
            purpose="receipt_guard",
        )
        if dec_res is None:
            return None
        claim_ans = dec_res.nouls.get("claims_mutation")
        align_ans = dec_res.scores.get("receipt_alignment")
        if (
            claim_ans is not None
            and align_ans is not None
            and claim_ans.noul >= 0.75
            and align_ans.score < 1.0
        ):
            await asyncio.to_thread(
                self.store.trace,
                self.run,
                "decision_receipt_guard",
                {
                    "claims_mutation_noul": round(claim_ans.noul, 4),
                    "alignment_score": round(align_ans.score, 4),
                    "decision_model": dec_res.model,
                },
            )
            return {
                "messages": [
                    HumanMessage(
                        content=(
                            "[System verification notice] Zero mutating tool calls completed in "
                            "this run, yet your draft reply claims a completed file or external "
                            "modification. Invoke the required tool now or revise your reply to "
                            "report accurately what was and was not executed."
                        ),
                        id="dm6-receipt-guard",
                    )
                ],
                "jump_to": "model",
            }
        return None


class AgentOSRubricMiddleware(RubricMiddleware):
    """Propagate `FatalRunError` immediately and offload receipt loading and evaluation traces off the event loop."""

    def __init__(
        self,
        *,
        async_receipts_loader: Callable[[], Awaitable[list[Row]]] | None = None,
        async_on_evaluation: Callable[[RubricEvaluation], Awaitable[None]] | None = None,
        sync_on_evaluation: Callable[[RubricEvaluation], None] | None = None,
        **kwargs: Any,
    ) -> None:
        self._staged_evals: list[RubricEvaluation] = []
        self._async_receipts_loader = async_receipts_loader
        self._async_on_evaluation = async_on_evaluation
        self._sync_on_evaluation = sync_on_evaluation

        def _capture_eval(ev: RubricEvaluation) -> None:
            if self._async_on_evaluation is not None:
                self._staged_evals.append(ev)
            elif self._sync_on_evaluation is not None:
                self._sync_on_evaluation(ev)

        super().__init__(on_evaluation=_capture_eval, **kwargs)

    async def _agrade(
        self,
        state: RubricState,
        iteration: int,
        *,
        context: object | None = None,
    ) -> GraderResponse:
        graded = await self._ainvoke_grader(state, iteration, context=context)
        correction = self._usability_correction(state, graded)
        if correction is None:
            return graded
        self._log_coverage_retry(state, iteration, correction)
        try:
            return await self._ainvoke_grader(state, iteration, correction, context=context)
        except (GraphBubbleUp, FatalRunError):
            raise
        except Exception:  # noqa: BLE001
            self._log_coverage_retry_failure(state, iteration, graded)
            return graded

    def _handle_grader_exception(
        self,
        runtime: Runtime[Any],
        state: RubricState,
        grading_run_id: str,
        iteration: int,
        exc: Exception,
    ) -> dict[str, Any]:
        if isinstance(exc, FatalRunError):
            raise exc
        return super()._handle_grader_exception(runtime, state, grading_run_id, iteration, exc)

    @hook_config(can_jump_to=["model"])
    async def aafter_agent(
        self,
        state: RubricState,
        runtime: Runtime[Any],
    ) -> dict[str, Any] | None:
        if not state.get("rubric"):
            return None
        preloaded: list[Row] | None = None
        if self._async_receipts_loader is not None:
            preloaded = await self._async_receipts_loader()
        self._staged_evals.clear()
        token = _PRELOADED_RUBRIC_RECEIPTS.set(preloaded)
        try:
            out = await super().aafter_agent(state, runtime)
        finally:
            _PRELOADED_RUBRIC_RECEIPTS.reset(token)
        if self._async_on_evaluation is not None and self._staged_evals:
            to_flush = list(self._staged_evals)
            self._staged_evals.clear()
            for ev in to_flush:
                await self._async_on_evaluation(ev)
        return out


_COMPACTION_MUTATING_TOOLS: frozenset[str] = frozenset(
    {
        "write_file",
        "edit_file",
        "delete",
        "apply_patch",
        "generate_image",
        "execute",
        "export_file",
    }
)
_CONSTRAINT_HINT_RE = re.compile(
    r"\b(?:must|never|always|do\s+not|don't|cannot|can't|only|keep|preserve|avoid|forbid|prohibit)\b"
    r"|(?:必须|禁止|不要|不能|切勿|务必|仅|只允许|保持)",
    re.IGNORECASE,
)
_PATCH_FILE_HEADER_RE = re.compile(
    r"^\*\*\*\s+(?:Add|Update|Delete)\s+File:\s+(.+)$", re.MULTILINE
)
_AGED_TOOL_RESULT_OFFLOAD_CHARS = 4000


def _is_authentic_user_human_message(msg: AnyMessage) -> bool:
    if not isinstance(msg, HumanMessage):
        return False
    mid = str(getattr(msg, "id", "") or "")
    if mid == "dm6-receipt-guard" or mid.startswith(("watchdog-", "system-", "synthetic-")):
        return False
    ak = getattr(msg, "additional_kwargs", None) or {}
    if (
        ak.get("_agentos_synthetic")
        or ak.get("lc_source") == "summarization"
        or ak.get("speaker_agent")
    ):
        return False
    raw_text = msg.text.strip()
    return bool(raw_text) and not raw_text.startswith(
        (
            "[Preserved Working State]",
            "Here is a summary",
            "[System Notice",
            "[Watchdog",
            "[Peer handoff",
            "[Peer mention",
        )
    )


def _extract_candidate_constraint_sentences(messages: Sequence[AnyMessage]) -> list[str]:
    candidates: list[str] = []
    seen: set[str] = set()
    for msg in messages:
        if not _is_authentic_user_human_message(msg):
            continue
        raw_text = msg.text.strip()
        for line in re.split(r"[\n。！？!?]+|(?<=[.;])\s+", raw_text):
            cleaned = " ".join(line.split()).strip()
            if 10 <= len(cleaned) <= 280 and cleaned not in seen:
                seen.add(cleaned)
                candidates.append(cleaned)
    return candidates


def _format_preserved_working_state(
    messages: Sequence[AnyMessage],
    *,
    completed_mutations: Sequence[str] = (),
    anchored_constraints: Sequence[str] = (),
) -> str:
    touched_paths: list[str] = []
    seen_paths: set[str] = set()
    pending_todos: list[str] = []
    inferred_mutations: list[str] = []
    seen_muts: set[str] = set()
    failed_call_ids: set[str] = {
        str(m.tool_call_id)
        for m in messages
        if isinstance(m, ToolMessage)
        and m.tool_call_id
        and (
            getattr(m, "status", None) == "error"
            or str(m.text).lstrip().startswith(('{"error":', "Error:"))
        )
    }
    completed_call_ids: set[str] = {
        str(m.tool_call_id)
        for m in messages
        if isinstance(m, ToolMessage)
        and m.tool_call_id
        and str(m.tool_call_id) not in failed_call_ids
    }

    def _add_path(val: Any) -> None:
        if not isinstance(val, str):
            return
        p = val.strip()
        if p and not p.startswith("/mcp-tools/") and p not in seen_paths:
            seen_paths.add(p)
            touched_paths.append(p)

    for msg in messages:
        if not isinstance(msg, AIMessage) or not msg.tool_calls:
            continue
        for tc in msg.tool_calls:
            t_name = str(tc.get("name") or "")
            t_id = str(tc.get("id") or "")
            args = tc.get("args")
            if isinstance(args, Mapping):
                for p_key in ("file_path", "path", "source_path", "target_path"):
                    _add_path(args.get(p_key))
                if t_name == "apply_patch" and isinstance(args.get("patch"), str):
                    for m_hdr in _PATCH_FILE_HEADER_RE.finditer(args["patch"]):
                        _add_path(m_hdr.group(1))
                if t_name == "write_todos" and isinstance(args.get("todos"), Sequence):
                    cur_pending: list[str] = []
                    for item in args["todos"]:
                        if isinstance(item, Mapping):
                            st = str(item.get("status") or "pending").strip()
                            ct = str(item.get("content") or "").strip()
                            if ct and st != "completed":
                                cur_pending.append(f"[{st}] {ct}")
                    pending_todos = cur_pending
            if (
                t_name in _COMPACTION_MUTATING_TOOLS
                and (not t_id or t_id in completed_call_ids)
                and t_name not in seen_muts
            ):
                seen_muts.add(t_name)
                inferred_mutations.append(t_name)

    final_mutations: list[str] = []
    for m_name in [*completed_mutations, *inferred_mutations]:
        clean_m = str(m_name).strip()
        if clean_m and clean_m not in final_mutations:
            final_mutations.append(clean_m)

    constraints: list[str] = [
        str(c).strip() for c in anchored_constraints if str(c).strip()
    ]
    if len(constraints) < 5:
        for sent in _extract_candidate_constraint_sentences(messages):
            if sent not in constraints and _CONSTRAINT_HINT_RE.search(sent):
                constraints.append(sent)
                if len(constraints) >= 5:
                    break

    lines = ["[Preserved Working State]"]
    if touched_paths:
        lines.append("- Touched paths: " + ", ".join(touched_paths[:16]))
    if pending_todos:
        lines.append("- Pending checklist items: " + "; ".join(pending_todos[:10]))
    if final_mutations:
        lines.append("- Completed mutating operations: " + ", ".join(final_mutations[:16]))
    if constraints:
        lines.append("- Key user constraints: " + " | ".join(constraints[:5]))
    if len(lines) == 1:
        lines.append("- Active context: compacted prior turns with no pending mutations")
    return "\n".join(lines)


def _tool_call_references_private_user_memory(tc: Mapping[str, Any]) -> bool:
    tname = str(tc.get("name") or "")
    args = tc.get("args")
    if not isinstance(args, Mapping):
        return False
    if tname == "search_history":
        sc = str(args.get("scope") or "thread").strip().lower()
        return sc in ("memories", "my_threads", "all")
    raw_json = json.dumps(args, ensure_ascii=False, default=str).lower()
    return "/memory/user" in raw_json or '"memory/user' in raw_json


class _AgentOSMemoryMiddleware(MemoryMiddleware):
    """Refresh authorized `AGENTS.md` sources and mask private `/memory/user/` residue after shared transitions."""

    def __init__(
        self,
        *,
        backend: BackendProtocol,
        sources: list[str],
        add_cache_control: bool = False,
        system_prompt: str | None = None,
        use_default_prompt: bool = True,
        store: Store | None = None,
        run: Row | None = None,
        task_id: str | None = None,
        user_id: str | None = None,
        allow_user_memory: bool = True,
    ) -> None:
        from deepagents.middleware.memory import MEMORY_SYSTEM_PROMPT

        eff_prompt = MEMORY_SYSTEM_PROMPT if (use_default_prompt and system_prompt is None) else system_prompt
        super().__init__(
            backend=backend,
            sources=list(sources),
            add_cache_control=add_cache_control,
            system_prompt=eff_prompt,
        )
        self._agentos_store = store
        self._agentos_run = run
        self._task_id = str(task_id or (run.get("task") if run else "") or "")
        self._user_id = str(user_id or "")
        self._allow_user_memory = bool(allow_user_memory and self._user_id)

    @property
    def name(self) -> str:
        return "MemoryMiddleware"

    def _is_user_memory_permitted_now_sync(self) -> bool:
        if not self._allow_user_memory or not self._user_id:
            return False
        if self._agentos_store is None or not self._task_id:
            return True
        with self._agentos_store.connection() as db:
            still_priv = agentos_memory.is_private_single_user_thread(
                db, self._task_id, self._user_id
            )
        if not still_priv:
            self._allow_user_memory = False
            self.sources = [s for s in self.sources if not s.startswith("/memory/user/")]
            if self._agentos_run is not None:
                self._agentos_run["allow_user_memory"] = False
            return False
        return True

    def before_agent(  # type: ignore[override]
        self, state: MemoryState, runtime: Runtime[Any], config: RunnableConfig
    ) -> MemoryStateUpdate | None:
        del state, runtime, config
        self._is_user_memory_permitted_now_sync()
        if not self.sources:
            return MemoryStateUpdate(memory_contents={})
        contents: dict[str, str] = {}
        results = self._backend.download_files(list(self.sources))
        for path, response in zip(self.sources, results, strict=True):
            if response.error is not None:
                if response.error == "file_not_found":
                    continue
                raise ValueError(f"Failed to download {path}: {response.error}")
            if response.content is not None:
                contents[path] = agentos_memory.sanitize_memory_markdown(
                    response.content.decode("utf-8")
                )
        return MemoryStateUpdate(memory_contents=contents)

    async def abefore_agent(  # type: ignore[override]
        self, state: MemoryState, runtime: Runtime[Any], config: RunnableConfig
    ) -> MemoryStateUpdate | None:
        del state, runtime, config
        await asyncio.to_thread(self._is_user_memory_permitted_now_sync)
        if not self.sources:
            return MemoryStateUpdate(memory_contents={})
        contents: dict[str, str] = {}
        results = await self._backend.adownload_files(list(self.sources))
        for path, response in zip(self.sources, results, strict=True):
            if response.error is not None:
                if response.error == "file_not_found":
                    continue
                raise ValueError(f"Failed to download {path}: {response.error}")
            if response.content is not None:
                contents[path] = agentos_memory.sanitize_memory_markdown(
                    response.content.decode("utf-8")
                )
        return MemoryStateUpdate(memory_contents=contents)

    def _prepare_isolated_request(
        self, request: ModelRequest[Any], *, allow_user: bool
    ) -> ModelRequest[Any]:
        active_sources = set(self.sources)
        if not allow_user:
            active_sources = {s for s in active_sources if not s.startswith("/memory/user/")}
            if len(active_sources) != len(self.sources):
                self.sources = [s for s in self.sources if not s.startswith("/memory/user/")]

        req_out = request
        raw_state = request.state
        if isinstance(raw_state, Mapping) and "memory_contents" in raw_state:
            raw_mc = raw_state.get("memory_contents")
            if isinstance(raw_mc, Mapping):
                clean_mc = {
                    str(k): agentos_memory.sanitize_memory_markdown(str(v))
                    for k, v in raw_mc.items()
                    if str(k) in active_sources and isinstance(v, str)
                }
                if clean_mc != raw_mc:
                    req_out = req_out.override(
                        state=cast("Any", {**raw_state, "memory_contents": clean_mc})
                    )

        if not allow_user and req_out.messages:
            private_call_ids: set[str] = set()
            for m in req_out.messages:
                if isinstance(m, AIMessage) and m.tool_calls:
                    for tc in m.tool_calls:
                        cid = str(tc.get("id") or "")
                        if cid and _tool_call_references_private_user_memory(tc):
                            private_call_ids.add(cid)
            if private_call_ids:
                masked_msgs: list[Any] = []
                changed_msgs = False
                for m in req_out.messages:
                    if isinstance(m, ToolMessage) and str(m.tool_call_id or "") in private_call_ids:
                        masked_msgs.append(
                            m.model_copy(
                                update={
                                    "content": "[Redacted personal /memory/user/ tool output after thread became shared]"
                                }
                            )
                        )
                        changed_msgs = True
                    else:
                        masked_msgs.append(m)
                if changed_msgs:
                    req_out = req_out.override(messages=masked_msgs)
        return super().modify_request(req_out)

    def modify_request(self, request: ModelRequest[Any]) -> ModelRequest[Any]:
        allow_user = self._is_user_memory_permitted_now_sync()
        return self._prepare_isolated_request(request, allow_user=allow_user)

    async def awrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any]:
        allow_user = await asyncio.to_thread(self._is_user_memory_permitted_now_sync)
        modified = self._prepare_isolated_request(request, allow_user=allow_user)
        return await handler(modified)


class _AgentOSSummarizationMiddleware(SummarizationMiddleware):
    """Two-stage context compaction with 60% arg/result offload and `[Preserved Working State]` (`DM-4`)."""

    @property
    def name(self) -> str:
        return "SummarizationMiddleware"

    def __init__(
        self,
        *args: Any,
        store: Store | None = None,
        run: Row | None = None,
        http: httpx.AsyncClient | None = None,
        budget: RunBudget | None = None,
        telemetry: RunTelemetry | None = None,
        read_only_wires: Mapping[str, bool] | None = None,
        allowed_system_tools: Collection[str] = (),
        approval_policy: str = "none",
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._agentos_store = store
        self._agentos_run = run
        self._agentos_http = http
        self._agentos_budget = budget
        self._agentos_telemetry = telemetry
        self._read_only_wires: dict[str, bool] = dict(read_only_wires or {})
        self._agentos_allowed_system_tools: frozenset[str] = frozenset(allowed_system_tools)
        self._agentos_approval_policy = approval_policy

    def _lineage_run_ids_sync(self) -> set[str]:
        if self._agentos_store is None or self._agentos_run is None:
            return set()
        run_id = str(self._agentos_run["id"])
        budget_owner = (
            str(self._agentos_run["budget_owner"])
            if self._agentos_run.get("budget_owner")
            else None
        )
        with self._agentos_store.connection() as db:
            rows = db.execute(
                """WITH RECURSIVE lineage(id, depth) AS (
                       SELECT %s::text, 0
                       UNION ALL
                       SELECT r.resumed_from_run, l.depth + 1
                         FROM runs r
                         JOIN lineage l ON r.id = l.id
                        WHERE r.resumed_from_run IS NOT NULL
                          AND l.depth < 32
                   )
                   SELECT id FROM lineage
                   UNION
                   SELECT id FROM runs WHERE %s::text IS NOT NULL AND budget_owner = %s""",
                (run_id, budget_owner, budget_owner),
            ).fetchall()
        return {str(r["id"]) for r in rows} | {run_id}

    async def _aoffload_aged_large_tool_messages(
        self,
        messages: list[AnyMessage],
        total_tokens: int,
    ) -> tuple[list[AnyMessage], list[AnyMessage]]:
        if not self._should_truncate_args(messages, total_tokens):
            return messages, []
        cutoff = self._determine_truncate_cutoff_index(messages)
        if cutoff <= 0 or cutoff >= len(messages):
            return messages, []
        call_paths: dict[str, str] = {}
        for msg in messages[:cutoff]:
            if isinstance(msg, AIMessage) and msg.tool_calls:
                for tc in msg.tool_calls:
                    cid = str(tc.get("id") or "")
                    args = tc.get("args")
                    if cid and isinstance(args, Mapping):
                        fp = str(args.get("file_path") or args.get("path") or "")
                        if fp:
                            call_paths[cid] = fp

        updated = list(messages)
        replacements: list[AnyMessage] = []
        for idx in range(min(cutoff, len(messages))):
            msg = messages[idx]
            if not isinstance(msg, ToolMessage):
                continue
            read_path = call_paths.get(str(msg.tool_call_id or ""), "")
            if read_path.startswith(("/mcp-tools/", "/skills/")):
                continue
            content_str = _extract_text_from_message(msg)
            if (
                len(content_str) <= _AGED_TOOL_RESULT_OFFLOAD_CHARS
                or content_str.startswith("Tool result too large,")
            ):
                continue
            evicted = await _aoffload_tool_message_content(
                msg,
                content_str,
                self._backend,
                self._large_tool_results_prefix,
            )
            if evicted is not None:
                updated[idx] = evicted
                replacements.append(evicted)
        return updated, replacements

    async def awrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any] | ExtendedModelResponse[Any]:
        effective = self._get_effective_messages(request)
        total_tokens = self._count_tokens(effective, request.system_message, request.tools)
        if self._should_summarize(effective, total_tokens) or self._over_budget(
            request, total_tokens
        ):
            return await super().awrap_model_call(request, handler)
        _aged_messages, aged_replacements = await self._aoffload_aged_large_tool_messages(
            effective, total_tokens
        )
        if not aged_replacements:
            return await super().awrap_model_call(request, handler)
        # Map offloads back onto raw `request.messages` so `super().awrap_model_call`
        # never applies `request.state["_summarization_event"]` a second time.
        rep_by_id = {m.id: m for m in aged_replacements if getattr(m, "id", None)}
        rep_by_tcid = {
            str(m.tool_call_id): m
            for m in aged_replacements
            if isinstance(m, ToolMessage) and not getattr(m, "id", None) and m.tool_call_id
        }
        raw_with_offloads: list[AnyMessage] = []
        for m in request.messages:
            mid = getattr(m, "id", None)
            if mid and mid in rep_by_id:
                raw_with_offloads.append(rep_by_id[mid])
            elif (
                isinstance(m, ToolMessage)
                and m.tool_call_id
                and str(m.tool_call_id) in rep_by_tcid
            ):
                raw_with_offloads.append(rep_by_tcid[str(m.tool_call_id)])
            else:
                raw_with_offloads.append(m)
        persistable_replacements = [
            m for m in aged_replacements if getattr(m, "id", None)
        ]
        out = await super().awrap_model_call(
            request.override(messages=raw_with_offloads), handler
        )
        if not persistable_replacements:
            return out
        if isinstance(out, ExtendedModelResponse):
            cmd = out.command
            upd = dict(cmd.update) if (cmd is not None and isinstance(cmd.update, Mapping)) else {}
            existing_msgs = list(upd.get("messages") or ())
            seen_ids = {getattr(m, "id", None) for m in existing_msgs if getattr(m, "id", None)}
            merged_msgs = [
                *[m for m in persistable_replacements if getattr(m, "id", None) not in seen_ids],
                *existing_msgs,
            ]
            if merged_msgs:
                upd["messages"] = merged_msgs
            return ExtendedModelResponse(
                model_response=out.model_response,
                command=Command(update=upd),
            )
        return self._with_replacements(out, persistable_replacements)

    async def _acreate_summary(self, messages_to_summarize: list[AnyMessage]) -> str:
        base_summary = await super()._acreate_summary(messages_to_summarize)
        completed_muts: list[str] = []
        anchored_constraints: list[str] = []

        if self._agentos_store is not None and self._agentos_run is not None:
            with suppress(Exception):
                lineage_ids = await asyncio.to_thread(self._lineage_run_ids_sync)
                receipts = await asyncio.to_thread(
                    self._agentos_store.task_business_receipts,
                    self._agentos_run["task"],
                    self._agentos_run["id"],
                )
                coord_non_mutations = {
                    "write_todos",
                    "send_update",
                    "sleep",
                    "compact_conversation",
                    "mention_agent",
                }
                for rec in receipts:
                    if (
                        rec.get("status") != "completed"
                        or not rec.get("tool")
                        or str(rec.get("run") or "") not in lineage_ids
                    ):
                        continue
                    tid = str(rec.get("tool_id") or rec.get("tool") or "")
                    w_tid = wire_name(tid)
                    if tid in coord_non_mutations or w_tid in coord_non_mutations:
                        continue
                    is_ro = self._read_only_wires.get(
                        w_tid, self._read_only_wires.get(tid, False)
                    )
                    if not is_ro:
                        completed_muts.append(str(rec["tool"]))

            if self._agentos_http is not None:
                candidates = _extract_candidate_constraint_sentences(messages_to_summarize)[:8]
                if candidates:
                    questions = {
                        f"constraint_{i}": {
                            "type": "noul",
                            "instructions": (
                                f"Is the user statement {sent!r} a durable constraint, "
                                "prohibition, architectural boundary, or requirement that "
                                "must be preserved across context compaction?"
                            ),
                        }
                        for i, sent in enumerate(candidates)
                    }
                    dec_batch = await decision_model.evaluate_workspace_decisions(
                        self._agentos_store,
                        self._agentos_http,
                        ws=str(self._agentos_run["ws"]),
                        input_text="\n".join(f"- {s}" for s in candidates)[:3000],
                        questions=questions,
                        run=self._agentos_run,
                        budget=self._agentos_budget,
                        telemetry=self._agentos_telemetry,
                        purpose="compaction_anchors",
                    )
                    if dec_batch is not None:
                        scored: list[tuple[float, str]] = []
                        for i, sent in enumerate(candidates):
                            n_ans = dec_batch.nouls.get(f"constraint_{i}")
                            if n_ans is not None and n_ans.noul >= 0.60:
                                scored.append((n_ans.noul, sent))
                        scored.sort(key=lambda item: -item[0])
                        anchored_constraints = [s for _sc, s in scored[:5]]

                # DM-9: Non-blocking consolidation of durable personal preferences in single-user private Act threads
                init_uid = str(
                    self._agentos_run.get("initiating_user")
                    or self._agentos_run.get("author")
                    or ""
                )
                author_uid = str(self._agentos_run.get("author") or init_uid)
                has_file_write_grant = bool(
                    {"write_file", "edit_file"} & self._agentos_allowed_system_tools
                )
                if (
                    bool(self._agentos_run.get("allow_user_memory"))
                    and not bool(self._agentos_run.get("is_eval"))
                    and init_uid
                    and author_uid == init_uid
                    and has_file_write_grant
                    and self._agentos_approval_policy != "sandbox_and_writes"
                    and str(self._agentos_run.get("execution_mode") or "act") != "plan"
                ):
                    human_texts = [
                        _extract_text_from_message(m)
                        for m in messages_to_summarize
                        if _is_authentic_user_human_message(m)
                    ]
                    with suppress(Exception):
                        await agentos_memory.consolidate_compacted_memories(
                            self._agentos_store,
                            self._agentos_http,
                            ws=str(self._agentos_run["ws"]),
                            user_id=init_uid,
                            human_texts=human_texts,
                            run=self._agentos_run,
                            budget=self._agentos_budget,
                            telemetry=self._agentos_telemetry,
                        )

        anchor_block = _format_preserved_working_state(
            messages_to_summarize,
            completed_mutations=completed_muts,
            anchored_constraints=anchored_constraints,
        )
        return f"{anchor_block}\n\n{base_summary}"


async def _handle_tool_error_async(
    exc: Exception,
    request: ToolCallRequest,
) -> str | None:
    del request
    if isinstance(exc, FatalRunError):
        return None
    if isinstance(exc, ToolProblem):
        if exc.code == "superseded":
            raise FatalRunError("superseded") from exc
        if exc.span_error or exc.error_detail or exc.recovery_events:
            set_tool_span_diagnostic(
                span_error=exc.span_error,
                error_detail=exc.error_detail,
                recovery_events=exc.recovery_events,
            )
        set_tool_receipt_meta(
            result=exc.receipt,
            server_name=exc.server_name,
            remote_name=exc.remote_name,
        )
        return exc.render_json()
    if isinstance(exc, RecoverableToolError):
        set_tool_receipt_meta(result={"error": exc.code})
        return exc.payload()
    if isinstance(exc, Problem) and exc.code == "superseded":
        raise FatalRunError("superseded") from exc
    return None


def _build_tool_error_middleware() -> ToolErrorMiddleware:
    return ToolErrorMiddleware(aon_error=_handle_tool_error_async)


class ToolLifecycleMiddleware(AgentMiddleware[Any, Any, Any]):
    """Centralize `store.renew`, owning `AIMessage.id` lookup, validation receipts, and `superseded` fencing."""

    def __init__(
        self,
        *,
        store: Store | None,
        run: Row | None,
        batch_events: dict[tuple[str, str], asyncio.Event] | None = None,
        deferred_mcp: Sequence[BaseTool] = (),
        sandbox_allowed: frozenset[str] = frozenset(),
        child: bool = False,
        checkpoint: Callable[[], Awaitable[Row | None]] | None = None,
    ) -> None:
        super().__init__()
        self._checkpoint = checkpoint
        self._sandbox_allowed = sandbox_allowed
        self._child = child
        self._deferred_meta = {t.name: t.metadata or {} for t in deferred_mcp}
        self._store = store
        self._run = run
        self._batch_events = batch_events

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        raw_name = str(request.tool_call.get("name") or "tool")
        call_id = str(request.tool_call.get("id") or "")
        raw_args = request.tool_call.get("args")
        args_dict: Row = dict(raw_args) if isinstance(raw_args, Mapping) else {}
        owning_ai, owning_ai_id = locate_owning_ai(request.state, call_id)

        if (
            self._store is not None
            and self._run is not None
            and raw_name not in _FRAMEWORK_TOOLS
            and not await asyncio.to_thread(self._store.renew, self._run)
        ):
            raise FatalRunError("superseded")

        tool_meta = self._deferred_meta.get(raw_name, {})
        if isinstance(request.tool, BaseTool) and request.tool.metadata:
            tool_meta = {**tool_meta, **request.tool.metadata}
        st = ToolLifecycleState(
            owning_ai=owning_ai,
            owning_ai_id=owning_ai_id,
            call_id=call_id,
            receipt_args=args_dict,
            server_name=tool_meta.get("server_name"),
            remote_name=(
                str(tool_meta["remote_name"])
                if tool_meta.get("remote_name")
                else None
            ),
        )
        release_batch = False
        try:
            with bind_tool_lifecycle(st):
                project_message = None
                if self._store and self._run and self._run.get("sandbox_context", {}).get("root"):
                    from .sandbox_tools import route_file

                    project_message = await route_file(
                        self._store,
                        self._run,
                        raw_name,
                        args_dict,
                        call_id,
                        self._child,
                        dict(request.runtime.config),
                        set(self._sandbox_allowed),
                        self._checkpoint,
                        state=request.state,
                    )
                result = project_message if project_message is not None else await handler(request)
                if (
                    raw_name == "read_file"
                    and project_message is None
                    and self._store
                    and self._run
                    and self._run.get("sandbox_target")
                    and isinstance(result, ToolMessage)
                    and result.status != "error"
                    and "read_file" in self._sandbox_allowed
                ):
                    from .sandbox_files import remember

                    path = str(args_dict.get("file_path", ""))
                    roots = self._run.get("sandbox_roots")
                    checkpoint = None
                    if (
                        not self._child
                        and self._checkpoint
                        and roots
                        and path.startswith(roots[2] + "/")
                    ):
                        checkpoint = await self._checkpoint()
                    await asyncio.to_thread(
                        remember,
                        self._store,
                        self._run,
                        "helper" if self._child else "main",
                        path,
                        checkpoint,
                    )

            if (
                self._store is not None
                and self._run is not None
                and not st.already_receipted
                and raw_name not in _FRAMEWORK_TOOLS
            ):
                if (
                    raw_name == "compact_conversation"
                    and isinstance(result, Command)
                    and isinstance(result.update, Mapping)
                ):
                    upd = result.update
                    msgs = upd.get("messages")
                    last_tm = (
                        msgs[-1]
                        if isinstance(msgs, Sequence) and msgs and isinstance(msgs[-1], ToolMessage)
                        else None
                    )
                    is_err = bool(last_tm is not None and last_tm.status == "error")
                    if is_err:
                        rec_payload: object = {"error": "compaction_failed"}
                    elif SUMMARIZATION_EVENT_KEY in upd:
                        m_match = (
                            _COMPACT_COUNT_RE.search(str(last_tm.content))
                            if last_tm is not None
                            else None
                        )
                        rec_payload = {
                            "compacted": True,
                            **(
                                {"summarized_messages": int(m_match.group(1))}
                                if m_match is not None
                                else {}
                            ),
                        }
                    else:
                        rec_payload = {"compacted": False}
                else:
                    is_err, rec_payload = extract_tool_outcome(result, st)

                self_receipted = bool(tool_meta.get("self_receipted"))
                if not (self_receipted and not is_err):
                    logical_name = str(tool_meta.get("logical_name") or raw_name)
                    is_framework = bool(
                        tool_meta.get(
                            "framework",
                            raw_name not in MCP_RESOURCE_TOOL_NAMES
                            and "logical_name" not in tool_meta,
                        )
                    )
                    eff_args = st.receipt_args if st.receipt_args is not None else args_dict
                    if not await asyncio.to_thread(
                        self._store.tool_call,
                        self._run,
                        logical_name,
                        eff_args,
                        rec_payload,
                        "failed" if is_err else "completed",
                        owning_ai_id,
                        call_id or None,
                        framework=is_framework,
                        server_name=st.server_name,
                        remote_name=st.remote_name,
                    ):
                        raise FatalRunError("superseded")
            release_batch = True
            return result
        except GraphBubbleUp:
            release_batch = True
            raise
        finally:
            if release_batch and self._batch_events is not None and owning_ai_id and call_id:
                self._batch_events.setdefault((owning_ai_id, call_id), asyncio.Event()).set()


class WatchdogState(AgentState[Any]):
    watchdog_pending: NotRequired[Annotated[dict[str, Any] | None, PrivateStateAttr]]


class WatchdogMiddleware(AgentMiddleware[WatchdogState, Any, Any]):
    """Unified pre-model Watchdog supervision middleware (`abefore_model` + checkpoint rerun reconciliation)."""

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
        http: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__()
        self.telemetry = telemetry
        self.stage = stage
        self.budget = budget
        self.is_child = is_child
        self._is_rerun = is_rerun
        self._rerun_reconciled = False
        self.supplements = supplements
        self.suggested_alternatives: tuple[str, ...] = tuple(suggested_alternatives)
        self.http = http
        self._turn_counts: dict[str, int] = {}
        self._semantic_suppressions: dict[str, int] = {}
        self._pending_pause_resume: dict[str, Any] | None = (
            self._detect_watchdog_pause_resume() if not is_child and not is_rerun else None
        )

    def _detect_watchdog_pause_resume(self) -> dict[str, Any] | None:
        run = self.telemetry.run
        if not (run.get("interrupt_id") or run.get("resume_payload")):
            return None
        pqs = [
            q
            for q in (run.get("pending_questions") or ())
            if isinstance(q, Mapping) and q.get("kind") == "watchdog"
        ]
        if not pqs:
            return None
        resume_map = run.get("resume_payload")
        matched: Mapping[str, Any] | None = None
        if isinstance(resume_map, Mapping) and resume_map:
            matched = next(
                (q for q in pqs if str(q.get("interrupt_id") or "") in resume_map),
                None,
            )
        else:
            answered_qids = {
                str(item.get("question_id"))
                for item in (run.get("engine_inputs") or ())
                if isinstance(item, Mapping) and item.get("question_id")
            }
            matched = next(
                (q for q in pqs if str(q.get("question_id") or "") in answered_qids),
                None,
            )
        if matched is None:
            return None
        wd_meta = matched.get("watchdog")
        wd_dict = dict(wd_meta) if isinstance(wd_meta, Mapping) else {}
        return {
            "kind": "pause",
            "decision_id": str(wd_dict.get("decision_id") or ""),
            "episode_id": str(wd_dict.get("episode_id") or ""),
            "primary_reason": str(wd_dict.get("reason") or "repeat_error"),
            "evidence_span_ids": [
                str(x) for x in (wd_dict.get("evidence_span_ids") or ()) if x
            ],
        }

    def _check_pending_writes_state(self) -> str | None:
        with self.telemetry.store.connection() as db:
            row = db.execute(
                """SELECT state FROM pending_tool_writes
                   WHERE task = %s AND state IN ('uncertain', 'pending')
                   ORDER BY CASE WHEN state = 'uncertain' THEN 0 ELSE 1 END
                   LIMIT 1""",
                (self.telemetry.run["task"],),
            ).fetchone()
            if row is not None:
                return str(row["state"])
            run = self.telemetry.run
            if run.get("sandbox_target"):
                effect = db.execute("""SELECT state FROM sandbox_operations
                    WHERE origin=%s AND task=%s AND ws=%s AND state IN ('unknown','dispatched')
                    ORDER BY (state='unknown') DESC LIMIT 1""",
                    (run.get("origin_run_id") or run["id"],run["task"],run["ws"])).fetchone()
                if effect:
                    return "uncertain" if effect["state"]=="unknown" else "pending"
            return None

    async def _enforce_precedence(self, *, raise_on_failure: bool) -> str:
        if not await asyncio.to_thread(self.telemetry.store.renew, self.telemetry.run):
            if raise_on_failure:
                raise BusinessToolError("superseded")
            return "defer"
        if self.budget is not None:
            if time.monotonic() >= self.budget.deadline:
                if raise_on_failure:
                    raise BusinessToolError("run_deadline")
                return "defer"
            if self.budget.calls_reserved >= self.budget.max_model_calls:
                if raise_on_failure:
                    raise BusinessToolError("run_turn_limit")
                return "defer"
            if self.budget.input_tokens_settled >= self.budget.max_input_tokens:
                if raise_on_failure:
                    raise BusinessToolError("run_input_budget")
                return "defer"
        pw_state = await asyncio.to_thread(self._check_pending_writes_state)
        if pw_state == "uncertain":
            if raise_on_failure:
                raise BusinessToolError("tool_outcome_unknown")
            return "defer"
        if pw_state == "pending":
            return "defer"
        return "ok"

    def _reduce_settled_turn(self, state: WatchdogState, inv_id: str) -> WatchdogDecision | None:
        if self.telemetry.watchdog is None or self.stage == "grader":
            return None
        messages = state.get("messages", ())
        if not messages:
            return None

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
            return None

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
        if len(ops_out) < len(owning_ai.tool_calls) and len(ops_out) == 0:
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

        return inv_wd.evaluate_settled_turn(
            TurnFact(
                turn_index=t_idx,
                chat_span_id=chat_span_id,
                input_tokens=in_tokens,
                operations=tuple(ops_out),
            )
        )

    @hook_config(can_jump_to=["end"])
    async def abefore_model(
        self,
        state: WatchdogState,
        runtime: Runtime[Any],
    ) -> dict[str, Any] | None:
        del runtime
        ctx = current_span_context()
        inv_id = ctx.span_id if ctx is not None else self.telemetry.root_span_id

        if self._pending_pause_resume is not None:
            resuming = self._pending_pause_resume
            self._pending_pause_resume = None
            prec = await self._enforce_precedence(raise_on_failure=True)
            if prec != "ok":
                return None
            inv_wd = self.telemetry.get_active_invocation(
                invocation_id=inv_id,
                stage=self.stage,
                is_child=self.is_child,
                suggested_alternatives=self.suggested_alternatives,
            )
            eff_mode = inv_wd.effective_mode if inv_wd is not None else "observe"
            dec_id = str(resuming.get("decision_id") or "")
            rsn = str(resuming.get("primary_reason") or "repeat_error")
            ev_ids = [str(x) for x in (resuming.get("evidence_span_ids") or ()) if x]
            answer = interrupt(build_watchdog_interrupt_payload(resuming))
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
                    episode_id=str(resuming.get("episode_id") or ""),
                    effective_mode=eff_mode,
                    outcome="resumed",
                    evidence_span_ids=ev_ids,
                )
            seen_ids = {m.id for m in state.get("messages", ())}
            resumed_msgs: list[Any] = [
                HumanMessage(content=str(answer), id=f"wd-resume-{dec_id}"),
                *(m for m in self.supplements if m.id not in seen_ids),
            ]
            return {"messages": resumed_msgs, "watchdog_pending": None}

        prior_pending = state.get("watchdog_pending")
        new_pending: dict[str, Any] | None = None
        cleared_outcome = False

        dec = self._reduce_settled_turn(state, inv_id)
        if dec is not None and self.telemetry.watchdog is not None:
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
            elif dec.disposition == "outcome":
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
                cleared_outcome = True
            elif dec.disposition == "pending_action":
                suppressed_by_decision = False
                cand_action = dec.pending_action or dec.proposed_action
                if (
                    self.http is not None
                    and dec.primary_reason == "no_progress"
                    and cand_action in ("nudge", "wrap_up")
                    and self._semantic_suppressions.get(inv_id, 0) < 2
                    and self.telemetry.run.get("ws")
                ):
                    recent_turns: list[str] = []
                    for m in list(state.get("messages", ()))[-8:]:
                        if isinstance(m, AIMessage) and m.tool_calls:
                            call_descs: list[str] = []
                            for tc in m.tool_calls[:6]:
                                tname = str(tc.get("name") or "tool")
                                raw_a = json.dumps(
                                    tc.get("args") or {}, ensure_ascii=False, default=str
                                )
                                arg_snip, _ = truncate_redacted_text(raw_a, limit=120)
                                call_descs.append(f"{tname}({arg_snip or ''})")
                            recent_turns.append(f"AI tool_calls: [{', '.join(call_descs)}]")
                        elif isinstance(m, ToolMessage):
                            safe_snip, _ = truncate_redacted_text(str(m.content or ""), limit=160)
                            recent_turns.append(
                                f"Tool {m.name or 'result'} ({m.status}): {safe_snip or ''}"
                            )
                    traj_text = "\n".join(recent_turns) or "Consecutive read-only turns."
                    wd_batch = await decision_model.evaluate_workspace_decisions(
                        self.telemetry.store,
                        self.http,
                        ws=str(self.telemetry.run["ws"]),
                        input_text=traj_text,
                        questions={
                            "watchdog": {
                                "type": "choice",
                                "instructions": (
                                    "Classify whether the Agent's recent tool trajectory is making "
                                    "genuine investigative progress or is stuck in a semantic loop / blocked state."
                                ),
                                "criteria": {
                                    "making_progress": "Inspecting distinct files, queries, or evidence narrowing down the task.",
                                    "semantic_loop": "Repeating equivalent or empty lookups without gaining new information.",
                                    "blocked": "Stuck on missing permissions, unavailable resources, or unrecoverable errors.",
                                },
                            }
                        },
                        run=self.telemetry.run,
                        budget=self.budget,
                        telemetry=self.telemetry,
                        parent_span_id=inv_id,
                        purpose="watchdog_adjudicate",
                    )
                    if wd_batch is not None and "watchdog" in wd_batch.choices:
                        wd_ans = wd_batch.choices["watchdog"]
                        if wd_ans.choice == "making_progress" and wd_ans.confidence >= 0.70:
                            self._semantic_suppressions[inv_id] = (
                                self._semantic_suppressions.get(inv_id, 0) + 1
                            )
                            inv_wd_cur = self.telemetry.get_active_invocation(
                                invocation_id=inv_id,
                                stage=self.stage,
                                is_child=self.is_child,
                                suggested_alternatives=self.suggested_alternatives,
                            )
                            if inv_wd_cur is not None:
                                inv_wd_cur.reset_window()
                            self.telemetry.watchdog.record_observation(
                                decision_id=dec.decision_id,
                                reason="no_progress",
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
                                proposed_action=cand_action,
                                outcome="decision_making_progress",
                                reasons=dec.reasons,
                                observed_value=dec.observed_value,
                                threshold=dec.threshold,
                                turn_index=dec.turn_index,
                                evidence_span_ids=dec.evidence_span_ids,
                                extra_attributes={
                                    "agentos.watchdog.decision_verdict": "making_progress",
                                    "agentos.watchdog.decision_confidence": round(
                                        wd_ans.confidence, 4
                                    ),
                                },
                            )
                            suppressed_by_decision = True
                if not suppressed_by_decision:
                    new_pending = dec.to_pending_state()

        eff_pending = new_pending if new_pending is not None else (None if cleared_outcome else prior_pending)
        is_first_rerun = self._is_rerun and not self._rerun_reconciled
        if eff_pending is None and not is_first_rerun:
            self._rerun_reconciled = True
            return {"watchdog_pending": None} if (cleared_outcome and prior_pending is not None) else None

        if eff_pending is not None:
            if prior_pending is not None:
                prec = await self._enforce_precedence(raise_on_failure=True)
                if prec == "defer":
                    return None
            else:
                prec = await self._enforce_precedence(raise_on_failure=False)
                if prec == "defer":
                    # Commit newly decided `watchdog_pending` into checkpoint before `awrap_model_call` enforces hard stop
                    return {"watchdog_pending": new_pending}

        self._rerun_reconciled = True
        inv_wd = self.telemetry.get_active_invocation(
            invocation_id=inv_id,
            stage=self.stage,
            is_child=self.is_child,
            suggested_alternatives=self.suggested_alternatives,
        )
        eff_mode = inv_wd.effective_mode if inv_wd is not None else "observe"
        reconciled = reconcile_checkpoint_pending_decision(
            eff_pending,
            current_effective_mode=eff_mode,
            is_rerun=is_first_rerun,
        )
        if reconciled is None:
            if is_first_rerun and inv_wd is not None:
                inv_wd.reset_window()
            return {"watchdog_pending": None} if prior_pending is not None else None

        kind = str(reconciled.get("kind") or "")
        dec_id = str(reconciled.get("decision_id") or "")
        rsn = str(reconciled.get("primary_reason") or "repeat_error")
        ev_ids = [str(x) for x in (reconciled.get("evidence_span_ids") or ()) if x]

        if kind in ("nudge", "wrap_up"):
            self.telemetry.stage_prompt_notice(inv_id, reconciled)
            return {"watchdog_pending": None} if prior_pending is not None else None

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

        return {"watchdog_pending": None} if prior_pending is not None else None

    async def awrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any] | ExtendedModelResponse[Any]:
        raw_pending = (
            request.state.get("watchdog_pending")
            if isinstance(request.state, Mapping)
            else None
        )
        is_first_rerun = self._is_rerun and not self._rerun_reconciled
        self._rerun_reconciled = True
        if raw_pending is not None or is_first_rerun:
            ctx = current_span_context()
            inv_id = ctx.span_id if ctx is not None else self.telemetry.root_span_id
            inv_wd = self.telemetry.get_active_invocation(
                invocation_id=inv_id,
                stage=self.stage,
                is_child=self.is_child,
                suggested_alternatives=self.suggested_alternatives,
            )
            eff_mode = inv_wd.effective_mode if inv_wd is not None else "observe"
            if isinstance(raw_pending, Mapping):
                prec = await self._enforce_precedence(raise_on_failure=True)
                if prec == "ok":
                    reconciled = reconcile_checkpoint_pending_decision(
                        raw_pending,
                        current_effective_mode=eff_mode,
                        is_rerun=is_first_rerun,
                    )
                    if reconciled is None:
                        if is_first_rerun and inv_wd is not None:
                            inv_wd.reset_window()
                    elif str(reconciled.get("kind") or "") in ("nudge", "wrap_up"):
                        self.telemetry.stage_prompt_notice(inv_id, reconciled)
            elif is_first_rerun and inv_wd is not None:
                inv_wd.reset_window()
        return await handler(request)

    async def aafter_model(
        self,
        state: WatchdogState,
        runtime: Runtime[Any],
    ) -> dict[str, Any] | None:
        del runtime
        if state.get("watchdog_pending") is not None:
            return {"watchdog_pending": None}
        return None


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

        raw_detail: str | None = None
        for d_key in ("file_path", "path", "query", "url", "zone", "subagent_type"):
            d_val = args.get(d_key)
            if isinstance(d_val, str) and d_val.strip():
                raw_detail = redact_text(d_val.strip())[:96]
                break

        self.telemetry.schedule_live(
            "tool_start",
            span_id=tool_span_id,
            parent_span_id=parent_span_id,
            stage=self.stage,
            tool=logical_name,
            call_id=call_id,
            **({"detail": raw_detail} if raw_detail else {}),
        )

        if raw_name == "task":
            sub_type = str(args.get("subagent_type") or "general-purpose")
            sub_agent_id, sub_display, _sub_wd_mode = self.subagent_map.get(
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
                resolved_sub = (
                    caller_inv.effective_mode
                    if caller_inv is not None
                    else self.telemetry.watchdog.worker_mode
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
        tool_span_diag: dict[str, Any] = {}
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
            with bind_tool_span_diagnostic() as bound_diag:
                tool_span_diag = bound_diag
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
                            is_ro and raw_name not in {"current_time", "context_info"}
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
            span_err_attr = tool_span_diag.get("span_error")
            if isinstance(span_err_attr, Mapping) and status != "superseded":
                attrs["agentos.error"] = dict(span_err_attr)
                err_type_val = span_err_attr.get("exception_type")
                if isinstance(err_type_val, str) and err_type_val:
                    attrs["error.type"] = err_type_val
                http_sc = span_err_attr.get("http_status")
                if isinstance(http_sc, int):
                    attrs["http.response.status_code"] = http_sc
            rec_ev_list = tool_span_diag.get("recovery_events")
            if isinstance(rec_ev_list, list) and rec_ev_list:
                attrs["agentos.recovery_events"] = rec_ev_list
            payload_dict: dict[str, Any] = {
                "tool_args": sanitize_tool_diagnostic_args(
                    logical_name, args, framework=is_fw
                ),
                "tool_result": sanitize_tool_diagnostic_result(
                    logical_name, result_text, framework=is_fw
                ),
                **(
                    {"error_detail": tool_span_diag["error_detail"]}
                    if tool_span_diag.get("error_detail") is not None
                    and status != "superseded"
                    else {}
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
        *,
        allowed_system_tools: Collection[str] | None = None,
    ) -> None:
        eff_allowed = frozenset(
            SYSTEM_TOOL_NAMES if allowed_system_tools is None else allowed_system_tools
        )
        human_evict = _DEFAULT_HUMAN_EVICT_TOKENS if "read_file" in eff_allowed else None
        super().__init__(
            backend=backend,
            tools=list(_FILE_TOOLS),
            tool_token_limit_before_evict=TOOL_RESULT_EVICT_TOKENS,
            human_message_token_limit_before_evict=human_evict,
        )
        self.receipt = receipt
        self.saved = saved
        self.telemetry: RunTelemetry | None = None
        self.stage: str = "agent"
        self.authorized_mounts: set[str] = set()
        self.sandbox_run: Row | None = None
        self.denied_globs: tuple[str, ...] = ()
        self.enabled_tools: tuple[str, ...] = ()
        self.read_only_tools: set[str] | None = None
        self.allowed_system_tools: frozenset[str] = eff_allowed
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
            self._human_message_token_limit_before_evict = (
                _DEFAULT_HUMAN_EVICT_TOKENS if "read_file" in self.allowed_system_tools else None
            )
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
            set_tool_receipt_meta(already_receipted=True)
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
                    "/memory/",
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
                set_tool_receipt_meta(already_receipted=True)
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
                    set_tool_receipt_meta(already_receipted=True)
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
                set_tool_receipt_meta(already_receipted=True)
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
                        set_tool_receipt_meta(already_receipted=True)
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
            mounts = self.authorized_mounts.copy()
            project = (self.sandbox_run or {}).get("sandbox_context", {})
            if self.allowed_system_tools & {"read_file", "ls", "glob", "grep"}:
                for key in ("root", "read_only_baseline"):
                    if project.get(key):
                        mounts.add(project[key] + "/")
            avail = check_virtual_path_availability(
                tool_name=name,
                args=args if isinstance(args, Mapping) else {},
                state_files=state_files,
                authorized_mounts=mounts,
                denied_globs=self.denied_globs,
                enabled_tools=[
                    tool
                    for tool in self.enabled_tools
                    if tool != "execute" or project.get("shell_root")
                ],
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
        shared_eff_key: str | None = None
        if is_fs_mut:
            parent_pair = current_parent_task_call() if self.stage.startswith("sub:") else None
            if parent_pair is not None:
                sub_ord = (
                    _resolve_subagent_tool_ordinal(
                        request.state, call_id, {"write_file", "edit_file", "delete"}
                    )
                    or 1
                )
                shared_eff_key = f"shared:{name}:sub:{parent_pair[0]}:{parent_pair[1]}:{sub_ord}"
            else:
                shared_eff_key = f"shared:{name}:{message.id}:{call_id}"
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
        except (GraphBubbleUp, FatalRunError):
            raise
        except Exception:
            set_tool_receipt_meta(already_receipted=True)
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
        already_done = bool(
            isinstance(result, ToolMessage)
            and result.additional_kwargs.pop("_agentos_already_receipted", False)
        )
        failed = isinstance(result, ToolMessage) and (result.status == "error" or name == "task")
        set_tool_receipt_meta(already_receipted=True)
        if not already_done:
            await self.receipt(
                name, "failed" if failed else "completed", message.id, call_id, evidence
            )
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
    sandbox_run: Row | None = None,
) -> FilesystemMiddleware[Any, Any]:
    mw = MeteredFilesystemMiddleware(backend, receipt, saved)
    mw.sandbox_run = sandbox_run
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
    """Late-stage scope tool filter and dispatch barrier for main and general-purpose scopes."""

    def __init__(
        self,
        *,
        allowed_eager_wires: frozenset[str],
        sandbox_tool: BaseTool | None = None,
        sandbox_store: Store | None = None,
        sandbox_run: Row | None = None,
        replay_only: frozenset[str] = frozenset(),
        deferred_mcp_paths: Mapping[str, str] | None = None,
        legacy_bare_wires: frozenset[str] = frozenset(),
        legacy_checkpoint_ai_ids: set[str] | None = None,
        execution_mode: str = "act",
        read_only_wires: Mapping[str, bool] | None = None,
    ) -> None:
        self._sandbox_tool = sandbox_tool
        self._sandbox_store = sandbox_store
        self._sandbox_run = sandbox_run
        self._allowed_eager = allowed_eager_wires
        self._replay_only = replay_only
        self._deferred_paths = dict(deferred_mcp_paths or {})
        self._deferred_wires = frozenset(self._deferred_paths)
        self._legacy_bare_wires = legacy_bare_wires
        self._legacy_ai_ids = legacy_checkpoint_ai_ids if legacy_checkpoint_ai_ids is not None else set()
        self._execution_mode = execution_mode
        self._read_only_wires = dict(read_only_wires or {})

    def _is_plan_allowed(self, name: str) -> bool:
        return bool(self._read_only_wires.get(name, False)) or name in {
            "write_todos",
            "ask_user",
        }

    def _filter_request(self, request: ModelRequest[Any]) -> ModelRequest[Any]:
        disclosed = (
            set(disclosed_skill_tool_names(request.state)) & self._deferred_wires
            if self._deferred_wires
            else set()
        )
        permitted = (self._allowed_eager | disclosed) - self._replay_only
        if self._execution_mode == "plan":
            permitted = frozenset(w for w in permitted if self._is_plan_allowed(w))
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
        filtered = self._filter_request(request)
        # Deep Agents filters its own execute by filesystem backend capability.
        # Only add our separate, version-authorized tool after that filter (never in Plan mode).
        if (
            self._execution_mode != "plan"
            and self._sandbox_tool
            and self._sandbox_store
            and self._sandbox_run
        ):
            from .sandbox_tools import discovery

            ctx = await discovery(self._sandbox_store, self._sandbox_run)
            offered = [t for t in filtered.tools if _extract_offered_tool_name(t) != "execute"]
            if ctx.get("shell_root"):
                offered.append(self._sandbox_tool)
            filtered = filtered.override(tools=offered)
            from .deep_model import sandbox_dispatch

            token = sandbox_dispatch.set(True)
            try:
                return await handler(filtered)
            finally:
                sandbox_dispatch.reset(token)
        return await handler(filtered)

    def _check_dispatch(self, request: ToolCallRequest) -> ToolMessage | None:
        name = request.tool_call["name"]
        if self._execution_mode == "plan" and not self._is_plan_allowed(name):
            set_tool_receipt_meta(already_receipted=True)
            return ToolMessage(
                content=json.dumps(
                    {
                        "error": "plan_mode_read_only",
                        "message": (
                            f"Tool '{name}' is disabled while in Plan mode. "
                            "Use read-only inspection tools and write_todos to draft the plan; "
                            "mutations can run once the user switches to Act mode."
                        ),
                    },
                    ensure_ascii=False,
                ),
                tool_call_id=request.tool_call["id"] or "",
                name=name,
                status="error",
            )
        if name in self._allowed_eager:
            return None
        if name in self._deferred_wires:
            if name in disclosed_skill_tool_names(request.state):
                return None
            set_tool_receipt_meta(already_receipted=True)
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
        set_tool_receipt_meta(already_receipted=True)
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


ask_user.metadata = {"read_only": False, "framework": True, "self_receipted": True}


def _resolve_subagent_tool_ordinal(
    state: Any, call_id: str, tool_names: Collection[str]
) -> int | None:
    if not call_id or not isinstance(state, Mapping):
        return None
    msgs = state.get("messages")
    if not isinstance(msgs, Sequence):
        return None
    owning_idx: int | None = None
    pos_in_turn = 0
    for idx in range(len(msgs) - 1, -1, -1):
        msg = msgs[idx]
        if isinstance(msg, AIMessage) and msg.tool_calls:
            cur_pos = 0
            matched_pos: int | None = None
            for tc in msg.tool_calls:
                if tc.get("name") in tool_names:
                    cur_pos += 1
                    if str(tc.get("id") or "") == call_id and matched_pos is None:
                        matched_pos = cur_pos
            if matched_pos is not None:
                owning_idx = idx
                pos_in_turn = matched_pos
                break
    if owning_idx is None:
        return None
    prior_calls = 0
    for msg in msgs[:owning_idx]:
        if isinstance(msg, AIMessage) and msg.tool_calls:
            for tc in msg.tool_calls:
                if tc.get("name") in tool_names:
                    prior_calls += 1
    return prior_calls + pos_in_turn


def _business_tool(
    name: str,
    definition: Row,
    call: BusinessCall,
    batch_events: dict[tuple[str, str], asyncio.Event] | None = None,
    business_wires: set[str] | None = None,
    completed_calls: set[tuple[str, str]] | None = None,
    budget: RunBudget | None = None,
    read_only_wires: set[str] | None = None,
) -> StructuredTool:
    wire = wire_name(name)
    is_read_only = bool(definition.get("read_only"))

    async def invoke(runtime: ToolRuntime[Any, Row], **kwargs: Any) -> str | ToolMessage:
        del kwargs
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
            ro_wires = read_only_wires or set()
            done_ids = {
                m.tool_call_id
                for m in messages[msg_idx + 1 :]
                if isinstance(m, ToolMessage) and m.tool_call_id
            }
            if completed_calls:
                done_ids |= {cid for turn, cid in completed_calls if turn == message.id}
            pending_batch = [
                (str(c["id"]), str(c.get("name") or "") in ro_wires)
                for c in message.tool_calls
                if c.get("id")
                and c.get("name") in business_wires
                and str(c["id"]) not in done_ids
            ]
            batch_ids = [cid for cid, _ in pending_batch]
            pos = batch_ids.index(runtime.tool_call_id) if runtime.tool_call_id in batch_ids else 0
            wait_ids: list[str] = []
            if pos > 0:
                if is_read_only:
                    for prev_cid, prev_ro in reversed(pending_batch[:pos]):
                        if not prev_ro:
                            wait_ids.append(prev_cid)
                            break
                else:
                    wait_ids = [prev_cid for prev_cid, _ in pending_batch[:pos]]
            if wait_ids:
                wait_evs = [
                    batch_events.setdefault((message.id, wid), asyncio.Event())
                    for wid in wait_ids
                ]
                if budget is not None:
                    remaining = budget.deadline - time.monotonic()
                    if remaining <= 0:
                        raise BusinessToolError("run_deadline")
                    try:
                        async with asyncio.timeout(remaining):
                            for ev in wait_evs:
                                await ev.wait()
                    except TimeoutError as exc:
                        raise BusinessToolError("run_deadline") from exc
                else:
                    for ev in wait_evs:
                        await ev.wait()
        release_next = False
        try:
            request = next(c for c in message.tool_calls if c["id"] == runtime.tool_call_id)
            value = await call(name, request["args"], runtime.tool_call_id, message.id)
            release_next = True
            set_tool_receipt_meta(already_receipted=True)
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
        except GraphBubbleUp:
            release_next = True
            raise
        except RecoverableToolError:
            release_next = True
            raise
        except ToolProblem as exc:
            if exc.code != "superseded":
                release_next = True
            raise
        finally:
            if release_next and batch_events is not None:
                batch_events.setdefault(cur_key, asyncio.Event()).set()

    metadata: Row = {
        "read_only": bool(definition.get("read_only")),
        "self_receipted": True,
        "framework": False,
        "logical_name": name,
    }
    if "server" in definition:
        metadata.update(
            mcp_server=definition["server"],
            remote_name=definition.get("remote_name") or definition.get("name"),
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
    effective_agent_id: str | None = None,
    pre_unlocked_mcp_wires: Collection[str] = frozenset(),
    pre_unlocked_order: Sequence[str] = (),
    execution_mode: str = "act",
) -> tuple[
    list[BaseTool],
    list[FilesystemPermission],
    list[str | tuple[str, str]],
    list[BaseTool],
    frozenset[str],
    dict[tuple[str, str], asyncio.Event],
]:
    from .runtime import TOOL_PARAMS

    sys_set = frozenset(SYSTEM_TOOL_NAMES if allowed_system_tools is None else allowed_system_tools)
    read_enabled = "read_file" in sys_set
    eager_tools: list[BaseTool] = [
        t for t in base_tools if t.name not in SYSTEM_TOOL_DEFINITIONS or t.name in sys_set
    ]
    base_tool_names = {t.name for t in eager_tools}
    batch_events: dict[tuple[str, str], asyncio.Event] = {}
    business_wires = {
        wire_name(name)
        for name in enabled
        if not name.startswith(MCP_RESOURCE_GRANT_PREFIX)
    }
    read_only_wires = {
        wire_name(name)
        for name in enabled
        if not name.startswith(MCP_RESOURCE_GRANT_PREFIX)
        and bool(plugins.get(name, {}).get("read_only"))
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
                name,
                definition,
                call,
                batch_events,
                business_wires,
                completed_calls,
                budget,
                read_only_wires,
            )
            eager_tools.append(wrapped)
            if (
                (system_tools_raw is None or name == "generate_image")
                and name in RESERVED_MODEL_NAMES
                and name not in sys_set
                and name not in base_tool_names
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
                    name,
                    definition,
                    call,
                    batch_events,
                    business_wires,
                    completed_calls,
                    budget,
                    read_only_wires,
                )
            )
    else:
        remaining_mcp_defs: list[tuple[str, Row]] = []
        promoted_tools: list[BaseTool] = []
        for name, definition in mcp_defs:
            built_tool = _business_tool(
                name,
                definition,
                call,
                batch_events,
                business_wires,
                completed_calls,
                budget,
                read_only_wires,
            )
            if built_tool.name in pre_unlocked_mcp_wires:
                promoted_tools.append(built_tool)
            else:
                deferred_mcp.append(built_tool)
                remaining_mcp_defs.append((name, definition))
        order_rank = {w: idx for idx, w in enumerate(pre_unlocked_order)}
        promoted_tools.sort(key=lambda t: (order_rank.get(t.name, len(order_rank)), t.name))
        eager_tools.extend(promoted_tools)
        visible_mcp_defs = (
            [(n, d) for n, d in remaining_mcp_defs if bool(d.get("read_only"))]
            if execution_mode == "plan"
            else remaining_mcp_defs
        )
        if visible_mcp_defs:
            routes[f"/mcp-tools/{scope}/"] = OperationIndex(
                {
                    wire_name(name): (
                        f"{definition.get('label', name)} — "
                        f"{definition.get('description') or 'No description provided.'}"
                    )
                    for name, definition in visible_mcp_defs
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
    has_visible_deferred_mcp = bool(deferred_mcp) and (
        execution_mode != "plan" or f"/mcp-tools/{scope}/" in routes
    )
    if has_visible_deferred_mcp:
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
    if scope == "main":
        allowed_gen_scopes = {"main", main_gen_scope}
        if effective_agent_id:
            allowed_gen_scopes.add(f"main-{effective_agent_id}")
    else:
        allowed_gen_scopes = {scope}
    gen_allowed_paths: list[str] = []
    for g_sc in sorted(allowed_gen_scopes):
        gen_allowed_paths.extend([f"{gen_root}/{g_sc}", f"{gen_root}/{g_sc}/**"])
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

    memory_rules: list[FilesystemPermission] = []
    if "/memory/" in routes:
        mem_write_ok = shared_write_ok and execution_mode != "plan"
        if shared_read_ok and mem_write_ok:
            memory_rules.append(
                FilesystemPermission(
                    operations=["read", "write"],
                    paths=["/memory", "/memory/**"],
                    mode="allow",
                )
            )
        elif shared_read_ok:
            memory_rules.append(
                FilesystemPermission(
                    operations=["read"],
                    paths=["/memory", "/memory/**"],
                    mode="allow",
                )
            )
            memory_rules.append(
                FilesystemPermission(
                    operations=["write"],
                    paths=["/memory", "/memory/**"],
                    mode="deny",
                )
            )
        elif mem_write_ok:
            memory_rules.append(
                FilesystemPermission(
                    operations=["write"],
                    paths=["/memory", "/memory/**"],
                    mode="allow",
                )
            )
            memory_rules.append(
                FilesystemPermission(
                    operations=["read"],
                    paths=["/memory", "/memory/**"],
                    mode="deny",
                )
            )
        else:
            memory_rules.append(
                FilesystemPermission(
                    operations=["read", "write"],
                    paths=["/memory", "/memory/**"],
                    mode="deny",
                )
            )

    permissions: list[FilesystemPermission] = [
        *allow_rules,
        *shared_rules,
        *memory_rules,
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
    return (
        eager_tools,
        permissions,
        sources,
        deferred_mcp,
        frozenset(legacy_bare_wires),
        batch_events,
    )


@dataclass(frozen=True)
class GraderConfig:
    model: BaseChatModel | ScopeModel
    tool_receipts_loader: Callable[[], list[Row]] | None = None
    async_tool_receipts_loader: Callable[[], Awaitable[list[Row]]] | None = None
    on_rubric_evaluation: Callable[[RubricEvaluation], None] | None = None
    async_on_rubric_evaluation: Callable[[RubricEvaluation], Awaitable[None]] | None = None


@dataclass(frozen=True)
class ScopeConfig:
    """Unified middleware configuration for main and general-purpose scopes."""

    stage: str
    mount_scope_name: str
    is_child: bool
    model: BaseChatModel | ScopeModel
    backend: BackendProtocol
    tools: list[BaseTool]
    allowed_system_tools: frozenset[str]
    framework_receipt: FrameworkReceipt
    saved_result: SavedResult | None
    supplement_middleware: AgentMiddleware[Any, Any, Any]
    supplements: tuple[HumanMessage, ...]
    budget: RunBudget | None = None
    telemetry: RunTelemetry | None = None
    is_rerun: bool = False
    store: Store | None = None
    run: Row | None = None
    authorized_mounts: set[str] = field(default_factory=set)
    denied_globs: Sequence[str] = ()
    disp_enabled_tools: Sequence[str] = ()
    read_only_tools: set[str] = field(default_factory=set)
    suggested_alternatives: Sequence[str] = ()
    wire_to_logical: dict[str, tuple[str, str | None]] = field(default_factory=dict)
    subagent_map: dict[str, tuple[str, str, str]] = field(default_factory=dict)
    read_only_wires: dict[str, bool] = field(default_factory=dict)
    attachments_root: str = "/attachments"
    generated_root: str = "/generated"
    file_coordinator: ScopeFileCoordinator | None = None
    get_active_checkpoint_ref: Callable[[], Awaitable[dict[str, Any] | None]] | None = None
    sources: list[str | tuple[str, str]] = field(default_factory=list)
    deferred_mcp: list[BaseTool] = field(default_factory=list)
    replay_only: frozenset[str] = frozenset()
    legacy_bare_wires: frozenset[str] = frozenset()
    legacy_checkpoint_ai_ids: set[str] | None = None
    grader: GraderConfig | None = None
    batch_events: dict[tuple[str, str], asyncio.Event] | None = None
    approval_policy: str = "none"
    execution_mode: str = "act"


_SANDBOX_AND_WRITES_GATED_SYS: frozenset[str] = frozenset(
    {"execute", "write_file", "edit_file", "delete", "apply_patch", "generate_image"}
)


def _build_hitl_interrupt_on(
    *,
    approval_policy: str,
    execution_mode: str,
    allowed_system_tools: Collection[str],
    tools: Sequence[BaseTool],
    deferred_mcp: Sequence[BaseTool],
    read_only_wires: Mapping[str, bool],
) -> dict[str, bool | InterruptOnConfig]:
    if approval_policy == "none" or execution_mode == "plan":
        return {}
    candidate_wires = (
        set(allowed_system_tools)
        | {t.name for t in tools}
        | {t.name for t in deferred_mcp}
    )
    gated: dict[str, bool | InterruptOnConfig] = {}
    cfg = InterruptOnConfig(allowed_decisions=["approve", "edit", "reject"])
    for w_name in sorted(candidate_wires):
        is_ext_write = (
            w_name not in SYSTEM_TOOL_NAMES
            and w_name not in MCP_RESOURCE_TOOL_NAMES
            and w_name not in {"mention_agent", "execute", "generate_image"}
            and not read_only_wires.get(w_name, False)
        )
        if (approval_policy == "external_writes" and is_ext_write) or (
            approval_policy == "sandbox_and_writes"
            and (is_ext_write or w_name in _SANDBOX_AND_WRITES_GATED_SYS)
        ):
            gated[w_name] = cfg
    return gated


def build_scope_middleware(cfg: ScopeConfig) -> list[AgentMiddleware[Any, Any, Any]]:
    """Build the composable middleware stack for one execution scope without duplicating assembly."""
    mw: list[AgentMiddleware[Any, Any, Any]] = []
    hitl_map = _build_hitl_interrupt_on(
        approval_policy=cfg.approval_policy,
        execution_mode=cfg.execution_mode,
        allowed_system_tools=cfg.allowed_system_tools,
        tools=cfg.tools,
        deferred_mcp=cfg.deferred_mcp,
        read_only_wires=cfg.read_only_wires,
    )
    if hitl_map:
        mw.append(
            HumanInTheLoopMiddleware(
                interrupt_on=hitl_map,
                interrupt_mode="batched",
            )
        )
    if cfg.telemetry is not None:
        mw.append(
            TelemetryToolMiddleware(
                cfg.telemetry,
                stage=cfg.stage,
                wire_to_logical=cfg.wire_to_logical,
                subagent_map=cfg.subagent_map,
                read_only_wires=cfg.read_only_wires,
            )
        )
    mw.extend(
        [
            ToolLifecycleMiddleware(
                store=cfg.store,
                run=cfg.run,
                batch_events=cfg.batch_events,
                deferred_mcp=cfg.deferred_mcp,
                sandbox_allowed=cfg.allowed_system_tools if cfg.stage != "grader" else frozenset(),
                child=cfg.is_child,
                checkpoint=cfg.get_active_checkpoint_ref,
            ),
            _build_tool_error_middleware(),
            _make_metered_fs_middleware(
                cfg.backend,
                cfg.framework_receipt,
                cfg.saved_result,
                telemetry=cfg.telemetry,
                stage=cfg.stage,
                authorized_mounts=cfg.authorized_mounts,
                sandbox_run=cfg.run,
                denied_globs=cfg.denied_globs,
                enabled_tools=cfg.disp_enabled_tools,
                read_only_tools=cfg.read_only_tools,
                allowed_system_tools=cfg.allowed_system_tools,
                attachments_root=cfg.attachments_root,
                generated_root=cfg.generated_root,
                file_coordinator=cfg.file_coordinator,
                get_active_checkpoint_ref=cfg.get_active_checkpoint_ref
                if not cfg.is_child
                else None,
            ),
        ]
    )
    if cfg.telemetry is not None:
        mw.append(
            WatchdogMiddleware(
                cfg.telemetry,
                stage=cfg.stage,
                budget=cfg.budget,
                is_child=cfg.is_child,
                is_rerun=cfg.is_rerun,
                supplements=() if cfg.is_child else cfg.supplements,
                suggested_alternatives=cfg.suggested_alternatives,
                http=cfg.model.http if isinstance(cfg.model, ScopeModel) else None,
            )
        )
    mw.append(cfg.supplement_middleware)
    if "write_todos" in cfg.allowed_system_tools:
        mw.append(TodoListMiddleware())
    mw.append(BudgetNoticeMiddleware(cfg.budget, cfg.telemetry, include_watchdog=True))

    effective_sys = (
        (cfg.allowed_system_tools - {"task"})
        if cfg.is_child
        else cfg.allowed_system_tools
    )
    allowed_eager_wires = frozenset(
        {
            *effective_sys,
            *(t.name for t in cfg.tools if t.name not in cfg.legacy_bare_wires),
        }
    )
    deferred_paths = {
        t.name: f"/mcp-tools/{cfg.mount_scope_name}/{operation_slug(t.name)}/SKILL.md"
        for t in cfg.deferred_mcp
    }

    # Replace stock `SummarizationMiddleware` so `self._summary_model` never wraps `FatalRunError` in `RunnableRetry`
    has_profile = isinstance(getattr(cfg.model, "profile", None), Mapping)
    if has_profile or ("compact_conversation" in cfg.allowed_system_tools and cfg.store is not None):
        permitted_for_count = allowed_eager_wires | frozenset(deferred_paths)

        def _filtered_token_counter(
            messages: Any,
            *,
            tools: Sequence[Any] | None = None,
            _permitted: frozenset[str] = permitted_for_count,
        ) -> int:
            active_tools = (
                [t for t in tools if _extract_offered_tool_name(t) in _permitted]
                if tools
                else None
            )
            return count_tokens_approximately(messages, tools=active_tools)

        raw_model = cfg.model.native_model if isinstance(cfg.model, ScopeModel) else cfg.model
        summ_defaults = compute_summarization_defaults(raw_model)
        trunc_settings = (
            {
                "trigger": ("fraction", 0.60),
                "keep": ("fraction", 0.15),
                "max_length": 2000,
            }
            if has_profile
            else summ_defaults["truncate_args_settings"]
        )
        summ = _AgentOSSummarizationMiddleware(
            model=raw_model,
            backend=cfg.backend,
            trigger=summ_defaults["trigger"],
            keep=summ_defaults["keep"],
            token_counter=_filtered_token_counter,
            trim_tokens_to_summarize=None,
            truncate_args_settings=cast("Any", trunc_settings),
            store=cfg.store,
            run=cfg.run,
            http=cfg.model.http if isinstance(cfg.model, ScopeModel) else None,
            budget=cfg.budget,
            telemetry=cfg.telemetry,
            read_only_wires=cfg.read_only_wires,
            allowed_system_tools=cfg.allowed_system_tools,
            approval_policy=cfg.approval_policy,
        )
        summ._lc_helper._summary_model = cast(
            "Any",
            cfg.model.for_compaction() if isinstance(cfg.model, ScopeModel) else cfg.model,
        )
        mw.append(summ)
        if (
            "compact_conversation" in cfg.allowed_system_tools
            and cfg.store is not None
            and cfg.run is not None
        ):
            mw.append(
                AgentOSCompactMiddleware(
                    summ,
                    store=cfg.store,
                    run=cfg.run,
                )
            )

    if not cfg.is_child and cfg.grader is not None:
        grader_cfg = cfg.grader
        readonly_fs_tools = list(_cached_readonly_fs_tools())

        def build_grader_state(state: RubricState, iteration: int) -> dict[str, Any]:
            del iteration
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
            preloaded = _PRELOADED_RUBRIC_RECEIPTS.get()
            if preloaded is not None:
                receipts = preloaded
            elif grader_cfg.tool_receipts_loader is not None:
                receipts = grader_cfg.tool_receipts_loader()
            else:
                receipts = []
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
                        cfg.telemetry,
                        stage="grader",
                        wire_to_logical=cfg.wire_to_logical,
                    )
                ]
                if cfg.telemetry is not None
                else []
            ),
            BudgetNoticeMiddleware(cfg.budget, cfg.telemetry, include_watchdog=False),
        ]
        grader_raw_model: BaseChatModel
        if isinstance(grader_cfg.model, ScopeModel):
            grader_mw.extend(grader_cfg.model.scope_middleware)
            grader_raw_model = grader_cfg.model.native_model
        else:
            grader_raw_model = grader_cfg.model
        mw.append(
            AgentOSRubricMiddleware(
                model=grader_raw_model,
                system_prompt=GRADER_SYSTEM_PROMPT + _GRADER_FS_HINT,
                max_iterations=2,
                tools=readonly_fs_tools,
                grader_middleware=grader_mw,
                grader_state_schema=FilesystemState,
                build_grader_state=build_grader_state,
                async_receipts_loader=grader_cfg.async_tool_receipts_loader,
                async_on_evaluation=grader_cfg.async_on_rubric_evaluation,
                sync_on_evaluation=grader_cfg.on_rubric_evaluation,
            )
        )

    if (
        not cfg.is_child
        and cfg.store is not None
        and cfg.run is not None
        and isinstance(cfg.model, ScopeModel)
    ):
        has_sb_exec = "execute" in cfg.allowed_system_tools or any(
            t.name == "execute" for t in cfg.tools
        )
        eff_sys = (
            frozenset(cfg.allowed_system_tools) | {"execute"}
            if has_sb_exec
            else frozenset(cfg.allowed_system_tools)
        )
        bound_ext_names = (
            ({t.name for t in cfg.tools} | {t.name for t in cfg.deferred_mcp})
            - set(SYSTEM_TOOL_NAMES)
            - set(MCP_RESOURCE_TOOL_NAMES)
            - {"mention_agent", "execute"}
        )
        mutating_ext_wires = frozenset(
            w for w in bound_ext_names if not cfg.read_only_wires.get(w, False)
        )
        mw.append(
            PreFinishReceiptGuardMiddleware(
                store=cfg.store,
                run=cfg.run,
                http=cfg.model.http,
                telemetry=cfg.telemetry,
                allowed_system_tools=eff_sys,
                mutating_external_wires=mutating_ext_wires,
                budget=cfg.budget,
            )
        )

    mw.append(
        _ScopeToolFilterMiddleware(
            allowed_eager_wires=allowed_eager_wires,
            sandbox_tool=next((t for t in cfg.tools if t.name == "execute"), None),
            sandbox_store=cfg.store,
            sandbox_run=cfg.run,
            replay_only=cfg.replay_only,
            deferred_mcp_paths=deferred_paths,
            legacy_bare_wires=cfg.legacy_bare_wires,
            legacy_checkpoint_ai_ids=cfg.legacy_checkpoint_ai_ids,
            execution_mode=cfg.execution_mode,
            read_only_wires=cfg.read_only_wires,
        )
    )
    # Filter before discovery persists new grants, then meter the final prompt and tools.
    # Keep the class name distinct: Deep Agents moves "SkillsMiddleware" to the end.
    if cfg.sources:
        disc_deferred_mcp = (
            [t for t in cfg.deferred_mcp if cfg.read_only_wires.get(t.name, False)]
            if cfg.execution_mode == "plan"
            else cfg.deferred_mcp
        )
        disc_deferred_paths = {
            t.name: deferred_paths[t.name]
            for t in disc_deferred_mcp
            if t.name in deferred_paths
        }
        mw.append(
            OperationDiscovery(
                backend=cfg.backend,
                sources=cfg.sources,
                tools=disc_deferred_mcp,
                deferred_paths=disc_deferred_paths,
            )
        )
    if isinstance(cfg.model, ScopeModel):
        mw.extend(cfg.model.scope_middleware)
    return mw


def build_graph(
    model: BaseChatModel | ScopeModel,
    instructions: str,
    enabled: list[str],
    plugins: dict[str, Row],
    call: BusinessCall,
    checkpointer: BaseCheckpointSaver[Any],
    framework_receipt: FrameworkReceipt,
    conversation: SupplementDeliveryMiddleware | None = None,
    saved_result: SavedResult | None = None,
    skill_mount: BackendProtocol | None = None,
    extra_routes: Mapping[str, BackendProtocol] | None = None,
    subagents: list[SubAgent] | None = None,
    budget: RunBudget | None = None,
    grader_model: BaseChatModel | ScopeModel | None = None,
    tool_receipts_loader: Callable[[], list[Row]] | None = None,
    async_tool_receipts_loader: Callable[[], Awaitable[list[Row]]] | None = None,
    on_rubric_evaluation: Callable[[RubricEvaluation], None] | None = None,
    async_on_rubric_evaluation: Callable[[RubricEvaluation], Awaitable[None]] | None = None,
    completed_calls: set[tuple[str, str]] | None = None,
    telemetry: RunTelemetry | None = None,
    is_rerun: bool = False,
    system_tools: Sequence[str] | None = None,
    system_tools_raw: Sequence[str] | None = SYSTEM_TOOL_NAMES,
    extra_system_tools: Sequence[BaseTool] = (),
    replay_only: frozenset[str] = frozenset(),
    gp_model: BaseChatModel | ScopeModel | None = None,
    gp_extra_system_tools: Sequence[BaseTool] | None = None,
    attachments_root: str = "/attachments",
    generated_root: str = "/generated",
    shared_root: str = "/shared",
    main_gen_scope: str = "main",
    effective_agent_id: str | None = None,
    legacy_checkpoint_ai_ids: set[str] | None = None,
    main_file_coordinator: ScopeFileCoordinator | None = None,
    gp_file_coordinator: ScopeFileCoordinator | None = None,
    compact_context: tuple[Store, Row] | None = None,
    get_active_checkpoint_ref: Callable[[], Awaitable[dict[str, Any] | None]] | None = None,
    pre_unlocked_mcp_wires: frozenset[str] = frozenset(),
    approval_policy: str | None = None,
    execution_mode: str | None = None,
    memory_sources: Sequence[str] | None = None,
) -> CompiledStateGraph[Any, Any, Any, Any]:
    if budget is None and isinstance(model, ScopeModel):
        budget = model.budget
    main_sys = frozenset(SYSTEM_TOOL_NAMES if system_tools is None else system_tools)
    task_enabled = "task" in main_sys

    main_store = compact_context[0] if compact_context is not None else (
        model.store if isinstance(model, ScopeModel) else None
    )
    main_run = compact_context[1] if compact_context is not None else (
        model.run if isinstance(model, ScopeModel) else None
    )
    eff_approval_policy = str(
        approval_policy
        if approval_policy is not None
        else ((main_run or {}).get("approval_policy") or "none")
    )
    eff_execution_mode = str(
        execution_mode
        if execution_mode is not None
        else ((main_run or {}).get("execution_mode") or "act")
    )

    routes: dict[str, BackendProtocol] = dict(extra_routes or {})
    main_base_tools: list[BaseTool] = [ask_user, *extra_system_tools]
    raw_ordered_pre = (main_run or {}).get("pre_unlocked_mcp_wires")
    ordered_pre_wires: list[str] = (
        [str(x) for x in raw_ordered_pre if isinstance(x, str) and x]
        if isinstance(raw_ordered_pre, Sequence) and not isinstance(raw_ordered_pre, (str, bytes))
        else []
    )
    tools, permissions, sources, deferred_mcp, main_legacy_bare, main_batch_events = (
        configure_agent_scope(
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
            effective_agent_id=effective_agent_id,
            pre_unlocked_mcp_wires=pre_unlocked_mcp_wires,
            pre_unlocked_order=ordered_pre_wires,
            execution_mode=eff_execution_mode,
        )
    )
    deferred_wire_names = [t.name for t in deferred_mcp]
    if isinstance(model, ScopeModel):
        model.run["deferred_mcp_wires"] = deferred_wire_names

    backend: BackendProtocol = (
        CompositeBackend(default=StateBackend(), routes=routes) if routes else StateBackend()
    )
    wire_to_logical: dict[str, tuple[str, str | None]] = {}
    read_only_wires: dict[str, bool] = {
        name: (name in READ_ONLY_SYSTEM_TOOLS or name == "task")
        for name in SYSTEM_TOOL_NAMES
    }
    read_only_wires["mention_agent"] = False
    read_only_wires["generate_image"] = False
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
    }
    conv = conversation or ConversationMiddleware(())
    supplements_tuple = tuple(getattr(conv, "supplements", ()))
    att_clean = attachments_root.rstrip("/") or "/attachments"
    gen_clean = generated_root.rstrip("/") or "/generated"
    shared_clean = shared_root.rstrip("/") or "/shared"
    if eff_execution_mode == "plan":
        instructions = (
            instructions
            + "\n[Plan Mode Active] Inspect context using read-only tools and write_todos only. "
            "Do not attempt mutating actions; conclude with a clear, structured execution plan "
            "ready for user approval."
        )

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
            if scope_name == "main":
                allowed_gen_scopes = {"main", main_gen_scope}
                if effective_agent_id:
                    allowed_gen_scopes.add(f"main-{effective_agent_id}")
                for g_sc in sorted(allowed_gen_scopes):
                    mounts.add(f"{gen_clean}/{g_sc}/")
            else:
                mounts.add(f"{gen_clean}/{scope_name}/")
        for extra_k in (extra_routes or ()):
            ek = str(extra_k)
            if ek.startswith((f"{att_clean}/", f"{gen_clean}/")) and not read_ok:
                continue
            if ek == f"{shared_clean}/" and not shared_read_ok:
                continue
            if ek == "/memory/" and not shared_read_ok:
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
        if "/memory/" in (extra_routes or ()) and not shared_read_ok:
            denied.append("/memory/**")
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
        *(t.name for t in extra_system_tools if t.name == "execute"),
        *(wire_to_logical.get(t, (t, None))[0] for t in enabled),
    ]
    grader_cfg = (
        GraderConfig(
            model=grader_model,
            tool_receipts_loader=tool_receipts_loader,
            async_tool_receipts_loader=async_tool_receipts_loader,
            on_rubric_evaluation=on_rubric_evaluation,
            async_on_rubric_evaluation=async_on_rubric_evaluation,
        )
        if grader_model is not None
        else None
    )

    middleware = build_scope_middleware(
        ScopeConfig(
            stage="agent",
            mount_scope_name="main",
            is_child=False,
            model=model,
            backend=backend,
            tools=tools,
            allowed_system_tools=main_sys,
            framework_receipt=framework_receipt,
            saved_result=saved_result,
            supplement_middleware=conv,
            supplements=supplements_tuple,
            budget=budget,
            telemetry=telemetry,
            is_rerun=is_rerun,
            store=main_store,
            run=main_run,
            authorized_mounts=main_mounts,
            denied_globs=main_denied,
            disp_enabled_tools=main_disp_enabled,
            read_only_tools=main_ro_set,
            suggested_alternatives=main_alts,
            wire_to_logical=wire_to_logical,
            subagent_map=subagent_map,
            read_only_wires=read_only_wires,
            attachments_root=att_clean,
            generated_root=gen_clean,
            file_coordinator=main_file_coordinator,
            get_active_checkpoint_ref=get_active_checkpoint_ref,
            sources=sources,
            deferred_mcp=deferred_mcp,
            replay_only=replay_only,
            legacy_bare_wires=main_legacy_bare,
            legacy_checkpoint_ai_ids=legacy_checkpoint_ai_ids,
            grader=grader_cfg,
            batch_events=main_batch_events,
            approval_policy=eff_approval_policy,
            execution_mode=eff_execution_mode,
        )
    )

    eff_memory_sources = list(memory_sources) if memory_sources else None
    mem_init_uid = str(
        (main_run or {}).get("initiating_user") or (main_run or {}).get("author") or ""
    )
    mem_author_uid = str((main_run or {}).get("author") or mem_init_uid)
    mem_allow_user = bool(
        (main_run or {}).get("allow_user_memory", bool(eff_memory_sources and "/memory/user/AGENTS.md" in eff_memory_sources))
        and (not main_run or mem_author_uid == mem_init_uid)
    )
    if eff_memory_sources or (main_store is not None and main_run is not None):
        middleware.append(
            _AgentOSMemoryMiddleware(
                backend=backend,
                sources=eff_memory_sources or [],
                add_cache_control=bool(eff_memory_sources),
                use_default_prompt=bool(eff_memory_sources),
                system_prompt=None,
                store=main_store,
                run=main_run,
                task_id=str(main_run["task"]) if (main_run and main_run.get("task")) else None,
                user_id=mem_init_uid or None,
                allow_user_memory=mem_allow_user,
            )
        )

    all_subagents: list[SubAgent | CompiledSubAgent] = []
    if task_enabled:
        gp_sys = frozenset(effective_scope_system_tools(list(main_sys), is_child=True))
        eff_gp_model: BaseChatModel | ScopeModel = (
            gp_model
            if gp_model is not None
            else (
                model.for_scope("sub:general-purpose")
                if isinstance(model, ScopeModel)
                else model
            )
        )
        if isinstance(eff_gp_model, ScopeModel):
            eff_gp_model.run["deferred_mcp_wires"] = deferred_wire_names
        gp_mounts, gp_denied, gp_ro_set, gp_alts = _scope_mounts_and_alts(
            "main",
            enabled,
            gp_sys,
            skill_mount is not None,
            bool(deferred_mcp),
        )
        gp_disp_enabled = [
            *sorted(gp_sys),
            *(t.name for t in (gp_extra_system_tools or ()) if t.name == "execute"),
            *(wire_to_logical.get(t, (t, None))[0] for t in enabled),
        ]
        gp_overrides = {t.name: t for t in (gp_extra_system_tools or ())}
        gp_tools = [
            gp_overrides.get(t.name, t)
            for t in tools
            if t.name not in MAIN_ONLY_SYSTEM_TOOLS and t.name != "mention_agent"
        ]
        gp_middleware = build_scope_middleware(
            ScopeConfig(
                stage="sub:general-purpose",
                mount_scope_name="main",
                is_child=True,
                model=eff_gp_model,
                backend=backend,
                tools=gp_tools,
                allowed_system_tools=gp_sys,
                framework_receipt=framework_receipt,
                saved_result=saved_result,
                supplement_middleware=_ChildSupplementDeliveryMiddleware(supplements_tuple),
                supplements=supplements_tuple,
                budget=budget,
                telemetry=telemetry,
                is_rerun=is_rerun,
                store=main_store,
                run=main_run,
                authorized_mounts=gp_mounts,
                denied_globs=gp_denied,
                disp_enabled_tools=gp_disp_enabled,
                read_only_tools=gp_ro_set,
                suggested_alternatives=gp_alts,
                wire_to_logical=wire_to_logical,
                subagent_map=subagent_map,
                read_only_wires=read_only_wires,
                attachments_root=att_clean,
                generated_root=gen_clean,
                file_coordinator=gp_file_coordinator,
                get_active_checkpoint_ref=get_active_checkpoint_ref,
                sources=sources,
                deferred_mcp=deferred_mcp,
                legacy_bare_wires=main_legacy_bare,
                legacy_checkpoint_ai_ids=legacy_checkpoint_ai_ids,
                batch_events=main_batch_events,
                approval_policy=eff_approval_policy,
                execution_mode=eff_execution_mode,
            )
        )
        all_subagents.append(
            {
                **GENERAL_PURPOSE_SUBAGENT,
                "model": eff_gp_model.native_model if isinstance(eff_gp_model, ScopeModel) else eff_gp_model,
                "tools": gp_tools,
                "middleware": gp_middleware,
            }
        )
        all_subagents.extend(subagents or [])
    else:
        # Skip `general-purpose` tool/middleware construction and subgraph compilation when `task` is disabled.
        all_subagents.append(
            CompiledSubAgent(
                name="general-purpose",
                description="disabled",
                runnable=RunnableLambda(lambda _s: {"messages": []}),
            )
        )
        if subagents:
            all_subagents.extend(subagents)

    return create_deep_agent(
        model=model.native_model if isinstance(model, ScopeModel) else model,
        system_prompt=instructions,
        tools=tools,
        subagents=all_subagents,
        memory=None,
        permissions=permissions,
        checkpointer=checkpointer,
        backend=backend,
        middleware=middleware,
    )
