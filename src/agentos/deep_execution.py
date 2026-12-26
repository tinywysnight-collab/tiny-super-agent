"""Run a bound Agent version on its lease-fenced per-Agent thread checkpoint stream."""

import asyncio
import inspect
import json
import threading
import time
from collections.abc import AsyncGenerator, Awaitable, Callable, Collection, Mapping, Sequence
from contextlib import asynccontextmanager, nullcontext, suppress
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, cast

import httpx
from deepagents.backends.protocol import BackendProtocol
from deepagents.middleware.rubric import RubricEvaluation
from langchain.tools import ToolRuntime
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.channels.delta import DeltaChannel
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
)
from langgraph.checkpoint.postgres import _ainternal
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.serde.types import _DeltaSnapshot
from langgraph.errors import GraphRecursionError
from langgraph.graph.message import _messages_delta_reducer
from langgraph.types import Command, interrupt
from psycopg import AsyncCursor
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool

from . import mcp_connections as mcp
from . import memory as agentos_memory
from . import skills, web_fetch, web_search
from .apply_patch_tool import (
    ScopeFileCoordinator,
    build_apply_patch_tool,
    build_export_file_tool,
    rehydrate_turn_overlay_from_pending_writes,
)
from .context_tools import (
    build_context_info_tool,
    build_mention_agent_tool,
    build_rename_thread_tool,
    build_search_history_tool,
    build_send_update_tool,
    build_sleep_tool,
    build_tool_search_tool,
    team_max_hops,
)
from .decision_model import evaluate_workspace_decisions
from .deep_graph import (
    LAZY_MCP_THRESHOLD,
    BusinessCall,
    ConversationMiddleware,
    build_graph,
    wire_name,
)
from .deep_model import BusinessToolError, FatalRunError, RunBudget, ScopeModel
from .general_tools import (
    SYSTEM_TOOL_NAMES,
    can_mention_peers_for_system_tools,
    current_time_lookup,
    effective_scope_system_tools,
)
from .mcp_resources import build_mcp_resource_tools
from .model_connections import DEFAULT_CONTEXT_WINDOW
from .pending_writes import (
    TERMINAL_WRITE_ERROR_KEY,
    RecoverableToolError,
    args_digest,
    check_existing_write,
    check_existing_write_across_rerun_chain,
    complete_write,
    completed_write_signatures,
    fail_orphaned_writes,
    mark_uncertain,
    missing_required_fields,
    reconcile_cached_write_receipt,
    release_write,
    reserve_write,
    write_keys,
)
from .redaction import redact_value
from .runtime import (
    TOOL_PARAMS,
    ChatModel,
    database_busy,
    execution_instructions,
    run_failure_code,
)
from .shared_store import SharedThreadBackend, resolve_shared_mount_prefix
from .skill_backend import SkillBackend
from .store import Problem, Row, Store, uid
from .telemetry import RunTelemetry, bind_span_context
from .thread_files import (
    ThreadAttachmentsBackend,
    ThreadGeneratedBackend,
    format_attachment_manifest,
    resolve_task_mount_prefixes,
)
from .tool_lifecycle import (
    ToolProblem,
    set_tool_receipt_meta,
    wrap_standalone_lifecycle,
)
from .worker_plugins import PLUGIN_DEADLINE, PluginQueueTimeout

_FATAL_SHARED_MCP_CODES = {
    "invalid_tool",
    "mcp_server_changed",
    "mcp_shared_credential_invalid",
    "mcp_shared_auth_failed",
    "mcp_personal_execution_required",
    "credential_key_missing",
    "credential_key_invalid",
}
_DEFINITE_REJECTION_CODES = {
    "mcp_connection_required",
    "mcp_access_denied",
    "mcp_http_400",
    "mcp_http_422",
    "invalid_tool",
    "action_already_handled",
    "invalid_mcp_url",
    *_FATAL_SHARED_MCP_CODES,
}
_DEFINITE_HTTP_REJECTIONS = {400, 401, 403, 404, 409, 422}


def _load_persisted_turn0_preflight(
    store: Store,
    *,
    task_id: str,
    agent_id: object,
    branch_tid: str,
) -> Row | None:
    eff_agent = str(agent_id) if agent_id else None
    with store.connection() as db:
        rows = db.execute(
            """SELECT e.data
                 FROM run_events e
                 JOIN runs r ON r.id = e.run
                WHERE r.task = %s
                  AND e.kind = 'decision_turn0_preflight'
                  AND (r.agent_id IS NOT DISTINCT FROM %s)
                ORDER BY e.seq DESC
                LIMIT 20""",
            (task_id, eff_agent),
        ).fetchall()
    ordered_wires: list[str] = []
    seen_wires: set[str] = set()
    latest_match: dict[str, Any] | None = None
    for row in rows:
        det = row.get("data")
        if isinstance(det, str):
            with suppress(ValueError):
                det = json.loads(det)
        if isinstance(det, Mapping):
            saved_btid = det.get("branch_thread_id")
            if (not saved_btid or str(saved_btid) == branch_tid) and latest_match is None:
                latest_match = dict(det)
    if latest_match is None:
        return None
    for row in reversed(rows):
        det = row.get("data")
        if isinstance(det, str):
            with suppress(ValueError):
                det = json.loads(det)
        if isinstance(det, Mapping):
            saved_btid = det.get("branch_thread_id")
            if not saved_btid or str(saved_btid) == branch_tid:
                raw_w = det.get("pre_unlocked_mcp_wires")
                if isinstance(raw_w, Sequence) and not isinstance(raw_w, (str, bytes)):
                    for item in raw_w:
                        if isinstance(item, str) and item and item not in seen_wires:
                            seen_wires.add(item)
                            ordered_wires.append(item)
    latest_match["pre_unlocked_mcp_wires"] = ordered_wires
    return latest_match


async def _run_turn0_decision_preflight(
    store: Store,
    chat: ChatModel,
    *,
    run: Row,
    telemetry: RunTelemetry,
    branch_tid: str,
    enabled: Sequence[str],
    plugins: Mapping[str, Row],
    main_read_ok: bool,
    is_checkpoint_resume: bool,
    budget: RunBudget | None = None,
    bound_skills: Sequence[Mapping[str, Any]] = (),
) -> frozenset[str]:
    is_continuation = bool(
        is_checkpoint_resume
        or run.get("interrupt_id")
        or run.get("resume_payload")
        or run.get("peer_resume")
    )
    persisted = await asyncio.to_thread(
        _load_persisted_turn0_preflight,
        store,
        task_id=str(run["task"]),
        agent_id=run.get("agent_id"),
        branch_tid=branch_tid,
    )
    prior_ordered: list[str] = []
    prior_wires: set[str] = set()
    if persisted is not None:
        raw_wires = persisted.get("pre_unlocked_mcp_wires")
        if isinstance(raw_wires, Sequence) and not isinstance(raw_wires, (str, bytes)):
            for w in raw_wires:
                if isinstance(w, str) and w and w not in prior_wires:
                    prior_wires.add(w)
                    prior_ordered.append(w)
        raw_skills = persisted.get("pre_selected_skills")
        saved_eff = persisted.get("reasoning_effort")
        if is_continuation:
            if isinstance(raw_skills, Sequence) and not isinstance(raw_skills, (str, bytes)):
                run["pre_selected_skills"] = [
                    str(s) for s in raw_skills if isinstance(s, str) and s
                ]
            if not run.get("reasoning_effort") and saved_eff in ("low", "medium", "high"):
                run["reasoning_effort"] = str(saved_eff)
            run["pre_unlocked_mcp_wires"] = list(prior_ordered)
            return frozenset(prior_ordered)

    if is_continuation:
        run["pre_unlocked_mcp_wires"] = []
        return frozenset()

    run["pre_selected_skills"] = []

    questions: dict[str, Mapping[str, Any]] = {}
    tool_key_to_wire: dict[str, str] = {}
    skill_key_to_path: dict[str, str] = {}
    if main_read_ok:
        mcp_candidates = [
            (name, plugins[name])
            for name in enabled
            if name in plugins and "server" in plugins[name]
        ]
        if len(mcp_candidates) >= LAZY_MCP_THRESHOLD:
            for idx, (t_name, defn) in enumerate(mcp_candidates[:32]):
                w_name = wire_name(t_name)
                if w_name in prior_wires:
                    continue
                q_key = f"tool_{idx}"
                tool_key_to_wire[q_key] = w_name
                label = str(defn.get("label") or defn.get("remote_name") or t_name)
                desc = str(defn.get("description") or "No description.")[:240]
                questions[q_key] = {
                    "type": "noul",
                    "instructions": (
                        f"Will the agent likely need the MCP tool `{w_name}` "
                        f"({label}: {desc}) to complete the user's request?"
                    ),
                }
        for s_idx, sk in enumerate(list(bound_skills)[:8]):
            sk_name = str(sk.get("name") or "").strip()
            if not sk_name:
                continue
            sk_path = f"/skills/main/{sk_name}/SKILL.md"
            sk_desc = str(sk.get("description") or "Workspace skill procedure.")[:240]
            sq_key = f"skill_{s_idx}"
            skill_key_to_path[sq_key] = sk_path
            questions[sq_key] = {
                "type": "noul",
                "instructions": (
                    f"Will the agent likely need the bound workspace skill `{sk_name}` "
                    f"({sk_desc}) at `{sk_path}` to complete the user's request?"
                ),
            }

    want_effort = bool(run.get("reasoning_enabled", False)) and not run.get("reasoning_effort")
    if want_effort:
        questions["reasoning_effort"] = {
            "type": "choice",
            "instructions": "Select the initial reasoning effort tier needed for this task.",
            "criteria": {
                "low": (
                    "Simple factual lookup, formatting, greeting, or single-step direct operation."
                ),
                "medium": (
                    "Standard multi-step coding, repository inspection, tool workflow, "
                    "or summarization."
                ),
                "high": (
                    "Complex architecture design, subtle concurrency/security debugging, "
                    "or deep multi-file synthesis."
                ),
            },
        }

    if not questions:
        run["pre_unlocked_mcp_wires"] = list(prior_ordered)
        return frozenset(prior_ordered)

    input_chunks = [
        str(item.get("text") or "").strip()
        for item in (run.get("engine_inputs") or ())
        if isinstance(item, Mapping) and str(item.get("text") or "").strip()
    ]
    user_prompt = "\n\n".join(input_chunks) if input_chunks else str(run.get("input") or "").strip()
    if not user_prompt:
        run["pre_unlocked_mcp_wires"] = list(prior_ordered)
        return frozenset(prior_ordered)

    agent_label = str(run.get("agent_name") or run.get("agent_id") or "Agent")
    role_excerpt = str(run.get("instructions") or "").strip()[:600]
    decision_input = (
        f"Agent: {agent_label}\n"
        f"Role excerpt: {role_excerpt}\n\n"
        f"User request:\n{user_prompt[:4000]}"
    )
    batch = await evaluate_workspace_decisions(
        store,
        chat.http,
        ws=str(run["ws"]),
        input_text=decision_input,
        questions=questions,
        run=run,
        budget=budget,
        telemetry=telemetry,
        purpose="turn0_preflight",
    )
    if batch is None:
        run["pre_unlocked_mcp_wires"] = list(prior_ordered)
        return frozenset(prior_ordered)

    scored_tools: list[tuple[float, str]] = []
    for q_key, w_name in tool_key_to_wire.items():
        n_res = batch.nouls.get(q_key)
        if n_res is not None and n_res.noul >= 0.55:
            scored_tools.append((n_res.noul, w_name))
    scored_tools.sort(key=lambda item: (-item[0], item[1]))
    newly_unlocked = sorted(
        w_name for _score, w_name in scored_tools[:5] if w_name not in prior_wires
    )
    promoted_ordered = [*prior_ordered, *newly_unlocked]

    scored_skills: list[tuple[float, str]] = []
    for sq_key, sk_path in skill_key_to_path.items():
        sn_res = batch.nouls.get(sq_key)
        if sn_res is not None and sn_res.noul >= 0.60:
            scored_skills.append((sn_res.noul, sk_path))
    scored_skills.sort(key=lambda item: (-item[0], item[1]))
    matched_skills = [sk_path for _score, sk_path in scored_skills[:2]]
    run["pre_selected_skills"] = matched_skills

    chosen_effort: str | None = None
    if want_effort:
        c_res = batch.choices.get("reasoning_effort")
        if (
            c_res is not None
            and c_res.choice in ("low", "medium", "high")
            and c_res.confidence >= 0.55
        ):
            chosen_effort = c_res.choice
            run["reasoning_effort"] = chosen_effort

    with suppress(Exception):
        await asyncio.to_thread(
            store.trace,
            run,
            "decision_turn0_preflight",
            {
                "branch_thread_id": branch_tid,
                "pre_unlocked_mcp_wires": promoted_ordered,
                "pre_selected_skills": matched_skills,
                "reasoning_effort": chosen_effort,
                "model": batch.model,
            },
        )
    run["pre_unlocked_mcp_wires"] = promoted_ordered
    return frozenset(promoted_ordered)


def _checkpoint_thread_id(run: Row) -> str:
    previous = run.get("checkpoint_ref")
    if isinstance(previous, Mapping):
        prev_btid = previous.get("branch_thread_id")
        if isinstance(prev_btid, str) and prev_btid:
            return prev_btid
        if previous.get("lease"):
            return f"{run['thread_id']}:{previous['lease']}"
    eff_agent = str(run.get("agent_id") or "general")
    return f"{run['thread_id']}:{eff_agent}"


def prepare_checkpoint_stream(store: Store, run: Row) -> str:
    """Rewind any uncommitted/aborted attempt mutations on `stream_tid` to `run['checkpoint_ref']` in O(1)."""
    stream_tid = _checkpoint_thread_id(run)
    previous = run.get("checkpoint_ref")
    with store.connection(True) as db:
        if not isinstance(previous, Mapping) or not previous.get("checkpoint_id"):
            db.execute("DELETE FROM checkpoint_write_journal WHERE thread_id = %s", (stream_tid,))
            db.execute("DELETE FROM checkpoint_writes WHERE thread_id = %s", (stream_tid,))
            db.execute("DELETE FROM checkpoint_blobs WHERE thread_id = %s", (stream_tid,))
            db.execute("DELETE FROM checkpoints WHERE thread_id = %s", (stream_tid,))
            return stream_tid

        target_cp_id = str(previous["checkpoint_id"])
        target_lease = str(previous.get("lease") or "")
        eff_root_row = db.execute(
            """SELECT GREATEST(
                   %s::text,
                   COALESCE(
                       (SELECT MAX(checkpoint_id)
                        FROM checkpoints
                        WHERE thread_id = %s
                          AND checkpoint_ns = ''
                          AND metadata->>'agentos_lease' = %s),
                       %s::text
                   )
               ) AS eff_root""",
            (target_cp_id, stream_tid, target_lease, target_cp_id),
        ).fetchone()
        eff_root_cid = str(eff_root_row["eff_root"]) if eff_root_row else target_cp_id

        kept_leases = {
            str(r["lease_val"])
            for r in db.execute(
                """SELECT DISTINCT metadata->>'agentos_lease' AS lease_val
                   FROM checkpoints
                   WHERE thread_id = %s
                     AND metadata->>'agentos_lease' IS NOT NULL
                     AND (
                         (checkpoint_ns = '' AND checkpoint_id <= %s)
                         OR (checkpoint_ns != '' AND COALESCE(metadata->'parents'->>'', '') < %s)
                     )""",
                (stream_tid, eff_root_cid, eff_root_cid),
            ).fetchall()
            if r.get("lease_val")
        }
        if target_lease:
            kept_leases.add(target_lease)
        kept_list = sorted(kept_leases)

        j_rows = db.execute(
            """SELECT * FROM checkpoint_write_journal
               WHERE thread_id = %s
               ORDER BY seq DESC""",
            (stream_tid,),
        ).fetchall()
        aborted_journal = [r for r in j_rows if str(r["lease"]) not in kept_leases]
        if aborted_journal:
            store._rollback_journal_entries(db, aborted_journal)
            aborted_seqs = [int(r["seq"]) for r in aborted_journal]
            db.execute(
                "DELETE FROM checkpoint_write_journal WHERE seq = ANY(%s)",
                (aborted_seqs,),
            )

        aborted_cps = [
            (str(r["checkpoint_ns"]), str(r["checkpoint_id"]))
            for r in db.execute(
                """SELECT checkpoint_ns, checkpoint_id
                   FROM checkpoints
                   WHERE thread_id = %s
                     AND (
                         (checkpoint_ns = '' AND checkpoint_id > %s)
                         OR (checkpoint_ns != '' AND COALESCE(metadata->'parents'->>'', '') > %s)
                         OR (
                             metadata->>'agentos_lease' IS NOT NULL
                             AND NOT (metadata->>'agentos_lease' = ANY(%s))
                         )
                     )""",
                (stream_tid, eff_root_cid, eff_root_cid, kept_list),
            ).fetchall()
        ]
        for c_ns, c_id in aborted_cps:
            db.execute(
                "DELETE FROM checkpoint_writes WHERE thread_id = %s AND checkpoint_ns = %s AND checkpoint_id = %s",
                (stream_tid, c_ns, c_id),
            )
            db.execute(
                "DELETE FROM checkpoints WHERE thread_id = %s AND checkpoint_ns = %s AND checkpoint_id = %s",
                (stream_tid, c_ns, c_id),
            )
    return stream_tid


class FencedAsyncPostgresSaver(AsyncPostgresSaver):
    """`AsyncPostgresSaver` enforcing active Run lease ownership transactionally on every write."""

    def __init__(self, conn: Any, *, run: Row) -> None:
        super().__init__(conn)
        self._run_id = str(run.get("id") or "")
        self._expected_lease = str(run.get("lease") or "")
        self._own_checkpoints: set[tuple[str, str]] = set()
        # The upstream saver awaits serialization before opening its write cursor.
        # Parent and child tasks share this saver, but each needs its own rollback keys.
        self._pending_journal_slots: ContextVar[list[tuple[str, str, str, str, int]] | None] = (
            ContextVar("checkpoint_journal_slots", default=None)
        )

    async def _verify_active_lease(self, cur: AsyncCursor[DictRow]) -> float:
        if not self._run_id or not self._expected_lease:
            raise BusinessToolError("superseded")
        await cur.execute(
            "SELECT state, lease, lease_until FROM runs WHERE id = %s FOR SHARE",
            (self._run_id,),
            binary=False,
        )
        row = await cur.fetchone()
        if (
            row is None
            or row["state"] != "running"
            or row["lease"] != self._expected_lease
            or row["lease_until"] is None
            or float(row["lease_until"]) <= time.time()
        ):
            raise BusinessToolError("superseded")
        return float(row["lease_until"])

    async def _record_write_preimages(
        self,
        cur: AsyncCursor[DictRow],
        slots: Sequence[tuple[str, str, str, str, int]],
    ) -> None:
        for t_id, c_ns, c_id, task_id, idx in slots:
            await cur.execute(
                """SELECT channel, type, blob, task_path
                   FROM checkpoint_writes
                   WHERE thread_id = %s AND checkpoint_ns = %s
                     AND checkpoint_id = %s AND task_id = %s AND idx = %s""",
                (t_id, c_ns, c_id, task_id, idx),
            )
            prev = await cur.fetchone()
            await cur.execute(
                """INSERT INTO checkpoint_write_journal (
                       thread_id, lease, checkpoint_ns, checkpoint_id, task_id, idx,
                       existed, channel, type, blob, task_path
                   ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (thread_id, lease, checkpoint_ns, checkpoint_id, task_id, idx)
                   DO NOTHING""",
                (
                    t_id,
                    self._expected_lease,
                    c_ns,
                    c_id,
                    task_id,
                    idx,
                    prev is not None,
                    prev["channel"] if prev is not None else None,
                    prev["type"] if prev is not None else None,
                    prev["blob"] if prev is not None else None,
                    str(prev["task_path"] or "") if prev is not None else "",
                ),
            )

    @asynccontextmanager
    async def _cursor(
        self, *, pipeline: bool = False
    ) -> AsyncGenerator[AsyncCursor[DictRow], None]:
        if not pipeline:
            async with super()._cursor(pipeline=False) as cur:
                yield cur
            return
        lock = nullcontext() if isinstance(self.conn, AsyncConnectionPool) else self.lock
        slots = self._pending_journal_slots.get()
        async with (
            lock,
            _ainternal.get_connection(self.conn) as conn,
            conn.transaction(),
            conn.cursor(binary=True, row_factory=dict_row) as cur,
        ):
            lease_until = await self._verify_active_lease(cur)
            if slots:
                await self._record_write_preimages(cur, slots)
            yield cur
            if time.time() >= lease_until:
                raise BusinessToolError("superseded")

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        stamped = cast(
            "CheckpointMetadata",
            {
                **metadata,
                "agentos_lease": self._expected_lease,
                "agentos_run_id": self._run_id,
            },
        )
        out = await super().aput(config, checkpoint, stamped, new_versions)
        c_ns = str(config["configurable"].get("checkpoint_ns", ""))
        self._own_checkpoints.add((c_ns, str(checkpoint["id"])))
        return out

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        cfg = config["configurable"]
        t_id = str(cfg["thread_id"])
        c_ns = str(cfg.get("checkpoint_ns", ""))
        c_id = str(cfg["checkpoint_id"])
        slots = None
        if (c_ns, c_id) not in self._own_checkpoints:
            slots = [
                (t_id, c_ns, c_id, task_id, WRITES_IDX_MAP.get(ch, idx))
                for idx, (ch, _) in enumerate(writes)
            ]
        token = self._pending_journal_slots.set(slots)
        try:
            await super().aput_writes(config, writes, task_id, task_path)
        finally:
            self._pending_journal_slots.reset(token)


def _peer_update_message(
    item: Mapping[str, Any], root: str = "/attachments", read_ok: bool = False
) -> HumanMessage:
    role = str(item.get("role") or "assistant")
    text = str(item.get("text") or "")
    seq = item.get("seq")
    msg_id = f"peer-{seq}" if seq is not None else None
    if role == "assistant":
        name = str(item.get("speaker_name") or item.get("speaker_agent") or "Agent")
        handle = item.get("speaker_handle")
        prefix = f"[Agent {name} (@{handle})]: " if handle else f"[Agent {name}]: "
        return HumanMessage(content=prefix + text, id=msg_id)
    text += format_attachment_manifest(
        item.get("attachments", ()), attachments_root=root, read_file_enabled=read_ok
    )
    uname = str(item.get("speaker_username") or item.get("speaker_user") or "member")
    return HumanMessage(content=f"[Member {uname}]: {text}", id=msg_id)


def _format_handoff_text(item: Mapping[str, Any]) -> str:
    text = str(item.get("text") or "")
    if item.get("trigger_kind") == "agent_handoff" and item.get("triggered_by_agent"):
        name = str(item.get("triggered_by_name") or item["triggered_by_agent"])
        handle = item.get("triggered_by_handle")
        prefix = f"[Handoff from Agent {name} (@{handle})]: " if handle else f"[Handoff from Agent {name}]: "
        return prefix + text
    return text


def seed_messages(
    history: list[Row],
    *,
    current_agent_id: str | None = None,
    attachments_root: str = "/attachments",
    read_file_enabled: bool = True,
) -> list[BaseMessage]:
    messages: list[BaseMessage] = []
    for event in history:
        if event["role"] == "user":
            manifest = format_attachment_manifest(
                event.get("attachments", ()),
                attachments_root=attachments_root,
                read_file_enabled=read_file_enabled,
            )
            messages.append(HumanMessage(content=str(event["text"]) + manifest))
        elif event["role"] == "assistant":
            sp_agent = event.get("speaker_agent")
            if current_agent_id and sp_agent and str(sp_agent) != str(current_agent_id):
                messages.append(_peer_update_message(event))
            else:
                messages.append(AIMessage(content=event["text"]))
        else:
            results = event["results"] if event["role"] == "tool_batch" else [event]
            messages.append(
                AIMessage(
                    content="",
                    tool_calls=[
                        {"name": item["name"], "args": item["args"], "id": item["id"]}
                        for item in results
                    ],
                )
            )
            messages.extend(
                ToolMessage(content=item["text"], tool_call_id=item["id"], name=item["name"])
                for item in results
            )
    return messages


def graph_input(
    run: Row,
    *,
    attachments_root: str = "/attachments",
    main_read_file: bool = True,
    interrupt_read_file_by_id: Mapping[str, bool] | None = None,
) -> dict[str, Any] | Command[str]:
    rubric_field: dict[str, Any] = {"rubric": run["rubric"]} if run.get("rubric") else {}
    pre_skills = [
        str(s)
        for s in (run.get("pre_selected_skills") or ())
        if isinstance(s, str) and s.startswith("/skills/")
    ]
    skill_hint_suffix = (
        "\n\n[Matched workspace skill(s): "
        + ", ".join(f"'{p}'" for p in pre_skills)
        + ". Read the SKILL.md path directly with read_file without calling ls on skill subdirectories.]"
        if (main_read_file and pre_skills)
        else ""
    )
    if not run["checkpoint_ref"]:
        seeded = seed_messages(
            run["history"],
            current_agent_id=str(run["agent_id"]) if run.get("agent_id") else None,
            attachments_root=attachments_root,
            read_file_enabled=main_read_file,
        )
        if run.get("trigger_kind") == "agent_handoff":
            for item in run.get("engine_inputs", ()):
                if item.get("from_work_item"):
                    manifest = format_attachment_manifest(
                        item.get("attachments", ()),
                        attachments_root=attachments_root,
                        read_file_enabled=main_read_file,
                    )
                    seeded.append(
                        HumanMessage(
                            content=_format_handoff_text(item) + manifest,
                            id=f"handoff-{run['id']}",
                        )
                    )
        if skill_hint_suffix and seeded and isinstance(seeded[-1], HumanMessage):
            last_hm = seeded[-1]
            if isinstance(last_hm.content, str) and skill_hint_suffix not in last_hm.content:
                seeded[-1] = last_hm.model_copy(
                    update={"content": last_hm.content + skill_hint_suffix}
                )
            elif isinstance(last_hm.content, list):
                seeded[-1] = last_hm.model_copy(
                    update={
                        "content": [
                            *last_hm.content,
                            {"type": "text", "text": skill_hint_suffix},
                        ]
                    }
                )
        seed_files_field: dict[str, Any] = {}
        raw_eval_files = run.get("eval_state_seed_files")
        if isinstance(raw_eval_files, Mapping) and raw_eval_files:
            from deepagents.backends.utils import create_file_data

            seed_files_field["files"] = {
                str(k): create_file_data(str(v))
                for k, v in raw_eval_files.items()
            }
        return {
            "messages": seeded,
            **rubric_field,
            **seed_files_field,
        }
    resume_map = run.get("resume_payload")
    if isinstance(resume_map, Mapping) and resume_map:
        resolved = dict(resume_map)
        for iid, value in resume_map.items():
            if isinstance(value, dict) and "member_answer" in value:
                read_ok = (interrupt_read_file_by_id or {}).get(iid, main_read_file)
                resolved[iid] = value["member_answer"] + format_attachment_manifest(
                    value["files"], attachments_root=attachments_root, read_file_enabled=read_ok
                )
        return Command(resume=resolved)
    inputs = run["engine_inputs"]
    if run["interrupt_id"]:
        pending_by_qid = {
            q["question_id"]: q["interrupt_id"]
            for q in run.get("pending_questions", ())
            if q.get("question_id") and q.get("interrupt_id")
        }
        if not pending_by_qid and run.get("question_id") and run.get("answered_interrupt_id"):
            pending_by_qid[run["question_id"]] = run["answered_interrupt_id"]
        if not pending_by_qid and run.get("checkpoint_question_id"):
            pending_by_qid[run["checkpoint_question_id"]] = run["interrupt_id"]
        answer = next(
            (item for item in inputs if item["question_id"] in pending_by_qid),
            None,
        )
        if answer is None:
            raise BusinessToolError("checkpoint_answer_missing")
        target_iid = str(pending_by_qid[answer["question_id"]])
        matched_pq = next(
            (
                q
                for q in run.get("pending_questions", ())
                if q.get("question_id") == answer["question_id"]
            ),
            None,
        )
        target_mcp_srv = matched_pq.get("mcp_server") if isinstance(matched_pq, Mapping) else None
        if target_mcp_srv:
            resume_all_srv = {
                str(q["interrupt_id"]): str(answer["text"])
                for q in run.get("pending_questions", ())
                if q.get("mcp_server") == target_mcp_srv and q.get("interrupt_id")
            }
            if resume_all_srv:
                return Command(resume=resume_all_srv)
        scope_read_ok = (
            interrupt_read_file_by_id.get(target_iid, main_read_file)
            if interrupt_read_file_by_id is not None
            else main_read_file
        )
        manifest = format_attachment_manifest(
            answer.get("attachments", ()),
            attachments_root=attachments_root,
            read_file_enabled=scope_read_ok,
        )
        return Command(resume={target_iid: str(answer["text"]) + manifest})
    peer_msgs: list[BaseMessage] = [
        _peer_update_message(u, attachments_root, main_read_file)
        for u in run.get("peer_updates", ())
    ]
    input_msgs: list[BaseMessage] = []
    for idx, item in enumerate(inputs):
        msg_id = (
            f"handoff-{run['id']}"
            if item.get("from_work_item") and item.get("trigger_kind") == "agent_handoff"
            else f"input-{item['seq']}"
        )
        tail_hint = skill_hint_suffix if idx == len(inputs) - 1 else ""
        input_msgs.append(
            HumanMessage(
                content=_format_handoff_text(item)
                + format_attachment_manifest(
                    item.get("attachments", ()),
                    attachments_root=attachments_root,
                    read_file_enabled=main_read_file,
                )
                + tail_hint,
                id=msg_id,
            )
        )
    return {
        "messages": [*peer_msgs, *input_msgs],
        **rubric_field,
    }


def _tool_definition(name: str, plugins: dict[str, Row]) -> Row | None:
    if name in plugins:
        return plugins[name]
    if name in TOOL_PARAMS:
        arg, description = TOOL_PARAMS[name]
        return {
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {arg: {"type": "string"}},
                "required": [arg],
            },
        }
    return None


def _extract_candidate_draft(messages: list[Any], start_index: int) -> str | None:
    for msg in reversed(messages[start_index:]):
        if isinstance(msg, AIMessage) and not msg.tool_calls:
            text = msg.text.strip()
            if text:
                return text
    return None


def _extract_tool_messages(obj: Any) -> list[ToolMessage]:
    found: list[ToolMessage] = []
    if isinstance(obj, ToolMessage):
        found.append(obj)
    elif isinstance(obj, dict):
        if "messages" in obj:
            found.extend(_extract_tool_messages(obj["messages"]))
        else:
            for val in obj.values():
                found.extend(_extract_tool_messages(val))
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            found.extend(_extract_tool_messages(item))
    elif isinstance(obj, Command) and obj.update is not None:
        found.extend(_extract_tool_messages(obj.update))
    return found


def _distinct_subagent_checkpoint_namespaces(store: Store, thread_id: str) -> list[str]:
    with store.connection() as db:
        rows = db.execute(
            """SELECT DISTINCT checkpoint_ns
               FROM checkpoints
               WHERE thread_id = %s AND checkpoint_ns <> ''""",
            (thread_id,),
        ).fetchall()
    return [str(r["checkpoint_ns"]) for r in rows if r.get("checkpoint_ns")]


def _unwrap_delta_messages(raw: Any) -> Sequence[Any]:
    if isinstance(raw, _DeltaSnapshot):
        raw = raw.value
    if isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
        return raw
    return ()


def _tuple_messages(tup: Any) -> Sequence[Any]:
    if tup is None:
        return ()
    chan_vals = (
        tup.checkpoint.get("channel_values")
        if isinstance(getattr(tup, "checkpoint", None), Mapping)
        else None
    )
    if not isinstance(chan_vals, Mapping):
        return ()
    return _unwrap_delta_messages(chan_vals.get("messages"))


def _pending_tool_messages(pending_writes: Any) -> list[ToolMessage]:
    found: list[ToolMessage] = []
    for item in pending_writes or ():
        if not isinstance(item, (tuple, list)) or len(item) < 3:
            continue
        channel, value = item[1], item[2]
        if channel == "messages" or isinstance(
            value, (ToolMessage, Command, dict, list, tuple)
        ):
            found.extend(_extract_tool_messages(value))
    return found


def _settle_scope_messages(
    messages: Sequence[Any],
    extra_tool_messages: Sequence[ToolMessage],
    settled: set[tuple[str, str]],
) -> None:
    local_call_to_turn: dict[str, str] = {}
    for msg in messages:
        if isinstance(msg, AIMessage) and msg.id:
            turn_id = str(msg.id)
            for call in msg.tool_calls:
                cid = call.get("id")
                if cid:
                    local_call_to_turn[str(cid)] = turn_id
        elif isinstance(msg, ToolMessage) and msg.tool_call_id:
            owner = local_call_to_turn.get(str(msg.tool_call_id))
            if owner:
                settled.add((owner, str(msg.tool_call_id)))
    for tm in extra_tool_messages:
        if tm.tool_call_id:
            owner = local_call_to_turn.get(str(tm.tool_call_id))
            if owner:
                settled.add((owner, str(tm.tool_call_id)))


async def _reconstruct_delta_messages(
    saver: AsyncPostgresSaver,
    config: RunnableConfig,
) -> Sequence[Any]:
    history = await saver.aget_delta_channel_history(config=config, channels=["messages"])
    entry = history.get("messages")
    if not entry:
        return ()
    channel: DeltaChannel[list[Any]] = DeltaChannel(
        lambda cur, batch: _messages_delta_reducer(cur, list(batch)),
        list,
    )
    restored = channel.from_checkpoint(entry.get("seed"))
    restored.replay_writes(entry.get("writes", ()))
    return _unwrap_delta_messages(restored.get())


def _checkpoint_finished_calls(
    prior_state: Any,
    snap: Any,
    subagent_snaps: Sequence[Any] = (),
) -> set[tuple[str, str]]:
    """Extract settled `(model_turn_id, call_id)` pairs per isolated scope and turn without `saver.alist()` scans."""
    settled: set[tuple[str, str]] = set()

    def scan_state_snapshot(st: Any, *, root_snap: Any = None) -> None:
        if st is None:
            if root_snap is not None:
                _settle_scope_messages(
                    _tuple_messages(root_snap),
                    _pending_tool_messages(getattr(root_snap, "pending_writes", ())),
                    settled,
                )
            return
        values = getattr(st, "values", None)
        scope_messages = (
            _unwrap_delta_messages(values.get("messages"))
            if isinstance(values, Mapping)
            else ()
        )
        if not scope_messages and root_snap is not None:
            scope_messages = _tuple_messages(root_snap)
        scope_extra: list[ToolMessage] = []
        for task in getattr(st, "tasks", ()) or ():
            scope_extra.extend(_extract_tool_messages(getattr(task, "result", None)))
            child_state = getattr(task, "state", None)
            if child_state is not None and not isinstance(child_state, Mapping):
                scan_state_snapshot(child_state)
        if root_snap is not None:
            scope_extra.extend(
                _pending_tool_messages(getattr(root_snap, "pending_writes", ()))
            )
        _settle_scope_messages(scope_messages, scope_extra, settled)

    scan_state_snapshot(prior_state, root_snap=snap)
    for sub_entry in subagent_snaps:
        if (
            isinstance(sub_entry, tuple)
            and len(sub_entry) == 2
            and not hasattr(sub_entry, "checkpoint")
        ):
            raw_msgs, sub_tup = sub_entry
            sub_msgs = _unwrap_delta_messages(raw_msgs) or _tuple_messages(sub_tup)
        else:
            sub_tup = sub_entry
            sub_msgs = _tuple_messages(sub_tup)
        _settle_scope_messages(
            sub_msgs,
            _pending_tool_messages(getattr(sub_tup, "pending_writes", ())),
            settled,
        )

    return settled


def _build_builtin_web_search_tool(store: Store, run: Row, budget: RunBudget | None = None) -> BaseTool:
    from .general_tools import allowed_web_error_reason

    schema = dict(web_search.DEFINITION["parameters"])

    async def invoke_web_search(
        runtime: ToolRuntime[None, Any],
        **kwargs: Any,
    ) -> str | ToolMessage:
        del runtime
        set_tool_receipt_meta(args=dict(kwargs))
        missing = missing_required_fields(schema, kwargs)
        if missing:
            err = {"error": "missing_required_arguments", "missing": missing}
            raise ToolProblem("missing_required_arguments", payload=err, receipt=err)
        if str(run.get("eval_tool_mode") or "") == "recorded" and callable(
            run.get("eval_tool_interceptor")
        ):
            rec_ok, rec_val = run["eval_tool_interceptor"]("web_search", None, kwargs)
            if not rec_ok:
                rec_err = {"error": str(rec_val)}
                raise ToolProblem(str(rec_val), payload=rec_err, receipt=rec_err)
            set_tool_receipt_meta(result=rec_val)
            return json.dumps(rec_val, ensure_ascii=False)
        remaining: float | None = None
        if budget is not None:
            remaining = budget.deadline - time.monotonic()
            if remaining <= 0:
                raise BusinessToolError("run_deadline")
        try:
            search_fn = web_search.search
            search_sig = inspect.signature(search_fn)
            if "remaining_budget_seconds" in search_sig.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in search_sig.parameters.values()
            ):
                result = await search_fn(kwargs, remaining_budget_seconds=remaining)
            else:
                result = await search_fn(kwargs)
        except (httpx.HTTPError, ValueError, KeyError, Problem) as exc:
            code = (
                f"tool_http_{exc.response.status_code}"
                if isinstance(exc, httpx.HTTPStatusError)
                else exc.code if isinstance(exc, Problem) else "search_unavailable"
            )
            safe_reason = (
                allowed_web_error_reason("web_search", code, exc.reason)
                if isinstance(exc, Problem)
                else None
            )
            receipt_err: dict[str, Any] = {"error": code}
            if safe_reason is not None:
                receipt_err["reason"] = safe_reason
            msg = str(exc) if isinstance(exc, Problem) and code == "search_invalid" else None
            raise ToolProblem(code, msg, payload=receipt_err, receipt=receipt_err) from exc
        set_tool_receipt_meta(result=result)
        return json.dumps(result, ensure_ascii=False)

    return StructuredTool.from_function(
        coroutine=wrap_standalone_lifecycle(
            store=store,
            run=run,
            tool_name="web_search",
            framework=True,
            fn=invoke_web_search,
        ),
        name="web_search",
        description=str(web_search.DEFINITION["description"]),
        args_schema=schema,
        infer_schema=False,
        metadata={"read_only": True, "framework": True},
    )


def _build_current_time_tool(store: Store, run: Row) -> BaseTool:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "zone": {
                "type": "string",
                "description": "IANA time zone identifier such as 'UTC', 'Asia/Shanghai' or 'America/New_York'. Defaults to 'UTC'.",
            }
        },
        "additionalProperties": False,
    }

    async def invoke_current_time(
        runtime: ToolRuntime[None, Any],
        zone: str = "UTC",
    ) -> str | ToolMessage:
        del runtime
        set_tool_receipt_meta(args={"zone": zone})
        try:
            result = await current_time_lookup(zone)
        except (ValueError, TypeError) as exc:
            raise ToolProblem(
                "invalid_timezone",
                f"Invalid IANA time zone: {str(zone)[:128]}",
                receipt={"error": "invalid_timezone", "zone": str(zone)[:128]},
            ) from exc
        set_tool_receipt_meta(result=result)
        return json.dumps(result, ensure_ascii=False)

    return StructuredTool.from_function(
        coroutine=wrap_standalone_lifecycle(
            store=store,
            run=run,
            tool_name="current_time",
            framework=True,
            fn=invoke_current_time,
        ),
        name="current_time",
        description="Read the current time in UTC or a named IANA time zone using the local Worker clock without network access.",
        args_schema=schema,
        infer_schema=False,
        metadata={"read_only": True, "framework": True},
    )


def _build_web_fetch_tool(store: Store, run: Row, budget: RunBudget) -> BaseTool:
    from .general_tools import allowed_web_error_reason

    schema = dict(web_fetch.DEFINITION["parameters"])

    async def invoke_web_fetch(
        runtime: ToolRuntime[None, Any],
        url: str = "",
    ) -> str | ToolMessage:
        del runtime
        set_tool_receipt_meta(args={"url": url})
        if str(run.get("eval_tool_mode") or "") == "recorded" and callable(
            run.get("eval_tool_interceptor")
        ):
            rec_ok, rec_val = run["eval_tool_interceptor"]("web_fetch", None, {"url": url})
            if not rec_ok:
                rec_err = {"error": str(rec_val)}
                raise ToolProblem(str(rec_val), payload=rec_err, receipt=rec_err)
            set_tool_receipt_meta(result=rec_val)
            return json.dumps(rec_val, ensure_ascii=False)
        remaining = budget.deadline - time.monotonic()
        if remaining <= 0:
            raise BusinessToolError("run_deadline")
        try:
            page = await web_fetch.fetch_public_page(
                url,
                remaining_budget_seconds=remaining,
            )
        except Problem as exc:
            safe_reason = allowed_web_error_reason("web_fetch", exc.code, exc.reason)
            receipt_err: dict[str, Any] = {"error": exc.code}
            if safe_reason is not None:
                receipt_err["reason"] = safe_reason
            raise ToolProblem(
                exc.code,
                f"Web fetch rejected ({exc.code}).",
                payload=receipt_err,
                receipt=receipt_err,
            ) from exc
        set_tool_receipt_meta(result=page)
        return json.dumps(page, ensure_ascii=False)

    return StructuredTool.from_function(
        coroutine=wrap_standalone_lifecycle(
            store=store,
            run=run,
            tool_name="web_fetch",
            framework=True,
            fn=invoke_web_fetch,
        ),
        name="web_fetch",
        description=str(web_fetch.DEFINITION["description"]),
        args_schema=schema,
        infer_schema=False,
        metadata={"read_only": True, "framework": True},
    )


def _compute_scope_virtual_roots(
    *,
    scope_name: str,
    allowed_system_tools: Collection[str],
    has_skills: bool,
    lazy_mcp_active: bool,
    attachments_root: str,
    generated_root: str,
    shared_root: str = "/shared",
    main_gen_scope: str = "main",
    has_memory_mount: bool = False,
) -> list[str]:
    roots = ["/", "/large_tool_results/", "/conversation_history/"]
    allowed_set = set(allowed_system_tools)
    if allowed_set & {"read_file", "ls", "glob", "grep"}:
        shared_clean = shared_root.rstrip("/") or "/shared"
        roots.append(f"{shared_clean}/")
        if has_memory_mount:
            roots.append("/memory/")
    if "read_file" in allowed_set:
        att_clean = attachments_root.rstrip("/") or "/attachments"
        gen_clean = generated_root.rstrip("/") or "/generated"
        roots.append(f"{att_clean}/")
        eff_gen_sc = main_gen_scope if scope_name == "main" else scope_name
        roots.append(f"{gen_clean}/{eff_gen_sc}/")
        if has_skills:
            roots.append(f"/skills/{scope_name}/")
        if lazy_mcp_active:
            roots.append(f"/mcp-tools/{scope_name}/")
    return sorted(set(roots))


@dataclass(frozen=True)
class ScopeExtraToolsConfig:
    store: Store
    run: Row
    system_tools: Sequence[str]
    scope_name: str
    agent_id: str
    agent_name: str
    agent_version: int
    is_child: bool
    model_name: str
    connection_name: str | None
    model_inherited: bool
    context_window: int
    input_media: Sequence[str]
    enabled_external_tools: Sequence[str]
    plugins: Mapping[str, Row]
    bound_skills: Sequence[Row]
    delegates: Sequence[Mapping[str, Any]]
    budget: RunBudget
    coordinator: ScopeFileCoordinator
    attachments_root: str
    generated_root: str
    get_active_checkpoint_ref: Callable[[], Awaitable[dict[str, Any] | None]]
    is_main: bool = False
    completed_calls: Collection[tuple[str, str]] = ()
    raw_version_tools: Sequence[str] = ()
    delivered_input_seqs: Collection[int] | None = None
    shared_backend: SharedThreadBackend | None = None
    shared_root: str = "/shared"
    main_gen_scope: str = "main"
    mention_agent_enabled: bool = False
    peer_agents: Sequence[Mapping[str, Any]] = ()
    hop_index: int = 0
    max_hops: int = 3
    staged_handoffs: list[dict[str, Any]] | None = None
    http: httpx.AsyncClient | None = None
    image_binding: Mapping[str, Any] | None = None
    max_image_calls: int = 8
    effective_agent_id: str = ""
    memory_backend: agentos_memory.MemoryMountBackend | None = None
    telemetry: RunTelemetry | None = None


def build_scope_extra_system_tools(cfg: ScopeExtraToolsConfig) -> list[BaseTool]:
    chosen = set(cfg.system_tools)
    has_image_gen = bool(
        cfg.image_binding is not None
        and cfg.image_binding.get("revision") is not None
        and cfg.http is not None
    )
    mcp_tool_count = sum(
        1
        for tid in cfg.enabled_external_tools
        if tid in cfg.plugins
        and "server" in cfg.plugins[tid]
        and not tid.startswith("builtin:mcp_resources:")
    )
    lazy_mcp_active = ("read_file" in chosen) and (mcp_tool_count >= LAZY_MCP_THRESHOLD)
    v_roots = _compute_scope_virtual_roots(
        scope_name=cfg.scope_name,
        allowed_system_tools=chosen,
        has_skills=bool(cfg.bound_skills),
        lazy_mcp_active=lazy_mcp_active,
        attachments_root=cfg.attachments_root,
        generated_root=cfg.generated_root,
        shared_root=cfg.shared_root,
        main_gen_scope=cfg.main_gen_scope,
        has_memory_mount=(cfg.memory_backend is not None),
    )
    built: list[BaseTool] = []
    sandbox = cfg.run.get("sandbox_context", {})
    if (
        sandbox.get("root") or cfg.run.get("sandbox_profile") or cfg.run.get("sandbox_target")
    ) and {"read_file", "write_file"} <= chosen:
        from .sandbox_tools import build_execute

        built.append(
            build_execute(
                cfg.store, cfg.run, cfg.budget, cfg.is_child, cfg.get_active_checkpoint_ref
            )
        )
    if "web_search" in chosen:
        built.append(_build_builtin_web_search_tool(cfg.store, cfg.run, cfg.budget))
    if "web_fetch" in chosen:
        built.append(_build_web_fetch_tool(cfg.store, cfg.run, cfg.budget))
    if "current_time" in chosen:
        built.append(_build_current_time_tool(cfg.store, cfg.run))
    if "apply_patch" in chosen:
        built.append(
            build_apply_patch_tool(
                store=cfg.store,
                run=cfg.run,
                allowed_system_tools=chosen,
                coordinator=cfg.coordinator,
                attachments_root=cfg.attachments_root,
                generated_root=cfg.generated_root,
                shared_backend=cfg.shared_backend,
                shared_root=cfg.shared_root,
                memory_backend=cfg.memory_backend,
                get_active_checkpoint_ref=cfg.get_active_checkpoint_ref,
            )
        )
    if "tool_search" in chosen:
        built.append(
            build_tool_search_tool(
                store=cfg.store,
                run=cfg.run,
                scope_name=cfg.scope_name,
                allowed_system_tools=chosen,
                enabled_external_tools=cfg.enabled_external_tools,
                plugins=cfg.plugins,
                bound_skills=cfg.bound_skills,
                delegates=cfg.delegates if not cfg.is_child else (),
                lazy_mcp_active=lazy_mcp_active,
                mention_agent_enabled=bool(cfg.is_main and cfg.mention_agent_enabled),
                generate_image_enabled=has_image_gen,
                is_child=cfg.is_child,
            )
        )
    if "context_info" in chosen:
        built.append(
            build_context_info_tool(
                store=cfg.store,
                run=cfg.run,
                scope_name=cfg.scope_name,
                agent_id=cfg.agent_id,
                agent_name=cfg.agent_name,
                agent_version=cfg.agent_version,
                is_child=cfg.is_child,
                model_name=cfg.model_name,
                connection_name=cfg.connection_name,
                model_inherited=cfg.model_inherited,
                context_window=cfg.context_window,
                input_media=cfg.input_media,
                virtual_roots=v_roots,
                delegates=cfg.delegates,
                allowed_system_tools=chosen,
                budget=cfg.budget,
                peer_agents=cfg.peer_agents,
                hop_index=cfg.hop_index,
                max_hops=cfg.max_hops,
                image_binding=cfg.image_binding,
                max_image_calls=cfg.max_image_calls,
                generated_root=cfg.generated_root,
                main_gen_scope=cfg.main_gen_scope,
            )
        )
    if has_image_gen and cfg.http is not None and cfg.image_binding is not None:
        from .image_generation import build_generate_image_tool

        built.append(
            build_generate_image_tool(
                store=cfg.store,
                run=cfg.run,
                http=cfg.http,
                image_binding=cfg.image_binding,
                budget=cfg.budget,
                execution_scope="sub:general-purpose" if cfg.is_child else "main",
                effective_agent_id=cfg.effective_agent_id,
                attachments_root=cfg.attachments_root,
                generated_root=cfg.generated_root,
                main_gen_scope=cfg.main_gen_scope,
                allowed_system_tools=chosen,
                primary_input_media=cfg.input_media,
                max_image_calls=cfg.max_image_calls,
                get_active_checkpoint_ref=cfg.get_active_checkpoint_ref,
            )
        )
    if "sleep" in chosen:
        built.append(
            build_sleep_tool(
                store=cfg.store,
                run=cfg.run,
                scope_name=cfg.scope_name,
                budget=cfg.budget,
                get_active_checkpoint_ref=cfg.get_active_checkpoint_ref,
                is_child=cfg.is_child,
                delivered_input_seqs=cfg.delivered_input_seqs,
            )
        )
    if cfg.is_main:
        if "export_file" in chosen:
            built.append(
                build_export_file_tool(
                    store=cfg.store,
                    run=cfg.run,
                    allowed_system_tools=chosen,
                    coordinator=cfg.coordinator,
                    get_active_checkpoint_ref=cfg.get_active_checkpoint_ref,
                    completed_calls=cfg.completed_calls,
                    budget=cfg.budget,
                    attachments_root=cfg.attachments_root,
                    generated_root=cfg.generated_root,
                    shared_backend=cfg.shared_backend,
                    shared_root=cfg.shared_root,
                    main_gen_scope=cfg.main_gen_scope,
                )
            )
        if "search_history" in chosen:
            built.append(
                build_search_history_tool(
                    store=cfg.store,
                    run=cfg.run,
                    read_file_enabled="read_file" in chosen,
                    http=cfg.http,
                    budget=cfg.budget,
                    telemetry=cfg.telemetry,
                )
            )
        if "send_update" in chosen:
            built.append(
                build_send_update_tool(
                    store=cfg.store,
                    run=cfg.run,
                    get_active_checkpoint_ref=cfg.get_active_checkpoint_ref,
                )
            )
        if "rename_thread" in chosen:
            built.append(build_rename_thread_tool(store=cfg.store, run=cfg.run))
        if (cfg.mention_agent_enabled or cfg.run.get("peer_calls")) and cfg.staged_handoffs is not None:
            built.append(
                build_mention_agent_tool(
                    store=cfg.store,
                    run=cfg.run,
                    staged_handoffs=cfg.staged_handoffs,
                    get_active_checkpoint_ref=cfg.get_active_checkpoint_ref,
                )
            )
    built.extend(
        build_mcp_resource_tools(
            store=cfg.store,
            run=cfg.run,
            scope_name=cfg.scope_name,
            version_tools=cfg.raw_version_tools or cfg.enabled_external_tools,
            catalog_map=cfg.plugins,
            budget=cfg.budget,
            is_child=cfg.is_child,
        )
    )
    return built


def _resolve_interrupt_read_file_map(
    prior_state: Any,
    *,
    main_read_ok: bool,
    subagent_read_ok: Mapping[str, bool],
) -> dict[str, bool]:
    out: dict[str, bool] = {}
    values = getattr(prior_state, "values", None)
    last_ai: AIMessage | None = None
    if isinstance(values, Mapping):
        for m in reversed(values.get("messages", ())):
            if isinstance(m, AIMessage) and m.tool_calls:
                last_ai = m
                break
    all_tool_calls = list(last_ai.tool_calls) if last_ai is not None else []

    tasks_list = getattr(prior_state, "tasks", ()) or ()
    for fallback_idx, p_task in enumerate(tasks_list):
        interrupts = getattr(p_task, "interrupts", ()) or ()
        if not interrupts:
            continue
        t_name = str(getattr(p_task, "name", "") or "")
        t_path = getattr(p_task, "path", ())
        call_idx: int | None = None
        if (
            isinstance(t_path, tuple)
            and len(t_path) >= 2
            and t_path[0] == "__pregel_push"
            and isinstance(t_path[1], int)
            and not isinstance(t_path[1], bool)
        ):
            call_idx = t_path[1]
        elif t_name == "tools" and len(tasks_list) == len(all_tool_calls):
            call_idx = fallback_idx
        scope_ok = main_read_ok
        if call_idx is not None and 0 <= call_idx < len(all_tool_calls):
            tc = all_tool_calls[call_idx]
            if tc.get("name") == "task" and isinstance(tc.get("args"), Mapping):
                chosen_sub = str(tc["args"].get("subagent_type") or "general-purpose")
                scope_ok = subagent_read_ok.get(chosen_sub, main_read_ok)
        for intr in interrupts:
            iid = getattr(intr, "id", None)
            if isinstance(iid, str) and iid:
                out[iid] = scope_ok
    return out


async def execute_graph(
    store: Store,
    run: Row,
    chat: ChatModel,
    tool: Callable[[str, Row], Awaitable[object]] | None,
) -> None:
    if await asyncio.to_thread(fail_orphaned_writes, store, run):
        await asyncio.to_thread(store.finish, run, "failed", "tool_outcome_unknown")
        return
    prior_writes, prior_unhashed_tools = await asyncio.to_thread(
        completed_write_signatures, store, run
    )
    prior_completed_calls = await asyncio.to_thread(store.task_completed_tool_calls, run["task"])
    budget = await asyncio.to_thread(RunBudget.from_run, run, store)

    async def saved_result(call_id: str, path: str, lines: int) -> None:
        await asyncio.to_thread(store.saved_tool_result, run, call_id, path, lines)

    async def framework_receipt(
        name: str, status: str, model_id: str, call_id: str, evidence: Row
    ) -> None:
        if not await asyncio.to_thread(
            store.tool_call,
            run,
            name,
            {},
            {},
            status,
            model_id,
            call_id,
            framework=True,
            file_evidence=evidence,
        ):
            raise BusinessToolError("superseded")

    main_system_tools = list(run.get("system_tools", SYSTEM_TOOL_NAMES))
    task_enabled = "task" in main_system_tools
    main_system_tools_raw = run.get("system_tools_raw", SYSTEM_TOOL_NAMES)
    all_selected_tools = set(run["tools"])
    catalog = await asyncio.to_thread(mcp.catalog, store, run["ws"], include_removed=True)
    remote = {entry["id"]: entry for entry in catalog if entry["id"] in all_selected_tools}
    enabled = [name for name in run["tools"] if name not in remote or remote[name]["active"]]
    plugins = chat.plugins | remote

    async def _record_business_receipt(
        name: str,
        args: Row,
        result_obj: object,
        status: str,
        model_id: str | None,
        call_id: str,
    ) -> None:
        set_tool_receipt_meta(already_receipted=True)
        if not await asyncio.to_thread(
            store.tool_call, run, name, args, result_obj, status, model_id, call_id
        ):
            raise BusinessToolError("superseded")

    def make_business_call(
        allowed_tools: set[str],
        *,
        scope_name: str = "main",
        gen_root_fn: Callable[[], str] | None = None,
    ) -> BusinessCall:
        scoped_run = run | {"tools": list(allowed_tools)}

        async def business_call(
            name: str, args: Row, call_id: str, model_id: str | None
        ) -> object:
            if name not in allowed_tools:
                raise BusinessToolError("invalid_tool")
            definition = _tool_definition(name, plugins)
            if definition is None:
                raise BusinessToolError("invalid_tool")
            if not await asyncio.to_thread(store.renew, run):
                raise BusinessToolError("superseded")

            missing = missing_required_fields(definition.get("parameters"), args)
            if missing:
                err = {"error": "missing_required_arguments", "missing": missing}
                await _record_business_receipt(name, args, err, "failed", model_id, call_id)
                raise RecoverableToolError(
                    "missing_required_arguments",
                    "Missing required arguments: " + ", ".join(missing),
                    details={"missing": missing},
                )

            read_only = bool(definition.get("read_only"))
            call_key: str | None = None
            idempotency_key: str | None = None
            args_hash: str | None = None
            if not read_only:
                call_key, idempotency_key = write_keys(run, name, call_id, model_id, args)
                args_hash = args_digest(args)
                if run.get("resumed_from_run"):
                    cached, cached_result = await asyncio.to_thread(
                        check_existing_write_across_rerun_chain,
                        store,
                        run,
                        name,
                        call_id,
                        model_id,
                        args,
                    )
                else:
                    cached, cached_result = await asyncio.to_thread(
                        check_existing_write, store, run, call_key
                    )
                if cached:
                    if isinstance(cached_result, Mapping) and cached_result.get(
                        TERMINAL_WRITE_ERROR_KEY
                    ):
                        term_err = str(cached_result[TERMINAL_WRITE_ERROR_KEY])
                        await _record_business_receipt(
                            name, args, {"error": term_err}, "failed", model_id, call_id
                        )
                        raise BusinessToolError(term_err)
                    await asyncio.to_thread(
                        reconcile_cached_write_receipt,
                        store,
                        run,
                        name,
                        args,
                        cached_result,
                        call_id,
                        model_id,
                    )
                    set_tool_receipt_meta(already_receipted=True)
                    return cached_result
                if (name, args_hash) in prior_writes or name in prior_unhashed_tools:
                    await _record_business_receipt(
                        name,
                        args,
                        {"error": "write_replay_ambiguous"},
                        "failed",
                        model_id,
                        call_id,
                    )
                    raise BusinessToolError("write_replay_ambiguous")

            remaining = budget.deadline - time.monotonic()
            if remaining <= 0:
                raise BusinessToolError("run_deadline")

            await asyncio.to_thread(store.trace, run, "tool_request", {"name": name, "id": call_id})
            reserved = False
            cached_hit = False
            state_lock = threading.Lock()
            abort_unsent = False
            dispatched = False
            reserved_by_worker = False
            released_unsent = False
            active_reserve_task: asyncio.Task[tuple[bool, object | None]] | None = None

            def _mark_dispatched() -> None:
                nonlocal dispatched
                with state_lock:
                    dispatched = True

            async def _cleanup_unsent_reservation() -> None:
                nonlocal abort_unsent, released_unsent, reserved
                need_loop_release = False
                with state_lock:
                    if dispatched:
                        return
                    abort_unsent = True
                    if reserved_by_worker and not released_unsent:
                        released_unsent = True
                        need_loop_release = True
                if active_reserve_task is not None and not active_reserve_task.done():
                    with suppress(BaseException):
                        await asyncio.shield(active_reserve_task)
                if need_loop_release and call_key is not None:
                    reserved = False
                    rel_task = asyncio.create_task(
                        asyncio.to_thread(release_write, store, run, call_key)
                    )
                    with suppress(BaseException):
                        await asyncio.shield(rel_task)

            async def reserve_before_send(
                *, mark_dispatched_on_ready: bool = False
            ) -> tuple[bool, object | None] | None:
                nonlocal reserved, cached_hit, active_reserve_task, reserved_by_worker, released_unsent
                if budget.deadline - time.monotonic() <= 0:
                    raise BusinessToolError("run_deadline")
                if call_key is not None and idempotency_key is not None and not reserved:
                    ck = call_key
                    ik = idempotency_key

                    def _reserve_on_worker() -> tuple[bool, object | None]:
                        nonlocal reserved_by_worker, released_unsent
                        is_new, existing_val = reserve_write(
                            store, run, ck, name, ik, args_hash
                        )
                        if is_new:
                            do_worker_release = False
                            with state_lock:
                                if abort_unsent and not dispatched and not released_unsent:
                                    released_unsent = True
                                    do_worker_release = True
                                else:
                                    reserved_by_worker = True
                            if do_worker_release:
                                with suppress(BusinessToolError):
                                    release_write(store, run, ck)
                                return False, None
                        return is_new, existing_val

                    res_task = asyncio.create_task(asyncio.to_thread(_reserve_on_worker))
                    active_reserve_task = res_task
                    try:
                        is_new, existing_val = await asyncio.shield(res_task)
                    except BaseException:
                        await _cleanup_unsent_reservation()
                        raise
                    if not is_new:
                        cached_hit = True
                        return True, existing_val
                    reserved = True
                    if budget.deadline - time.monotonic() <= 0:
                        await _cleanup_unsent_reservation()
                        raise BusinessToolError("run_deadline")
                if mark_dispatched_on_ready:
                    _mark_dispatched()
                return None

            async def reserve_before_mcp_rpc() -> tuple[bool, object | None] | None:
                return await reserve_before_send(mark_dispatched_on_ready=True)

            try:
                result: object
                if str(run.get("eval_tool_mode") or "") == "recorded" and callable(
                    run.get("eval_tool_interceptor")
                ):
                    rec_ok, rec_payload = run["eval_tool_interceptor"](
                        name, remote.get(name), args, read_only=read_only
                    )
                    if not rec_ok:
                        err_code_rec = (
                            "unrecorded_external_write_blocked"
                            if (not read_only and str(rec_payload) == "unrecorded_tool_call")
                            else str(rec_payload)
                        )
                        await _record_business_receipt(
                            name, args, {"error": err_code_rec}, "failed", model_id, call_id
                        )
                        raise RecoverableToolError(
                            err_code_rec,
                            f"Recorded tool fixture not found for '{name}' ({err_code_rec}).",
                        )
                    await _record_business_receipt(
                        name, args, rec_payload, "completed", model_id, call_id
                    )
                    return rec_payload
                elif name in remote:
                    if run.get("declined_mcp_server") == remote[name]["server"] or remote[name][
                        "server"
                    ] in run.get("declined_mcp_servers", ()):
                        set_tool_receipt_meta(already_receipted=True)
                        return {"status": "declined"}

                    async def call_mcp() -> object:
                        params = inspect.signature(mcp.invoke).parameters
                        cur_gen_root = gen_root_fn() if gen_root_fn is not None else "/generated"
                        if "idempotency_key" in params:
                            extra_kw: dict[str, Any] = {}
                            if "scope_name" in params:
                                extra_kw["scope_name"] = scope_name
                            if "generated_root" in params:
                                extra_kw["generated_root"] = cur_gen_root
                            return await mcp.invoke(
                                store,
                                scoped_run,
                                remote[name],
                                args,
                                idempotency_key=idempotency_key,
                                before_call=reserve_before_mcp_rpc,
                                **extra_kw,
                            )
                        cached_res = await reserve_before_send()
                        if cached_res is not None:
                            return cached_res[1]
                        _mark_dispatched()
                        return await mcp.invoke(store, scoped_run, remote[name], args)

                    try:
                        result = await call_mcp()
                    except Problem as exc:
                        if exc.code != "mcp_connection_required":
                            raise
                        if reserved and call_key is not None:
                            await asyncio.to_thread(release_write, store, run, call_key)
                            reserved = False
                        with state_lock:
                            abort_unsent = False
                            dispatched = False
                            reserved_by_worker = False
                            released_unsent = False
                        def _revoked_channel_member() -> bool:
                            from .store import mcp_execution_member

                            eff_member = str(mcp_execution_member(run) or run.get("author") or "")
                            with store.connection() as db:
                                if run.get("mode") != "channel" and store._channel_thread_repo(db, str(run["task"])) is None:
                                    return False
                                return not store.can_access_task(run["ws"], eff_member, run["task"], db=db)

                        if await asyncio.to_thread(_revoked_channel_member):
                            raise BusinessToolError("mcp_connection_required") from exc
                        answer = interrupt(
                            {
                                "text": "Personal connection required: "
                                + remote[name]["server_name"],
                                "mcp_server": remote[name]["server"],
                            }
                        )
                        if answer != "Connection authorized":
                            set_tool_receipt_meta(already_receipted=True)
                            return {"status": "declined"}
                        result = await call_mcp()
                else:
                    if tool is None:
                        raise ValueError("invalid_tool")
                    cached_res = await reserve_before_send()
                    if cached_res is not None:
                        return cached_res[1]
                    deadline_token = PLUGIN_DEADLINE.set(budget.deadline)
                    _mark_dispatched()
                    try:
                        result = await tool(name, args)
                    finally:
                        PLUGIN_DEADLINE.reset(deadline_token)
                if cached_hit:
                    if isinstance(result, Mapping) and result.get(TERMINAL_WRITE_ERROR_KEY):
                        term_err_c = str(result[TERMINAL_WRITE_ERROR_KEY])
                        await _record_business_receipt(
                            name, args, {"error": term_err_c}, "failed", model_id, call_id
                        )
                        raise BusinessToolError(term_err_c)
                    await asyncio.to_thread(
                        reconcile_cached_write_receipt,
                        store,
                        run,
                        name,
                        args,
                        result,
                        call_id,
                        model_id,
                    )
                    set_tool_receipt_meta(already_receipted=True)
                    return result
                if call_key is not None:
                    try:
                        await asyncio.to_thread(complete_write, store, run, call_key, result)
                    except BusinessToolError as fence_exc:
                        if fence_exc.code == "superseded":
                            await _record_business_receipt(
                                name, args, result, "completed", model_id, call_id
                            )
                        raise
            except (httpx.HTTPError, ValueError, KeyError, Problem) as exc:
                code = (
                    f"tool_http_{exc.response.status_code}"
                    if isinstance(exc, httpx.HTTPStatusError)
                    else exc.code if isinstance(exc, Problem) else "tool_failed"
                )
                if code == "mcp_invalid_image_output":
                    if reserved and call_key is not None:
                        await asyncio.to_thread(
                            complete_write,
                            store,
                            run,
                            call_key,
                            {
                                TERMINAL_WRITE_ERROR_KEY: "mcp_invalid_image_output",
                                "error": "mcp_invalid_image_output",
                            },
                        )
                        reserved = False
                    await _record_business_receipt(
                        name,
                        args,
                        {"error": "mcp_invalid_image_output"},
                        "failed",
                        model_id,
                        call_id,
                    )
                    raise BusinessToolError("mcp_invalid_image_output") from exc
                if read_only and code not in _FATAL_SHARED_MCP_CODES:
                    await _record_business_receipt(
                        name, args, {"error": code}, "failed", model_id, call_id
                    )
                    raise RecoverableToolError(code, str(exc)) from exc
                definite = (
                    isinstance(exc, PluginQueueTimeout)
                    or (
                        isinstance(exc, Problem)
                        and exc.definite
                        and exc.code in _DEFINITE_REJECTION_CODES
                    )
                    or (
                        isinstance(exc, httpx.HTTPStatusError)
                        and exc.response.status_code in _DEFINITE_HTTP_REJECTIONS
                    )
                )
                if reserved and call_key is not None and not definite:
                    try:
                        await asyncio.to_thread(mark_uncertain, store, run, call_key)
                    except BusinessToolError as fence_exc:
                        if fence_exc.code == "superseded":
                            await _record_business_receipt(
                                name,
                                args,
                                {"error": "tool_outcome_unknown"},
                                "failed",
                                model_id,
                                call_id,
                            )
                        raise
                    await _record_business_receipt(
                        name,
                        args,
                        {"error": "tool_outcome_unknown"},
                        "failed",
                        model_id,
                        call_id,
                    )
                    raise BusinessToolError("tool_outcome_unknown") from exc
                if reserved and call_key is not None:
                    try:
                        await asyncio.to_thread(release_write, store, run, call_key)
                    except BusinessToolError as fence_exc:
                        if fence_exc.code == "superseded":
                            await _record_business_receipt(
                                name, args, {"error": code}, "failed", model_id, call_id
                            )
                        raise
                await _record_business_receipt(
                    name, args, {"error": code}, "failed", model_id, call_id
                )
                raise BusinessToolError(code) from exc
            except BaseException:
                await _cleanup_unsent_reservation()
                raise

            await _record_business_receipt(name, args, result, "completed", model_id, call_id)
            return result

        return business_call

    branch_tid = _checkpoint_thread_id(run)
    config: RunnableConfig = {"configurable": {"thread_id": branch_tid}}
    telemetry = RunTelemetry.from_run(store, run)
    if telemetry.watchdog is not None:
        await asyncio.to_thread(
            store.update_watchdog_summary, run, telemetry.watchdog.summary()
        )

    main_read_ok = "read_file" in main_system_tools
    is_checkpoint_resume = bool(
        run.get("rerun_from_checkpoint") or run.get("takeover_active_checkpoint")
    )
    selected_skills = await asyncio.to_thread(skills.bound, store, run)
    skill_mount = SkillBackend(store, run, selected_skills) if selected_skills else None
    pre_unlocked_mcp_wires = await _run_turn0_decision_preflight(
        store,
        chat,
        run=run,
        telemetry=telemetry,
        branch_tid=branch_tid,
        enabled=enabled,
        plugins=plugins,
        main_read_ok=main_read_ok,
        is_checkpoint_resume=is_checkpoint_resume,
        budget=budget,
        bound_skills=selected_skills,
    )

    model = await ScopeModel.create_for_scope(
        http=chat.http,
        base_url=chat.base,
        api_key=chat.key,
        model_name=run["model"],
        store=store,
        run=run,
        budget=budget,
        telemetry=telemetry,
        stage="agent",
        fallback_stage="fallback",
    )
    gp_model: ScopeModel | None = (
        model.for_scope("sub:general-purpose") if task_enabled else None
    )
    grader_model: ScopeModel | None = (
        model.for_scope("grader") if run.get("rubric") else None
    )
    rubric_evaluations: list[Row] = []

    async def async_on_rubric_eval(evaluation: RubricEvaluation) -> None:
        ev = dict(evaluation)
        rubric_evaluations.append(ev)
        await asyncio.to_thread(store.trace, run, "rubric_evaluation", ev)

    instructions = execution_instructions(run["instructions"])

    main_sys_raw_seq: Sequence[str] | None = (
        None
        if main_system_tools_raw is None
        else [str(x) for x in main_system_tools_raw]
    )
    legacy_checkpoint_ai_ids: set[str] = set()

    failed_ref: Row | None = None
    candidate_draft: str | None = None
    try:
        await asyncio.to_thread(prepare_checkpoint_stream, store, run)
        async with mcp.run_sessions(), store.db.async_checkpointer_pool() as pg_pool:
            saver = FencedAsyncPostgresSaver(pg_pool, run=run)
            initial_snap = await saver.aget_tuple(config)
            existing_state_paths: set[str] = set()
            if initial_snap is not None:
                ch_vals = initial_snap.checkpoint.get("channel_values")
                if isinstance(ch_vals, Mapping) and isinstance(ch_vals.get("files"), Mapping):
                    existing_state_paths = {
                        str(k) for k, v in ch_vals["files"].items() if v is not None
                    }
            attachments_root, generated_root = await asyncio.to_thread(
                resolve_task_mount_prefixes,
                store,
                str(run["task"]),
                existing_state_paths=existing_state_paths,
            )
            shared_root = await asyncio.to_thread(
                resolve_shared_mount_prefix,
                store,
                str(run["task"]),
                existing_state_paths=existing_state_paths,
            )
            if run.get("agent_id") and run.get("version"):
                if bool(run.get("is_eval")):
                    run["sandbox_context"] = {}
                else:
                    from .sandbox_journal import Project

                    try:
                        run["sandbox_context"] = await asyncio.to_thread(
                            Project(store, run).context, existing_state_paths
                        )
                    except Problem as exc:
                        if exc.code == "channel_access_revoked":
                            raise FatalRunError(exc.code) from exc
                        raise
                run["sandbox_roots"] = [attachments_root, generated_root, shared_root]
            shared_backend = await asyncio.to_thread(
                SharedThreadBackend,
                store=store,
                run=run,
                mount_prefix=shared_root,
            )
            active_roster = list(run.get("active_roster") or ())
            is_multi_agent = len(active_roster) >= 2
            main_gen_scope = (
                f"main-{run['agent_id']}"
                if (is_multi_agent and run.get("agent_id"))
                else "main"
            )
            mention_agent_enabled = is_multi_agent and can_mention_peers_for_system_tools(
                main_system_tools
            )
            max_hops = team_max_hops()
            hop_index = int(run.get("hop_index") or 0)
            staged_handoffs: list[dict[str, Any]] = []
            if is_multi_agent:
                peer_desc = ", ".join(
                    f"{p.get('name', p.get('agent_id'))} (@{p['handle']})"
                    for p in active_roster
                    if str(p.get("agent_id") or p.get("id")) != str(run.get("agent_id") or "")
                )
                instructions += (
                    f"\nShared thread roster peers: {peer_desc}. "
                    f"Thread-shared files live under `{shared_root}/`. "
                    + (
                        f"Use `mention_agent` (remaining hops: {max(0, max_hops - hop_index)}/{max_hops}) "
                        "with wait=true to get peer results before continuing, or omit wait to hand off "
                        "on success. Writing `@handle` in plain reply prose "
                        "does not trigger another Agent."
                        if mention_agent_enabled
                        else "Writing `@handle` in plain reply prose does not trigger another Agent."
                    )
                )

            async def get_active_checkpoint_ref() -> dict[str, Any] | None:
                cur_snap = await saver.aget_tuple(config)
                if cur_snap is None:
                    return None
                cp_id = cur_snap.checkpoint.get("id")
                if not cp_id:
                    return None
                ref_out: dict[str, Any] = {
                    "lease": str(run["lease"]),
                    "checkpoint_id": str(cp_id),
                    "branch_thread_id": branch_tid,
                }
                if shared_backend.last_seen_revisions:
                    ref_out["shared_revisions"] = dict(shared_backend.last_seen_revisions)
                return ref_out

            peer_supplements = (
                tuple(
                    _peer_update_message(u, attachments_root, main_read_ok)
                    for u in run.get("peer_updates", ())
                )
                if (run["interrupt_id"] or run.get("resume_payload")) and not run.get("peer_resume")
                else ()
            )
            supplements = peer_supplements + tuple(
                HumanMessage(
                    content=str(item["text"])
                    + format_attachment_manifest(
                        item.get("attachments", ()),
                        attachments_root=attachments_root,
                        read_file_enabled=main_read_ok,
                    ),
                    id=f"input-{item['seq']}",
                )
                for item in run["engine_inputs"]
                if (run["interrupt_id"] or run.get("resume_payload")) and item["question_id"] is None
            )

            live_delivered_seqs: set[int] = {
                int(item["seq"])
                for item in run.get("engine_inputs", ())
                if not (run["interrupt_id"] or run.get("resume_payload"))
                or item.get("question_id") is not None
            }

            async def poll_live_supplements() -> list[HumanMessage]:
                rows = await asyncio.to_thread(store.peek_eligible_live_supplements, run)
                for r in rows:
                    live_delivered_seqs.add(int(r["seq"]))
                return [
                    HumanMessage(
                        content=str(r["text"])
                        + format_attachment_manifest(
                            r.get("attachments", ()),
                            attachments_root=attachments_root,
                            read_file_enabled=main_read_ok,
                        ),
                        id=f"input-{r['seq']}",
                    )
                    for r in rows
                ]

            conversation = ConversationMiddleware(supplements)
            if hasattr(conversation, "poll_live_supplements"):
                conversation.poll_live_supplements = poll_live_supplements

            main_file_coordinator = ScopeFileCoordinator()
            gp_file_coordinator: ScopeFileCoordinator | None = (
                ScopeFileCoordinator() if task_enabled else None
            )
            gp_sys_tools = effective_scope_system_tools(main_system_tools, is_child=True)
            subagent_read_ok: dict[str, bool] = {
                "general-purpose": ("read_file" in gp_sys_tools)
            }
            delegate_descriptors: list[dict[str, Any]] = [
                {
                    "subagent_type": "general-purpose",
                    "name": "general-purpose",
                    "model": str(run["model"]),
                    "model_inherited": True,
                    "description": "Built-in general-purpose subagent inheriting parent non-main tools.",
                }
            ]

            effective_agent_id = str(run.get("agent_id") or run.get("task_agent_id") or "")
            eff_mem_user = str(run.get("initiating_user") or run.get("author") or "")
            eff_author_user = str(run.get("author") or eff_mem_user)
            eff_mem_agent = effective_agent_id or "general"

            def _resolve_memory_context() -> tuple[bool, bool, bool, bool]:
                from . import channels

                ws_id = str(run.get("ws") or "workspace")
                if bool(run.get("is_eval")):
                    prefixes_ev = [
                        agentos_memory.memory_store_prefix(ws_id, "workspace", "*"),
                        agentos_memory.memory_store_prefix(ws_id, "agent", eff_mem_agent),
                    ]
                    with store.connection() as db:
                        has_ev_files = (
                            db.execute(
                                """SELECT 1 FROM store
                                   WHERE prefix = ANY(%s)
                                     AND NOT COALESCE((value->>'deleted')::boolean, FALSE)
                                   LIMIT 1""",
                                (prefixes_ev,),
                            ).fetchone()
                            is not None
                        )
                    return (
                        False,
                        False,
                        False,
                        has_ev_files or bool(run.get("eval_memory_seed_files")),
                    )
                acting_uids = sorted({u for u in (eff_mem_user, eff_author_user) if u})
                with store.connection() as db:
                    allow_u = (
                        bool(eff_mem_user)
                        and eff_author_user == eff_mem_user
                        and agentos_memory.is_private_single_user_thread(
                            db, str(run["task"]), eff_mem_user
                        )
                    )
                    can_w_ws = False
                    can_w_ag = False
                    if allow_u and acting_uids:
                        u_rows = {
                            str(ur["id"]): ur
                            for ur in db.execute(
                                "SELECT id, ws, username FROM users WHERE ws = %s AND id = ANY(%s)",
                                (ws_id, acting_uids),
                            ).fetchall()
                        }
                        if len(u_rows) == len(acting_uids):
                            adm_by_uid = {
                                uid_k: channels.is_workspace_admin(
                                    {
                                        "id": uid_k,
                                        "ws": ws_id,
                                        "username": str(u_rows[uid_k]["username"]),
                                    }
                                )
                                for uid_k in acting_uids
                            }
                            can_w_ws = all(adm_by_uid.values())
                            can_w_ag = all(
                                agentos_memory.can_user_write_memory_scope(
                                    db,
                                    ws=ws_id,
                                    user_id=uid_k,
                                    is_admin=adm_by_uid[uid_k],
                                    scope="agent",
                                    scope_id=eff_mem_agent,
                                )
                                for uid_k in acting_uids
                            )
                    prefixes = [
                        agentos_memory.memory_store_prefix(ws_id, "workspace", "*"),
                        agentos_memory.memory_store_prefix(ws_id, "agent", eff_mem_agent),
                    ]
                    if allow_u and eff_mem_user:
                        prefixes.append(
                            agentos_memory.memory_store_prefix(ws_id, "user", eff_mem_user)
                        )
                    has_files = (
                        db.execute(
                            """SELECT 1 FROM store
                               WHERE prefix = ANY(%s)
                                 AND NOT COALESCE((value->>'deleted')::boolean, FALSE)
                               LIMIT 1""",
                            (prefixes,),
                        ).fetchone()
                        is not None
                    )
                return allow_u, can_w_ag, can_w_ws, has_files

            allow_user_memory, can_write_agent_mem, can_write_ws_mem, has_existing_mem_files = (
                await asyncio.to_thread(_resolve_memory_context)
            )
            run["allow_user_memory"] = allow_user_memory
            has_memory_collision = any(
                p == "/memory" or p.startswith("/memory/") for p in existing_state_paths
            )
            memory_backend: agentos_memory.MemoryMountBackend | None = (
                None
                if has_memory_collision
                else agentos_memory.MemoryMountBackend(
                    store=store,
                    http=chat.http,
                    ws=str(run.get("ws") or "workspace"),
                    agent_id=eff_mem_agent,
                    user_id=eff_mem_user,
                    allow_user_memory=allow_user_memory,
                    can_write_agent=can_write_agent_mem,
                    can_write_workspace=can_write_ws_mem,
                    execution_mode=str(run.get("execution_mode") or "act"),
                    run=run,
                    budget=budget,
                    telemetry=telemetry,
                    task_id=str(run["task"]),
                    author_user=eff_author_user,
                    overlay_files=(
                        dict(run["eval_memory_seed_files"])
                        if isinstance(run.get("eval_memory_seed_files"), Mapping)
                        else None
                    ),
                )
            )
            eff_ctx_win = int(run.get("context_window") or DEFAULT_CONTEXT_WINDOW)
            enable_mem_middleware = (
                memory_backend is not None
                and bool(set(main_system_tools) & {"read_file", "ls", "glob", "grep", "write_file", "edit_file"})
                and (has_existing_mem_files or eff_ctx_win >= 8192)
            )
            memory_sources: list[str] | None = (
                [
                    "/memory/workspace/AGENTS.md",
                    "/memory/agent/AGENTS.md",
                    *(["/memory/user/AGENTS.md"] if allow_user_memory else []),
                ]
                if enable_mem_middleware
                else None
            )

            image_binding_map: Mapping[str, Any] | None = (
                dict(run["image_binding"])
                if isinstance(run.get("image_binding"), Mapping)
                else None
            )
            max_image_calls_cfg = int(run.get("max_image_calls") or 8)
            main_agent_name = str(run.get("agent_name") or run.get("agent_id") or "Agent")
            main_extra_sys = build_scope_extra_system_tools(
                ScopeExtraToolsConfig(
                    store=store,
                    run=run,
                    system_tools=main_system_tools,
                    scope_name="main",
                    agent_id=str(run.get("agent_id") or "general"),
                    agent_name=main_agent_name,
                    agent_version=int(run.get("version") or 1),
                    is_child=False,
                    model_name=str(run["model"]),
                    connection_name=(
                        str(run["connection_name"]) if run.get("connection_name") else None
                    ),
                    model_inherited=(run.get("revision") is None),
                    context_window=int(run.get("context_window") or DEFAULT_CONTEXT_WINDOW),
                    input_media=list(run.get("input_media") or ()),
                    enabled_external_tools=enabled,
                    plugins=plugins,
                    bound_skills=selected_skills,
                    delegates=delegate_descriptors if task_enabled else (),
                    budget=budget,
                    coordinator=main_file_coordinator,
                    attachments_root=attachments_root,
                    generated_root=generated_root,
                    get_active_checkpoint_ref=get_active_checkpoint_ref,
                    is_main=True,
                    completed_calls=prior_completed_calls,
                    raw_version_tools=list(run["tools"]),
                    delivered_input_seqs=live_delivered_seqs,
                    shared_backend=shared_backend,
                    shared_root=shared_root,
                    main_gen_scope=main_gen_scope,
                    mention_agent_enabled=mention_agent_enabled,
                    peer_agents=active_roster,
                    hop_index=hop_index,
                    max_hops=max_hops,
                    staged_handoffs=staged_handoffs,
                    http=chat.http,
                    image_binding=image_binding_map,
                    max_image_calls=max_image_calls_cfg,
                    effective_agent_id=effective_agent_id,
                    memory_backend=memory_backend,
                    telemetry=telemetry,
                )
            )
            gp_extra_sys: list[BaseTool] | None = (
                build_scope_extra_system_tools(
                    ScopeExtraToolsConfig(
                        store=store,
                        run=run,
                        system_tools=gp_sys_tools,
                        scope_name="main",
                        agent_id="general-purpose",
                        agent_name="general-purpose",
                        agent_version=int(run.get("version") or 1),
                        is_child=True,
                        model_name=str(run["model"]),
                        connection_name=(
                            str(run["connection_name"]) if run.get("connection_name") else None
                        ),
                        model_inherited=True,
                        context_window=int(run.get("context_window") or DEFAULT_CONTEXT_WINDOW),
                        input_media=list(run.get("input_media") or ()),
                        enabled_external_tools=enabled,
                        plugins=plugins,
                        bound_skills=selected_skills,
                        delegates=(),
                        budget=budget,
                        coordinator=gp_file_coordinator or main_file_coordinator,
                        attachments_root=attachments_root,
                        generated_root=generated_root,
                        get_active_checkpoint_ref=get_active_checkpoint_ref,
                        is_main=False,
                        raw_version_tools=list(run["tools"]),
                        delivered_input_seqs=live_delivered_seqs,
                        shared_backend=shared_backend,
                        shared_root=shared_root,
                        main_gen_scope=main_gen_scope,
                        mention_agent_enabled=False,
                        peer_agents=active_roster,
                        hop_index=hop_index,
                        max_hops=max_hops,
                        http=chat.http,
                        image_binding=image_binding_map,
                        max_image_calls=max_image_calls_cfg,
                        effective_agent_id=effective_agent_id,
                        memory_backend=memory_backend,
                        telemetry=telemetry,
                    )
                )
                if task_enabled
                else None
            )
            extra_routes: dict[str, BackendProtocol] = {
                f"{attachments_root}/": ThreadAttachmentsBackend(
                    store, str(run["task"]), attachments_root
                ),
                f"{generated_root}/": ThreadGeneratedBackend(
                    store,
                    str(run["task"]),
                    generated_root,
                    effective_agent_id=effective_agent_id,
                ),
                f"{shared_root}/": shared_backend,
            }
            if memory_backend is not None:
                extra_routes["/memory/"] = memory_backend
            graph = build_graph(
                model,
                instructions,
                enabled,
                plugins,
                make_business_call(
                    set(enabled),
                    scope_name=main_gen_scope,
                    gen_root_fn=lambda: generated_root,
                ),
                saver,
                framework_receipt=framework_receipt,
                saved_result=saved_result,
                skill_mount=skill_mount,
                extra_routes=extra_routes,
                budget=budget,
                conversation=conversation,
                grader_model=grader_model,
                async_tool_receipts_loader=lambda: asyncio.to_thread(
                    store.task_business_receipts, run["task"], run["id"]
                ),
                async_on_rubric_evaluation=(
                    async_on_rubric_eval if grader_model is not None else None
                ),
                completed_calls=prior_completed_calls,
                telemetry=telemetry,
                is_rerun=is_checkpoint_resume,
                system_tools=main_system_tools,
                system_tools_raw=main_sys_raw_seq,
                extra_system_tools=main_extra_sys,
                replay_only=frozenset() if mention_agent_enabled else frozenset({"mention_agent"}),
                gp_model=gp_model,
                gp_extra_system_tools=gp_extra_sys,
                attachments_root=attachments_root,
                generated_root=generated_root,
                shared_root=shared_root,
                main_gen_scope=main_gen_scope,
                effective_agent_id=effective_agent_id,
                legacy_checkpoint_ai_ids=legacy_checkpoint_ai_ids,
                main_file_coordinator=main_file_coordinator,
                gp_file_coordinator=gp_file_coordinator,
                compact_context=(store, run),
                get_active_checkpoint_ref=get_active_checkpoint_ref,
                pre_unlocked_mcp_wires=pre_unlocked_mcp_wires,
                approval_policy=(
                    "none"
                    if (
                        bool(run.get("is_eval"))
                        and str(run.get("eval_expected_status") or "completed") != "waiting"
                    )
                    else str(run.get("approval_policy") or "none")
                ),
                execution_mode=str(run.get("execution_mode") or "act"),
                memory_sources=memory_sources,
            )
            prior_state = await graph.aget_state(config, subgraphs=is_checkpoint_resume)
            last_prior_ai_id: str | None = None
            for p_msg in prior_state.values.get("messages", ()):
                if isinstance(p_msg, AIMessage) and p_msg.id:
                    legacy_checkpoint_ai_ids.add(str(p_msg.id))
                    last_prior_ai_id = str(p_msg.id)
            prior_snap = await saver.aget_tuple(config)
            if is_checkpoint_resume and prior_snap is not None:
                rehydrate_turn_overlay_from_pending_writes(
                    main_file_coordinator,
                    getattr(prior_snap, "pending_writes", None),
                    owning_turn_id=last_prior_ai_id,
                )
            subagent_snaps: list[Any] = []
            if is_checkpoint_resume:
                sub_namespaces = await asyncio.to_thread(
                    _distinct_subagent_checkpoint_namespaces, store, branch_tid
                )
                for sub_ns in sub_namespaces:
                    sub_cfg: RunnableConfig = {
                        "configurable": {"thread_id": branch_tid, "checkpoint_ns": sub_ns}
                    }
                    sub_snap = await saver.aget_tuple(sub_cfg)
                    if sub_snap is not None:
                        sub_msgs = _tuple_messages(sub_snap)
                        if not sub_msgs:
                            sub_msgs = await _reconstruct_delta_messages(saver, sub_snap.config)
                        subagent_snaps.append((sub_msgs, sub_snap))
            prior_completed_calls.update(
                _checkpoint_finished_calls(prior_state, prior_snap, subagent_snaps)
            )
            interrupt_read_map = _resolve_interrupt_read_file_map(
                prior_state,
                main_read_ok=main_read_ok,
                subagent_read_ok=subagent_read_ok,
            )
            has_pending_interrupt = any(
                getattr(t_item, "interrupts", None)
                for t_item in getattr(prior_state, "tasks", ())
            )
            needs_resume_command = bool(
                has_pending_interrupt
                and (run.get("resume_payload") is not None or run.get("peer_resume"))
            )
            inputs: dict[str, Any] | Command[str] | None = (
                None
                if (is_checkpoint_resume and not needs_resume_command)
                else graph_input(
                    run,
                    attachments_root=attachments_root,
                    main_read_file=main_read_ok,
                    interrupt_read_file_by_id=interrupt_read_map,
                )
            )
            prior_count = len(prior_state.values.get("messages", ()))
            # A crash can also land after the final graph checkpoint but before
            # Store.finish. Publish that answer without submitting the prompt again.
            terminal_takeover = bool(
                run.get("takeover_active_checkpoint")
                and run.get("sandbox_target")
                and not prior_state.next
                and prior_count
                and isinstance(prior_state.values["messages"][-1], AIMessage)
                and not prior_state.values["messages"][-1].tool_calls
            )
            if inputs is None and not prior_state.next and not terminal_takeover:
                inputs = graph_input(
                    run,
                    attachments_root=attachments_root,
                    main_read_file=main_read_ok,
                    interrupt_read_file_by_id=interrupt_read_map,
                )
            if isinstance(inputs, dict) and prior_count == 0:
                prior_count = len(inputs.get("messages", ()))

            try:
                with bind_span_context(telemetry.root_context()):
                    result = (
                        dict(prior_state.values) if terminal_takeover
                        else await graph.ainvoke(inputs, config, durability="sync")
                    )
            except Exception as inner_exc:
                if not (isinstance(inner_exc, BusinessToolError) and str(inner_exc) == "superseded"):
                    snap = await saver.aget_tuple(config)
                    st = await graph.aget_state(config)
                    if snap is not None and st.next:
                        failed_ref = {
                            "lease": run["lease"],
                            "checkpoint_id": snap.checkpoint["id"],
                            "branch_thread_id": branch_tid,
                            **(
                                {"shared_revisions": dict(shared_backend.last_seen_revisions)}
                                if shared_backend.last_seen_revisions
                                else {}
                            ),
                        }
                    candidate_draft = _extract_candidate_draft(
                        list(st.values.get("messages", ())),
                        prior_count,
                    )
                raise

            checkpoint = await saver.aget_tuple(config)
            if checkpoint is None:
                raise RuntimeError("Deep Agents did not persist the executed thread")
            ref = {
                "lease": run["lease"],
                "checkpoint_id": checkpoint.checkpoint["id"],
                "branch_thread_id": branch_tid,
                **(
                    {"shared_revisions": dict(shared_backend.last_seen_revisions)}
                    if shared_backend.last_seen_revisions
                    else {}
                ),
            }
            pending = result.get("__interrupt__", ())
            cancel_ref = None
            if pending and (
                run.get("trigger_kind") == "agent_handoff"
                or any(
                    isinstance(it.value, dict) and it.value.get("kind") == "peer_wait"
                    for it in pending
                )
            ):
                from langgraph.checkpoint.base import empty_checkpoint

                snapshot = await graph.aget_state(config)
                clean = empty_checkpoint()
                values = dict(snapshot.values)
                history = list(values.get("messages", ()))
                last_ai = next((m for m in reversed(history) if isinstance(m, AIMessage)), None)
                if last_ai:
                    finished = {
                        m.tool_call_id
                        for m in history[history.index(last_ai) + 1 :]
                        if isinstance(m, ToolMessage)
                    }
                    for call in last_ai.tool_calls:
                        if call["id"] not in finished:
                            history.append(
                                ToolMessage(
                                    content="Cancelled",
                                    tool_call_id=str(call["id"]),
                                    name=call["name"],
                                )
                            )
                values["messages"] = history
                clean["channel_values"] = values
                clean["channel_versions"] = {
                    key: saver.get_next_version(None, None) for key in values
                }
                cancellation_lease = uid()
                cancellation_tid = f"{run['thread_id']}:{run['agent_id']}:{cancellation_lease}"
                await saver.aput(
                    {"configurable": {"thread_id": cancellation_tid, "checkpoint_ns": ""}},
                    clean,
                    {"source": "update", "step": 0, "parents": {}},
                    clean["channel_versions"],
                )
                cancel_ref = {
                    **ref,
                    "lease": cancellation_lease,
                    "branch_thread_id": cancellation_tid,
                    "checkpoint_id": clean["id"],
                }
            input_seq = None
            delivered = {item.id for item in result["messages"]}
            delivered_seqs: set[int] = {
                int(mid.removeprefix("input-"))
                for mid in delivered
                if isinstance(mid, str)
                and mid.startswith("input-")
                and mid.removeprefix("input-").isdigit()
            }
            for item in run.get("engine_inputs", ()):
                iseq = int(item["seq"])
                if not pending or item.get("question_id") is not None or f"input-{iseq}" in delivered:
                    delivered_seqs.add(iseq)
            if pending and any(m.id not in delivered for m in supplements):
                input_seq = run["checkpoint_input_seq"]

            prior_qids = {
                q["interrupt_id"]: q["question_id"]
                for q in run.get("pending_questions", ())
                if q.get("interrupt_id") and q.get("question_id")
            }
            questions: list[Row] = []
            peer_calls: list[Row] = []
            for item in pending:
                val = item.value
                if isinstance(val, dict) and val.get("kind") == "peer_wait":
                    order = next(
                        (
                            [str(c["id"]) for c in msg.tool_calls]
                            for msg in reversed(result["messages"])
                            if isinstance(msg, AIMessage) and msg.id == val.get("model_turn")
                        ),
                        [],
                    )
                    peer_calls.append({**val, "interrupt_id": item.id, "call_order": order})
                    continue
                if isinstance(val, Mapping) and isinstance(val.get("action_requests"), list):
                    wire_meta: dict[str, tuple[str, str | None]] = {}
                    for tid, tdef in plugins.items():
                        disp_n = str(tdef.get("remote_name") or tdef.get("name") or tid)
                        srv_n = str(tdef["server_name"]) if tdef.get("server_name") else None
                        wire_meta[wire_name(tid)] = (disp_n, srv_n)
                    action_items: list[dict[str, Any]] = []
                    for ar in val["action_requests"]:
                        if not isinstance(ar, Mapping):
                            continue
                        w_name = str(ar.get("name") or "tool")
                        disp_name, srv_name = wire_meta.get(w_name, (w_name, None))
                        raw_ar_args = ar.get("args")
                        clean_args = (
                            redact_value(dict(raw_ar_args))
                            if isinstance(raw_ar_args, Mapping)
                            else {}
                        )
                        action_items.append(
                            {
                                "wire_name": w_name,
                                "name": disp_name,
                                "server_name": srv_name,
                                "args": clean_args,
                            }
                        )
                    summary_names = ", ".join(a["name"] for a in action_items) or "tool"
                    questions.append(
                        {
                            "question_id": prior_qids.get(item.id) or uid(),
                            "interrupt_id": item.id,
                            "kind": "tool_approval",
                            "text": f"Tool execution requires approval: {summary_names}",
                            "options": [],
                            "mcp_server": None,
                            "action_requests": action_items,
                        }
                    )
                    continue
                q_text = val["text"] if isinstance(val, dict) else str(val)
                q_opts = val.get("options") if isinstance(val, dict) else None
                q_srv = val.get("mcp_server") if isinstance(val, dict) else None
                q_entry: Row = {
                    "question_id": prior_qids.get(item.id) or uid(),
                    "interrupt_id": item.id,
                    "text": q_text,
                    "options": list(q_opts) if isinstance(q_opts, list) else [],
                    "mcp_server": q_srv,
                }
                if isinstance(val, dict) and val.get("kind") == "watchdog":
                    q_entry["kind"] = "watchdog"
                    if isinstance(val.get("option_defs"), list):
                        q_entry["option_defs"] = list(val["option_defs"])
                    if isinstance(val.get("watchdog"), dict):
                        q_entry["watchdog"] = dict(val["watchdog"])
                elif isinstance(val, dict) and val.get("kind") == "rename_thread":
                    q_entry["kind"] = "rename_thread"
                    q_entry["proposed_title"] = val.get("proposed_title")
                    q_entry["title_revision"] = val.get("title_revision")
                    q_entry["owner"] = val.get("owner")
                questions.append(q_entry)

            rubric_summary: Row | None = None
            if peer_calls and not questions:
                state, text, options, interrupt_id = "awaiting_children", "", None, None
            elif questions:
                first = questions[0]
                state = "awaiting_children" if peer_calls else "waiting"
                text = str(first["text"])
                options = first["options"] or None
                interrupt_id = str(first["interrupt_id"])
                if first.get("kind") == "watchdog" and telemetry.watchdog is not None:
                    wd_q = (
                        dict(first["watchdog"])
                        if isinstance(first.get("watchdog"), dict)
                        else {}
                    )
                    telemetry.watchdog.record_confirmed_action(
                        decision_id=str(wd_q.get("decision_id") or uid()),
                        action="pause",
                        reason=str(wd_q.get("reason") or "repeat_error"),
                        stage="agent",
                        outcome="waiting",
                    )
            else:
                state = "completed"
                text = result["messages"][-1].text
                options = None
                interrupt_id = None
                if rubric_evaluations:
                    last_eval = rubric_evaluations[-1]
                    res_code = last_eval.get("result")
                    unverified = bool(
                        last_eval.get("unverified")
                        or res_code in {"grader_error", "max_iterations_reached", "failed"}
                    )
                    rubric_summary = {
                        "rubric_result": res_code,
                        **({"unverified": True} if unverified else {}),
                    }

        if run.get("sandbox_target") and (peer_calls or (state == "completed" and staged_handoffs)):
            from .sandbox_tools import engine

            # Retention is optional. Access is checked again at dispatch.
            with suppress(Exception):
                await engine(store, run).handoff()
        suppress_msg = bool(run.get("mode") == "rename_confirm" and state == "waiting")
        await asyncio.to_thread(
            store.finish,
            run,
            state,
            text,
            checkpoint_ref=ref,
            checkpoint_input_seq=input_seq,
            interrupt_id=interrupt_id,
            question_options=options,
            pending_questions=questions or None,
            rubric_summary=rubric_summary,
            watchdog_summary=telemetry.watchdog.summary()
            if telemetry.watchdog is not None
            else None,
            delivered_input_seqs=delivered_seqs,
            suppress_message=suppress_msg or bool(peer_calls and not questions),
            peer_calls=peer_calls,
            cancel_checkpoint=cancel_ref,
            staged_handoffs=staged_handoffs if state == "completed" else None,
        )
        if state == "completed" and not bool(run.get("is_eval")) and run.get("ws") and run.get("task"):
            with suppress(Exception):
                await agentos_memory.index_thread_messages(
                    store,
                    chat.http,
                    ws=str(run["ws"]),
                    task_id=str(run["task"]),
                    max_rows=16,
                )
    except Exception as exc:
        if isinstance(exc, BusinessToolError):
            code = str(exc)
            if code == "superseded":
                return
            partial = exc.partial_text or candidate_draft
        elif isinstance(exc, GraphRecursionError):
            code = "step_limit"
            partial = candidate_draft
        elif not database_busy(exc):
            code = run_failure_code(exc)
            partial = candidate_draft
        else:
            raise
        await asyncio.to_thread(
            store.finish,
            run,
            "failed",
            code,
            partial_text=partial,
            failed_checkpoint_ref=failed_ref,
            watchdog_summary=telemetry.watchdog.summary()
            if telemetry.watchdog is not None
            else None,
        )
