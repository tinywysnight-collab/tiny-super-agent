"""Version-authorized supplemental tools for the main agent and its helper."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

from langchain.tools import ToolRuntime
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .context_tools import current_parent_task_call
from .deep_model import FatalRunError, RunBudget
from .sandbox_engine import Engine
from .sandbox_journal import Project, Slot
from .store import Problem, Row, Store
from .tool_lifecycle import (
    ToolProblem,
    current_tool_lifecycle,
    set_tool_receipt_meta,
    wrap_standalone_lifecycle,
)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    source: str
    destination: str


class Execution(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    command: str | None = None
    cwd: str | None = None
    timeout_seconds: int | None = Field(default=None, ge=1, le=600)
    background: bool | None = None
    inputs: list[Input] | None = Field(default=None, min_length=1, max_length=64)


CheckpointReader = Callable[[], Awaitable[Row | None]]


def engine(store: Store, run: Row, checkpoint: Row | None = None) -> Engine:
    from .sandbox_provider import OpenSandbox

    return Engine(Project(store, run, checkpoint=checkpoint), OpenSandbox())


async def for_tool(store: Store, run: Row, reader: CheckpointReader | None) -> Engine:
    # Both graph scopes must retain the parent turn that owns the invocation.
    checkpoint = await reader() if reader else None
    if (
        not checkpoint
        or not checkpoint.get("checkpoint_id")
        or checkpoint.get("lease") != run["lease"]
    ):
        raise ToolProblem("sandbox_missing_identity")
    return engine(store, run, checkpoint)


def _next_helper_sandbox_ordinal(run: Row | None, parent_pair: tuple[str, str], call_id: str) -> int:
    if run is None:
        return 1
    tracker = run.setdefault("_helper_sandbox_ordinals", {})
    by_call, seq = tracker.get(parent_pair, ({}, 0))
    if call_id and call_id in by_call:
        return int(by_call[call_id])
    seq = int(seq) + 1
    if call_id:
        by_call[call_id] = seq
    tracker[parent_pair] = (by_call, seq)
    return seq


def _resolve_subagent_sandbox_ordinal(
    state: Any, call_id: str, run: Row | None
) -> int | None:
    if not call_id or not isinstance(state, Mapping):
        return None
    msgs = state.get("messages")
    if not isinstance(msgs, Sequence):
        return None
    from .sandbox_files import routed

    ctx = (run or {}).get("sandbox_context") or {}
    root = ctx.get("root")
    baseline = bool(ctx.get("read_only_baseline"))

    def _is_sb_call(tc: Mapping[str, Any]) -> bool:
        tname = str(tc.get("name") or "")
        if tname == "execute":
            return True
        if not root:
            return False
        raw_args = tc.get("args")
        targs: Row = dict(raw_args) if isinstance(raw_args, Mapping) else {}
        return bool(routed(root, tname, targs, baseline=baseline))

    owning_idx: int | None = None
    pos_in_turn = 0
    for idx in range(len(msgs) - 1, -1, -1):
        msg = msgs[idx]
        if isinstance(msg, AIMessage) and msg.tool_calls:
            cur_pos = 0
            matched_pos: int | None = None
            for tc in msg.tool_calls:
                if isinstance(tc, Mapping) and _is_sb_call(tc):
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
                if isinstance(tc, Mapping) and _is_sb_call(tc):
                    prior_calls += 1
    return prior_calls + pos_in_turn


def slot_for(
    child: bool,
    config: Row,
    *,
    ordinal: int | None = None,
    run: Row | None = None,
    state: Any = None,
) -> Slot:
    lifecycle = current_tool_lifecycle()
    if not lifecycle or not lifecycle.owning_ai_id:
        raise ToolProblem("sandbox_missing_identity")
    if child:
        parent_pair = current_parent_task_call()
        if parent_pair is not None:
            p_turn, p_call = parent_pair
            det_ord = (
                ordinal
                if ordinal is not None
                else _resolve_subagent_sandbox_ordinal(state, lifecycle.call_id, run)
            )
            eff_ord = (
                det_ord
                if det_ord is not None
                else _next_helper_sandbox_ordinal(run, parent_pair, lifecycle.call_id)
            )
            return Slot("helper", p_turn, f"{p_call}:{eff_ord}", "general-purpose")
    path = str(config.get("configurable", {}).get("checkpoint_ns") or "").split("|")
    if child and (not path or not path[0]):
        raise ToolProblem("sandbox_missing_identity")
    return Slot(
        "helper" if child else "main",
        lifecycle.owning_ai_id,
        lifecycle.call_id,
        path[0] if child else "-",
    )


async def discovery(store: Store, run: Row) -> Row:
    if not run.get("sandbox_context"):
        return {}
    try:
        context = await asyncio.to_thread(Project(store, run).context)
    except Problem as exc:
        if exc.code == "channel_access_revoked":
            raise FatalRunError(exc.code) from exc
        raise
    run["sandbox_context"] = context
    return context


def build_execute(
    store: Store, run: Row, budget: RunBudget, child: bool, checkpoint: CheckpointReader | None
) -> BaseTool:
    async def invoke(runtime: ToolRuntime[None, Any], **kwargs: Any) -> str:
        slot = slot_for(child, dict(runtime.config), run=run, state=runtime.state)
        req_meta = {"scope": slot.scope}
        set_tool_receipt_meta(args=req_meta)
        try:
            args = Execution.model_validate(kwargs)
            if any(v is None for v in kwargs.values()):
                raise ToolProblem("sandbox_invalid_command")
            if bool(run.get("is_eval")):
                interceptor = run.get("eval_tool_interceptor")
                if str(run.get("eval_tool_mode") or "") == "recorded" and callable(interceptor):
                    rec_ok, rec_payload = interceptor(
                        "execute", None, args.model_dump(exclude_none=True)
                    )
                    if not rec_ok:
                        err_c = (
                            "unrecorded_external_write_blocked"
                            if str(rec_payload) == "unrecorded_tool_call"
                            else str(rec_payload)
                        )
                        raise ToolProblem(err_c)
                    if not await asyncio.to_thread(
                        store.tool_call,
                        run,
                        "execute",
                        req_meta,
                        rec_payload,
                        "completed",
                        slot.turn,
                        slot.call,
                        framework=True,
                    ):
                        raise FatalRunError("superseded")
                    set_tool_receipt_meta(result=rec_payload, already_receipted=True)
                    return (
                        rec_payload
                        if isinstance(rec_payload, str)
                        else json.dumps(rec_payload, ensure_ascii=False)
                    )
                raise ToolProblem("sandbox_unavailable")
            eng = await for_tool(store, run, checkpoint)
            result = await eng.execute(
                slot,
                **args.model_dump(exclude_none=True),
                budget=lambda: budget.deadline - time.monotonic(),
            )
        except ValidationError:
            err_rec = {"error": "sandbox_invalid_command"}
            if not await asyncio.to_thread(
                store.tool_call,
                run,
                "execute",
                req_meta,
                err_rec,
                "failed",
                slot.turn,
                slot.call,
                framework=True,
            ):
                raise FatalRunError("superseded") from None
            set_tool_receipt_meta(already_receipted=True)
            raise ToolProblem("sandbox_invalid_command") from None
        except ToolProblem as tp:
            err_rec = {"error": tp.code}
            if not await asyncio.to_thread(
                store.tool_call,
                run,
                "execute",
                req_meta,
                err_rec,
                "failed",
                slot.turn,
                slot.call,
                framework=True,
            ):
                raise FatalRunError("superseded") from tp
            set_tool_receipt_meta(already_receipted=True)
            raise
        except Problem as e:
            if e.code in {"superseded", "channel_access_revoked"}:
                raise FatalRunError(e.code) from e
            err_rec = {"error": e.code}
            if not await asyncio.to_thread(
                store.tool_call,
                run,
                "execute",
                req_meta,
                err_rec,
                "failed",
                slot.turn,
                slot.call,
                framework=True,
            ):
                raise FatalRunError("superseded") from e
            set_tool_receipt_meta(already_receipted=True)
            raise ToolProblem(e.code) from None
        safe = {
            k: result[k]
            for k in ("generation", "truncated", "elapsed_ms", "exit_code", "background")
            if k in result
        }
        ok_rec = safe | {"sandbox": True, "scope": slot.scope}
        if not await asyncio.to_thread(
            store.tool_call,
            run,
            "execute",
            req_meta,
            ok_rec,
            "completed",
            slot.turn,
            slot.call,
            framework=True,
        ):
            raise FatalRunError("superseded")
        set_tool_receipt_meta(result=ok_rec, already_receipted=True)
        return json.dumps(result, ensure_ascii=False)

    return StructuredTool.from_function(
        coroutine=wrap_standalone_lifecycle(store=store, run=run, tool_name="execute", fn=invoke),
        name="execute",
        description="Run shell commands in the assigned isolated sandbox or stage inputs only. "
        "Use /workspace or the bound /skills/main/<skill> directory as cwd. Install dependencies in disposable storage. "
        "Only /workspace survives recycling. Use context_info for its file tool alias.",
        args_schema=Execution.model_json_schema(),
        infer_schema=False,
        metadata={"framework": True, "read_only": False},
    )


async def route_file(
    store: Store,
    run: Row,
    name: str,
    args: Row,
    call_id: str,
    child: bool,
    config: Row,
    allowed: set[str],
    checkpoint: CheckpointReader | None,
    *,
    state: Any = None,
) -> ToolMessage | None:
    from .sandbox_files import file_call, routed

    kwargs: Row = {}
    slot: Slot | None = None
    try:
        ctx = run["sandbox_context"]
        if not routed(ctx["root"], name, args, baseline=bool(ctx.get("read_only_baseline"))):
            return None
        if not await discovery(store, run):
            return None
        slot = slot_for(child, config, run=run, state=state)
        if child and name == "export_file":
            raise Problem(403, "access_denied")
        eng = await for_tool(store, run, checkpoint)
        result = await file_call(eng, slot, name, args, allowed)
        if result.get("media"):
            kwargs["_agentos_media_ref"] = result["media"]
            content = "Loaded validated project media reference."
        else:
            content = json.dumps(result, ensure_ascii=False)
        receipt: Row = {"sandbox": True, "scope": slot.scope}
        if name == "export_file":
            receipt.update(
                {
                    "sha256": result["digest"],
                    "size": result["size_bytes"],
                    "mime": result["mime_type"],
                }
            )
        status = "completed"
    except (Problem, ToolProblem, KeyError, ValueError, TypeError, AttributeError) as exc:
        code = exc.code if isinstance(exc, (Problem, ToolProblem)) else "sandbox_invalid_path"
        if code in {"superseded", "channel_access_revoked"}:
            raise FatalRunError(code) from exc
        receipt = {"error": code}
        content = json.dumps(receipt)
        status = "failed"
    st = current_tool_lifecycle()
    rec_turn = slot.turn if slot is not None else (st.owning_ai_id if st else "")
    rec_call = slot.call if slot is not None else call_id
    if not st or not await asyncio.to_thread(
        store.tool_call, run, name, {}, receipt, status, rec_turn, rec_call, framework=True
    ):
        raise FatalRunError("superseded")
    set_tool_receipt_meta(already_receipted=True)
    kwargs["_agentos_already_receipted"] = True
    return ToolMessage(
        content=content,
        tool_call_id=call_id,
        name=name,
        status="error" if status == "failed" else "success",
        additional_kwargs=kwargs,
    )
