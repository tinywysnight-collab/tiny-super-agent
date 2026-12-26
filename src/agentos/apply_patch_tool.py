"""Structured atomic `apply_patch` and immutable `export_file` tools with per-turn overlay and takeover rehydration."""

import asyncio
import json
import posixpath
import time
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any

from deepagents.backends.protocol import FileData
from deepagents.backends.utils import create_file_data, file_data_to_string
from langchain.tools import ToolRuntime
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.types import Command

from .db import TxConn
from .deep_model import BusinessToolError, RunBudget
from .memory import MemoryMountBackend
from .shared_store import SharedThreadBackend, apply_exact_hunks, normalize_shared_key
from .store import Problem, Row, Store, uid
from .thread_files import MAX_GENERATED_IMAGE_BYTES, MAX_UPLOAD_BYTES, validate_file_bytes
from .tool_lifecycle import (
    ToolProblem,
    locate_owning_ai,
    set_tool_receipt_meta,
    wrap_standalone_lifecycle,
)

MAX_PATCH_OPERATIONS = 20
MAX_PATCH_ARG_BYTES = 65_536  # 64 KiB
MAX_VIRTUAL_FILE_BYTES = 5 * 1024 * 1024  # 5 MiB

FILE_MUTATION_TOOLS: frozenset[str] = frozenset(
    {"write_file", "edit_file", "delete", "apply_patch"}
)

EXPORTABLE_TEXT_SUFFIXES: frozenset[str] = frozenset({".txt", ".md", ".csv", ".json"})

APPLY_PATCH_DEFINITION: dict[str, Any] = {
    "description": (
        "Atomically add, update, move and delete 1–20 UTF-8 virtual text files in one all-or-nothing operation. "
        "Each operation requires its matching file permission (write_file, edit_file, delete)."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "operations": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_PATCH_OPERATIONS,
                "description": "Ordered list of atomic file operations (1–20).",
                "items": {
                    "type": "object",
                    "properties": {
                        "op": {
                            "type": "string",
                            "enum": ["add", "update", "move", "delete"],
                            "description": "Operation kind.",
                        },
                        "path": {
                            "type": "string",
                            "description": "Target virtual file path for add, update, or delete.",
                        },
                        "source": {
                            "type": "string",
                            "description": "Existing virtual file path for move.",
                        },
                        "destination": {
                            "type": "string",
                            "description": "New virtual file path for move.",
                        },
                        "content": {
                            "type": "string",
                            "description": "Full UTF-8 file text for add.",
                        },
                        "hunks": {
                            "type": "array",
                            "description": "Exact non-overlapping replacements for update (required) or move (optional).",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "old_text": {"type": "string"},
                                    "new_text": {"type": "string"},
                                },
                                "required": ["old_text", "new_text"],
                                "additionalProperties": False,
                            },
                        },
                    },
                    "required": ["op"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["operations"],
        "additionalProperties": False,
    },
}

EXPORT_FILE_DEFINITION: dict[str, Any] = {
    "description": (
        "Deliver an immutable downloadable copy of a working virtual text file (.txt, .md, .csv, .json) "
        "or main-Agent generated image to this conversation's participants."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Virtual file path such as '/report.md' or '/generated/main/<id>.png'.",
            }
        },
        "required": ["path"],
        "additionalProperties": False,
    },
}


@dataclass
class ScopeFileCoordinator:
    """Coordinate same-turn file mutations (`turn_overlay`) and ordering before `export_file`."""

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    turn_overlay: dict[str, Any] = field(default_factory=dict)
    _active_turn_id: str | None = None
    _events: dict[tuple[str, str], asyncio.Event] = field(default_factory=dict)
    _completed: set[tuple[str, str]] = field(default_factory=set)

    def ensure_turn(self, turn_id: str | None) -> None:
        if turn_id and self._active_turn_id is not None and self._active_turn_id != turn_id:
            self.turn_overlay.clear()
        if turn_id:
            self._active_turn_id = turn_id

    def apply_delta(self, delta: Mapping[str, Any], *, turn_id: str | None = None) -> None:
        self.ensure_turn(turn_id)
        for k, v in delta.items():
            norm = posixpath.normpath("/" + str(k).strip().lstrip("/"))
            self.turn_overlay[norm] = v

    def mark_done(self, turn_id: str | None, call_id: str | None) -> None:
        if not turn_id or not call_id:
            return
        key = (turn_id, call_id)
        self._completed.add(key)
        self._events.setdefault(key, asyncio.Event()).set()

    async def wait_for_preceding_mutations(
        self,
        owning_ai: AIMessage,
        current_call_id: str,
        *,
        already_finished_call_ids: Collection[str] = (),
        budget: RunBudget | None = None,
    ) -> None:
        turn_id = owning_ai.id
        if not turn_id:
            return
        preceding_ids: list[str] = []
        for tc in owning_ai.tool_calls:
            cid = str(tc.get("id") or "")
            if cid == current_call_id:
                break
            tname = str(tc.get("name") or "")
            if (
                cid
                and tname in FILE_MUTATION_TOOLS
                and cid not in already_finished_call_ids
                and (turn_id, cid) not in self._completed
            ):
                preceding_ids.append(cid)
        for cid in preceding_ids:
            ev = self._events.setdefault((turn_id, cid), asyncio.Event())
            if (turn_id, cid) in self._completed:
                continue
            if budget is not None:
                rem = budget.deadline - time.monotonic()
                if rem <= 0:
                    raise BusinessToolError("run_deadline")
                try:
                    async with asyncio.timeout(rem):
                        await ev.wait()
                except TimeoutError as exc:
                    raise BusinessToolError("run_deadline") from exc
            else:
                await ev.wait()


def overlay_files(
    state_files: Mapping[str, Any] | None,
    turn_overlay: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Merge `state['files']` with `turn_overlay` (`None` tombstones delete keys)."""
    merged: dict[str, Any] = {}
    if isinstance(state_files, Mapping):
        for raw_k, raw_v in state_files.items():
            if raw_v is not None:
                norm_k = posixpath.normpath("/" + str(raw_k).strip().lstrip("/"))
                merged[norm_k] = raw_v
    if isinstance(turn_overlay, Mapping):
        for raw_k, raw_v in turn_overlay.items():
            norm_k = posixpath.normpath("/" + str(raw_k).strip().lstrip("/"))
            if raw_v is None:
                merged.pop(norm_k, None)
            else:
                merged[norm_k] = raw_v
    return merged


def rehydrate_turn_overlay_from_pending_writes(
    coordinator: ScopeFileCoordinator,
    pending_writes: Sequence[Any] | None,
    *,
    owning_turn_id: str | None = None,
) -> None:
    """Replay persisted `channel == 'files'` / `Command.update['files']` entries from `prior_snap.pending_writes`."""
    if not pending_writes:
        return
    for item in pending_writes:
        if not isinstance(item, (tuple, list)) or len(item) < 3:
            continue
        _task_id, channel, value = item[0], item[1], item[2]
        if channel == "files" and isinstance(value, Mapping):
            coordinator.apply_delta(value, turn_id=owning_turn_id)
        elif isinstance(value, Command) and isinstance(value.update, Mapping):
            files_upd = value.update.get("files")
            if isinstance(files_upd, Mapping):
                coordinator.apply_delta(files_upd, turn_id=owning_turn_id)
        elif isinstance(value, Mapping) and isinstance(value.get("files"), Mapping):
            coordinator.apply_delta(value["files"], turn_id=owning_turn_id)


def _protected_roots(attachments_root: str, generated_root: str) -> tuple[str, ...]:
    att = attachments_root.rstrip("/") or "/attachments"
    gen = generated_root.rstrip("/") or "/generated"
    return (
        "/skills",
        "/mcp-tools",
        att,
        gen,
        "/large_tool_results",
        "/conversation_history",
        "/tool_receipts",
    )


def validate_strict_virtual_file_path(
    raw_path: Any,
    *,
    attachments_root: str,
    generated_root: str,
    allow_generated_main: bool = False,
    main_gen_scope: str = "main",
    effective_agent_id: str | None = None,
) -> str:
    """Validate a strict canonical virtual file path, rejecting traversal, aliases, directories and protected roots."""
    if not isinstance(raw_path, str):
        raise Problem(422, "invalid_path")
    trimmed = raw_path.strip()
    if (
        not trimmed
        or len(trimmed) > 512
        or trimmed.startswith(("http://", "https://", "file://"))
        or "\\" in trimmed
        or trimmed.endswith("/")
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in trimmed)
    ):
        raise Problem(422, "invalid_path")
    rel = trimmed if trimmed.startswith("/") else "/" + trimmed
    parts = [seg for seg in rel.split("/") if seg != ""]
    if not parts or any(seg in (".", "..") for seg in parts):
        raise Problem(422, "invalid_path")
    norm = "/" + "/".join(parts)
    if norm == "/final_answer.md":
        raise Problem(403, "protected_path")

    gen_clean = generated_root.rstrip("/") or "/generated"
    allowed_gen_scopes = {"main", main_gen_scope}
    if effective_agent_id:
        allowed_gen_scopes.add(f"main-{effective_agent_id}")
    if allow_generated_main and norm.startswith(gen_clean + "/"):
        sub_parts = [s for s in norm[len(gen_clean) :].split("/") if s]
        if len(sub_parts) == 2 and sub_parts[0] in allowed_gen_scopes:
            return norm
        raise Problem(403, "protected_path")

    for root in _protected_roots(attachments_root, generated_root):
        if norm == root or norm.startswith(root + "/"):
            raise Problem(403, "protected_path")
    return norm


def _extract_file_data_text(entry: Any) -> str:
    if not isinstance(entry, Mapping):
        raise Problem(422, "not_a_text_file")
    if entry.get("encoding", "utf-8") != "utf-8":
        raise Problem(422, "binary_file_not_patchable")
    content = entry.get("content")
    if isinstance(content, str):
        if "\x00" in content:
            raise Problem(422, "binary_file_not_patchable")
        return content
    if isinstance(content, list) and all(isinstance(line, str) for line in content):
        joined = "\n".join(content)
        if "\x00" in joined:
            raise Problem(422, "binary_file_not_patchable")
        return joined
    raise Problem(422, "not_a_text_file")


def _paths_overlap(path_a: str, path_b: str) -> bool:
    return (
        path_a == path_b
        or path_a.startswith(path_b.rstrip("/") + "/")
        or path_b.startswith(path_a.rstrip("/") + "/")
    )


def _extract_call_target_paths(tool_name: str, args: Mapping[str, Any]) -> list[str]:
    paths: list[str] = []
    if tool_name in ("write_file", "edit_file", "delete"):
        raw = args.get("file_path") if "file_path" in args else args.get("path")
        if isinstance(raw, str) and raw.strip():
            clean = posixpath.normpath("/" + raw.strip().lstrip("/"))
            paths.append(clean)
    elif tool_name == "apply_patch":
        ops = args.get("operations")
        if isinstance(ops, list):
            for item in ops:
                if isinstance(item, Mapping):
                    for key in ("path", "source", "destination"):
                        pval = item.get(key)
                        if isinstance(pval, str) and pval.strip():
                            paths.append(posixpath.normpath("/" + pval.strip().lstrip("/")))
    return paths


def _apply_exact_hunks(original: str, raw_hunks: Any) -> str:
    return apply_exact_hunks(original, raw_hunks)


def build_apply_patch_tool(
    *,
    store: Store,
    run: Row,
    allowed_system_tools: Collection[str],
    coordinator: ScopeFileCoordinator,
    attachments_root: str = "/attachments",
    generated_root: str = "/generated",
    shared_backend: SharedThreadBackend | None = None,
    shared_root: str = "/shared",
    memory_backend: MemoryMountBackend | None = None,
    get_active_checkpoint_ref: Callable[[], Awaitable[dict[str, Any] | None]] | None = None,
) -> BaseTool:
    allowed = frozenset(allowed_system_tools)
    shared_clean = shared_root.rstrip("/") or "/shared"

    def _is_shared_path(norm_p: str) -> bool:
        return shared_backend is not None and (
            norm_p == shared_clean or norm_p.startswith(shared_clean + "/")
        )

    def _is_memory_path(norm_p: str) -> bool:
        return memory_backend is not None and (
            norm_p == "/memory" or norm_p.startswith("/memory/")
        )

    def _shared_rel(norm_p: str) -> str:
        if norm_p == shared_clean:
            raise Problem(422, "invalid_path")
        return normalize_shared_key(norm_p[len(shared_clean) :])

    async def invoke_apply_patch(
        runtime: ToolRuntime[None, Any],
        operations: list[dict[str, Any]] | None = None,
    ) -> ToolMessage | Command[Any]:
        call_id = runtime.tool_call_id or ""
        state_map: Mapping[str, Any] = runtime.state if isinstance(runtime.state, Mapping) else {}
        owning_ai, model_id_opt = locate_owning_ai(state_map, call_id)
        model_id = model_id_opt or ""

        raw_args: dict[str, Any] = {"operations": operations if operations is not None else []}
        set_tool_receipt_meta(args=raw_args)

        serialized_args = json.dumps(raw_args, ensure_ascii=False).encode("utf-8")
        if len(serialized_args) > MAX_PATCH_ARG_BYTES:
            coordinator.mark_done(model_id, call_id)
            raise ToolProblem("patch_too_large", "Patch arguments exceed the 64 KiB limit.")
        if not isinstance(operations, list) or not (1 <= len(operations) <= MAX_PATCH_OPERATIONS):
            coordinator.mark_done(model_id, call_id)
            raise ToolProblem(
                "invalid_patch_operations",
                f"apply_patch requires between 1 and {MAX_PATCH_OPERATIONS} operations.",
            )

        async with coordinator.lock:
            try:
                coordinator.ensure_turn(model_id)
                parsed_ops: list[dict[str, Any]] = []
                touched_paths: list[str] = []
                seen_sources: set[str] = set()
                seen_destinations: set[str] = set()

                for raw_op in operations:
                    if not isinstance(raw_op, Mapping):
                        raise Problem(422, "invalid_patch_operation")
                    op_kind = raw_op.get("op")
                    if op_kind == "add":
                        if "write_file" not in allowed:
                            raise Problem(403, "permission_denied_write_file")
                        target = validate_strict_virtual_file_path(
                            raw_op.get("path"),
                            attachments_root=attachments_root,
                            generated_root=generated_root,
                        )
                        content = raw_op.get("content")
                        if not isinstance(content, str) or "\x00" in content:
                            raise Problem(422, "invalid_patch_content")
                        if len(content.encode("utf-8")) > MAX_VIRTUAL_FILE_BYTES:
                            raise Problem(413, "file_too_large")
                        if target in seen_sources or target in seen_destinations:
                            raise Problem(409, "duplicate_patch_target")
                        seen_destinations.add(target)
                        touched_paths.append(target)
                        parsed_ops.append({"op": "add", "path": target, "content": content})

                    elif op_kind == "update":
                        if "edit_file" not in allowed:
                            raise Problem(403, "permission_denied_edit_file")
                        target = validate_strict_virtual_file_path(
                            raw_op.get("path"),
                            attachments_root=attachments_root,
                            generated_root=generated_root,
                        )
                        hunks = raw_op.get("hunks")
                        if not isinstance(hunks, list) or not hunks:
                            raise Problem(422, "invalid_patch_hunks")
                        if target in seen_sources or target in seen_destinations:
                            raise Problem(409, "duplicate_patch_target")
                        seen_sources.add(target)
                        seen_destinations.add(target)
                        touched_paths.append(target)
                        parsed_ops.append({"op": "update", "path": target, "hunks": hunks})

                    elif op_kind == "move":
                        if "write_file" not in allowed or "delete" not in allowed:
                            raise Problem(403, "permission_denied_move")
                        hunks = raw_op.get("hunks")
                        if hunks is not None:
                            if not isinstance(hunks, list):
                                raise Problem(422, "invalid_patch_hunks")
                            if hunks and "edit_file" not in allowed:
                                raise Problem(403, "permission_denied_edit_file")
                        src = validate_strict_virtual_file_path(
                            raw_op.get("source"),
                            attachments_root=attachments_root,
                            generated_root=generated_root,
                        )
                        dst = validate_strict_virtual_file_path(
                            raw_op.get("destination"),
                            attachments_root=attachments_root,
                            generated_root=generated_root,
                        )
                        if (
                            src == dst
                            or src in seen_sources
                            or src in seen_destinations
                            or dst in seen_sources
                            or dst in seen_destinations
                        ):
                            raise Problem(409, "duplicate_or_cyclic_patch_target")
                        seen_sources.add(src)
                        seen_destinations.add(dst)
                        touched_paths.extend((src, dst))
                        parsed_ops.append(
                            {"op": "move", "source": src, "destination": dst, "hunks": hunks or []}
                        )

                    elif op_kind == "delete":
                        if "delete" not in allowed:
                            raise Problem(403, "permission_denied_delete")
                        target = validate_strict_virtual_file_path(
                            raw_op.get("path"),
                            attachments_root=attachments_root,
                            generated_root=generated_root,
                        )
                        if target in seen_sources or target in seen_destinations:
                            raise Problem(409, "duplicate_patch_target")
                        seen_sources.add(target)
                        touched_paths.append(target)
                        parsed_ops.append({"op": "delete", "path": target})
                    else:
                        raise Problem(422, "invalid_patch_operation")

                unique_touched = list(dict.fromkeys(touched_paths))
                for idx_a, pa in enumerate(unique_touched):
                    for pb in unique_touched[idx_a + 1 :]:
                        if _paths_overlap(pa, pb):
                            raise Problem(409, "overlapping_patch_paths")

                if owning_ai is not None:
                    for tc in owning_ai.tool_calls:
                        sib_id = str(tc.get("id") or "")
                        if sib_id == call_id:
                            continue
                        sib_name = str(tc.get("name") or "")
                        if sib_name not in FILE_MUTATION_TOOLS:
                            continue
                        sib_args = tc.get("args")
                        if not isinstance(sib_args, Mapping):
                            continue
                        for sib_path in _extract_call_target_paths(sib_name, sib_args):
                            if any(_paths_overlap(tp, sib_path) for tp in unique_touched):
                                raise Problem(409, "batch_conflict")

                raw_state_files = state_map.get("files")
                current_files = overlay_files(
                    raw_state_files if isinstance(raw_state_files, Mapping) else None,
                    coordinator.turn_overlay,
                )
                delta: dict[str, Any] = {}
                shared_batch_ops: list[dict[str, Any]] = []
                memory_writes: list[tuple[str, str]] = []
                memory_deletes: list[str] = []
                added_cnt = 0
                updated_cnt = 0
                moved_cnt = 0
                deleted_cnt = 0

                def _has_dir_children(candidate_path: str) -> bool:
                    pref = candidate_path.rstrip("/") + "/"
                    return any(existing_p.startswith(pref) for existing_p in current_files)

                def _load_memory_existing(mem_path: str) -> str | None:
                    from typing import cast as _cast

                    assert memory_backend is not None
                    try:
                        sc, sc_id, fn = memory_backend._resolve_subpath(mem_path, for_write=True)
                    except PermissionError as exc:
                        raise Problem(403, str(exc)) from exc
                    except ValueError as exc:
                        raise Problem(422, str(exc)) from exc
                    fd = memory_backend._load_file_data_sync(sc, sc_id, fn)
                    if fd is None:
                        return None
                    return file_data_to_string(_cast(FileData, fd))

                for op in parsed_ops:
                    kind = op["op"]
                    if kind == "add":
                        p = op["path"]
                        if _is_memory_path(p):
                            if _load_memory_existing(p) is not None:
                                raise Problem(409, "destination_already_exists")
                            memory_writes.append((p, op["content"]))
                            added_cnt += 1
                            continue
                        if _is_shared_path(p):
                            shared_batch_ops.append(
                                {"op": "add", "rel_path": _shared_rel(p), "content": op["content"]}
                            )
                            added_cnt += 1
                            continue
                        if p in current_files or _has_dir_children(p):
                            raise Problem(409, "destination_already_exists")
                        for existing_p in current_files:
                            if p.startswith(existing_p.rstrip("/") + "/"):
                                raise Problem(409, "parent_is_not_directory")
                        delta[p] = create_file_data(op["content"])
                        added_cnt += 1

                    elif kind == "update":
                        p = op["path"]
                        if _is_memory_path(p):
                            orig_mem = _load_memory_existing(p)
                            if orig_mem is None:
                                raise Problem(404, "file_not_found")
                            patched_mem = _apply_exact_hunks(orig_mem, op["hunks"])
                            memory_writes.append((p, patched_mem))
                            updated_cnt += 1
                            continue
                        if _is_shared_path(p):
                            shared_batch_ops.append(
                                {"op": "update", "rel_path": _shared_rel(p), "hunks": op["hunks"]}
                            )
                            updated_cnt += 1
                            continue
                        if p not in current_files:
                            if _has_dir_children(p):
                                raise Problem(422, "directory_operation_not_supported")
                            raise Problem(404, "file_not_found")
                        orig_text = _extract_file_data_text(current_files[p])
                        if len(orig_text.encode("utf-8")) > MAX_VIRTUAL_FILE_BYTES:
                            raise Problem(413, "file_too_large")
                        patched_text = _apply_exact_hunks(orig_text, op["hunks"])
                        if len(patched_text.encode("utf-8")) > MAX_VIRTUAL_FILE_BYTES:
                            raise Problem(413, "file_too_large")
                        delta[p] = create_file_data(patched_text)
                        updated_cnt += 1

                    elif kind == "move":
                        src = op["source"]
                        dst = op["destination"]
                        src_shared = _is_shared_path(src)
                        dst_shared = _is_shared_path(dst)
                        src_mem = _is_memory_path(src)
                        dst_mem = _is_memory_path(dst)
                        if src_shared != dst_shared or src_mem != dst_mem:
                            raise Problem(422, "cross_mount_move_not_supported")
                        if src_mem:
                            orig_mem = _load_memory_existing(src)
                            if orig_mem is None:
                                raise Problem(404, "file_not_found")
                            if _load_memory_existing(dst) is not None:
                                raise Problem(409, "destination_already_exists")
                            final_mem = (
                                _apply_exact_hunks(orig_mem, op["hunks"])
                                if op["hunks"]
                                else orig_mem
                            )
                            memory_writes.append((dst, final_mem))
                            memory_deletes.append(src)
                            moved_cnt += 1
                            continue
                        if src_shared:
                            shared_batch_ops.append(
                                {
                                    "op": "move",
                                    "rel_source": _shared_rel(src),
                                    "rel_destination": _shared_rel(dst),
                                    "hunks": op["hunks"],
                                }
                            )
                            moved_cnt += 1
                            continue
                        if src not in current_files:
                            if _has_dir_children(src):
                                raise Problem(422, "directory_operation_not_supported")
                            raise Problem(404, "file_not_found")
                        if dst in current_files or _has_dir_children(dst):
                            raise Problem(409, "destination_already_exists")
                        for existing_p in current_files:
                            if existing_p != src and dst.startswith(existing_p.rstrip("/") + "/"):
                                raise Problem(409, "parent_is_not_directory")
                        orig_text = _extract_file_data_text(current_files[src])
                        if len(orig_text.encode("utf-8")) > MAX_VIRTUAL_FILE_BYTES:
                            raise Problem(413, "file_too_large")
                        final_text = (
                            _apply_exact_hunks(orig_text, op["hunks"])
                            if op["hunks"]
                            else orig_text
                        )
                        if len(final_text.encode("utf-8")) > MAX_VIRTUAL_FILE_BYTES:
                            raise Problem(413, "file_too_large")
                        delta[src] = None
                        delta[dst] = create_file_data(final_text)
                        moved_cnt += 1

                    elif kind == "delete":
                        p = op["path"]
                        if _is_memory_path(p):
                            if _load_memory_existing(p) is None:
                                raise Problem(404, "file_not_found")
                            memory_deletes.append(p)
                            deleted_cnt += 1
                            continue
                        if _is_shared_path(p):
                            shared_batch_ops.append({"op": "delete", "rel_path": _shared_rel(p)})
                            deleted_cnt += 1
                            continue
                        if p not in current_files:
                            if _has_dir_children(p):
                                raise Problem(422, "directory_operation_not_supported")
                            raise Problem(404, "file_not_found")
                        _ = _extract_file_data_text(current_files[p])
                        delta[p] = None
                        deleted_cnt += 1

                prepared_mem = None
                if (memory_writes or memory_deletes) and memory_backend is not None:
                    try:
                        prepared_mem = await memory_backend.aprepare_batch(
                            memory_writes, memory_deletes
                        )
                    except PermissionError as exc:
                        if "lease expired" in str(exc).lower() or "superseded" in str(exc).lower():
                            raise BusinessToolError("superseded") from exc
                        raise Problem(403, str(exc)) from exc
                    except ValueError as exc:
                        raise Problem(422, str(exc)) from exc

                if shared_batch_ops and shared_backend is not None:
                    from .context_tools import current_parent_task_call

                    active_ref = (
                        await get_active_checkpoint_ref()
                        if get_active_checkpoint_ref is not None
                        else None
                    )
                    parent_pair = current_parent_task_call()
                    if parent_pair is not None:
                        from .deep_graph import _resolve_subagent_tool_ordinal

                        resolved_ord = _resolve_subagent_tool_ordinal(
                            state_map, call_id, ("apply_patch",)
                        )
                        eff_key = f"shared_patch:sub:{parent_pair[0]}:{parent_pair[1]}:{resolved_ord or 1}"
                    else:
                        eff_key = f"shared_patch:{model_id or 'turn'}:{call_id or 'patch'}"

                    def _mem_in_shared_tx(db: TxConn) -> None:
                        if prepared_mem is not None and memory_backend is not None:
                            try:
                                memory_backend.commit_prepared_batch_in_tx(
                                    db, prepared_mem, already_lease_fenced=True
                                )
                            except PermissionError as exc:
                                raise Problem(403, str(exc)) from exc
                            except ValueError as exc:
                                raise Problem(422, str(exc)) from exc

                    await asyncio.to_thread(
                        shared_backend.apply_shared_batch,
                        shared_batch_ops,
                        effect_key=eff_key,
                        model_turn=model_id or None,
                        call_id=call_id or None,
                        active_checkpoint_ref=active_ref,
                        extra_tx_hook=_mem_in_shared_tx if prepared_mem is not None else None,
                    )
                elif prepared_mem is not None and memory_backend is not None:
                    try:
                        await memory_backend.acommit_prepared_batch(prepared_mem)
                    except PermissionError as exc:
                        if "lease expired" in str(exc).lower() or "superseded" in str(exc).lower():
                            raise BusinessToolError("superseded") from exc
                        raise Problem(403, str(exc)) from exc
                    except ValueError as exc:
                        raise Problem(422, str(exc)) from exc

                summary = {
                    "applied": True,
                    "operation_count": len(parsed_ops),
                    "added": added_cnt,
                    "updated": updated_cnt,
                    "moved": moved_cnt,
                    "deleted": deleted_cnt,
                    "paths": unique_touched,
                }
                set_tool_receipt_meta(result=summary)
                if delta:
                    coordinator.apply_delta(delta, turn_id=model_id)
                update_payload: dict[str, Any] = {
                    "messages": [
                        ToolMessage(
                            content=json.dumps(summary, ensure_ascii=False),
                            tool_call_id=call_id,
                            name="apply_patch",
                        )
                    ],
                }
                if delta:
                    update_payload["files"] = delta
                return Command(update=update_payload)
            except Problem as exc:
                if exc.code == "superseded":
                    raise BusinessToolError("superseded") from exc
                raise ToolProblem(exc.code, f"Patch rejected ({exc.code}).") from exc
            finally:
                coordinator.mark_done(model_id, call_id)

    return StructuredTool.from_function(
        coroutine=wrap_standalone_lifecycle(
            store=store,
            run=run,
            tool_name="apply_patch",
            framework=True,
            fn=invoke_apply_patch,
        ),
        name="apply_patch",
        description=str(APPLY_PATCH_DEFINITION["description"]),
        args_schema=dict(APPLY_PATCH_DEFINITION["parameters"]),
        infer_schema=False,
        metadata={"read_only": False, "framework": True},
    )


def build_export_file_tool(
    *,
    store: Store,
    run: Row,
    allowed_system_tools: Collection[str],
    coordinator: ScopeFileCoordinator,
    get_active_checkpoint_ref: Callable[[], Awaitable[dict[str, Any] | None]],
    completed_calls: Collection[tuple[str, str]] = (),
    budget: RunBudget | None = None,
    attachments_root: str = "/attachments",
    generated_root: str = "/generated",
    shared_backend: SharedThreadBackend | None = None,
    shared_root: str = "/shared",
    main_gen_scope: str = "main",
) -> BaseTool:
    allowed = frozenset(allowed_system_tools)
    shared_clean = shared_root.rstrip("/") or "/shared"

    async def invoke_export_file(
        runtime: ToolRuntime[None, Any],
        path: str = "",
    ) -> str | ToolMessage:
        call_id = runtime.tool_call_id or ""
        state_map: Mapping[str, Any] = runtime.state if isinstance(runtime.state, Mapping) else {}
        owning_ai, model_id_opt = locate_owning_ai(state_map, call_id)
        model_id = model_id_opt or ""
        raw_args = {"path": path}
        set_tool_receipt_meta(args=raw_args)

        def _export_err(code: str, msg: str) -> ToolProblem:
            return ToolProblem(
                code,
                msg,
                receipt={"error": code, "path": str(path)[:256]},
            )

        if "read_file" not in allowed:
            raise _export_err(
                "read_file_disabled",
                "export_file requires read_file permission on the main Agent.",
            )

        if owning_ai is not None and call_id:
            finished_in_turn = {
                cid for turn, cid in completed_calls if turn == owning_ai.id
            }
            for m in state_map.get("messages", ()):
                if isinstance(m, ToolMessage) and m.tool_call_id:
                    finished_in_turn.add(str(m.tool_call_id))
            await coordinator.wait_for_preceding_mutations(
                owning_ai,
                call_id,
                already_finished_call_ids=finished_in_turn,
                budget=budget,
            )

        eff_agent_id = str(run.get("agent_id") or run.get("task_agent_id") or "")
        try:
            norm_path = validate_strict_virtual_file_path(
                path,
                attachments_root=attachments_root,
                generated_root=generated_root,
                allow_generated_main=True,
                main_gen_scope=main_gen_scope,
                effective_agent_id=eff_agent_id or None,
            )
        except Problem as exc:
            raise _export_err(
                exc.code, f"Cannot export '{str(path)[:128]}' ({exc.code})."
            ) from exc

        gen_clean = generated_root.rstrip("/") or "/generated"
        verified: dict[str, Any]
        if norm_path.startswith(gen_clean + "/"):
            sub_parts = [s for s in norm_path[len(gen_clean) :].split("/") if s]
            gen_scope = sub_parts[0] if sub_parts else "main"
            fname = PurePosixPath(norm_path).name
            gen_id = PurePosixPath(fname).stem

            def _load_generated_row() -> Row | None:
                if not eff_agent_id:
                    return None
                with store.connection() as db:
                    return db.execute(
                        """SELECT tf.display_name, tf.mime_type, tf.suffix, tf.width, tf.height,
                                  tf.size_bytes, tf.digest, tf.content
                           FROM thread_files tf
                           JOIN tasks t ON t.id = tf.task
                           JOIN runs orig_run ON orig_run.id = tf.run
                           WHERE tf.id = %s
                             AND tf.task = %s
                             AND tf.role = 'generated'
                             AND tf.scope = %s
                             AND tf.run IS NOT NULL
                             AND COALESCE(orig_run.agent_id, t.agent_id) = %s""",
                        (gen_id, run["task"], gen_scope, eff_agent_id),
                    ).fetchone()

            gen_row = await asyncio.to_thread(_load_generated_row)
            if gen_row is None or fname != f"{gen_id}{gen_row['suffix']}":
                raise _export_err("file_not_found", f"Generated file not found: {norm_path}")
            raw_bytes = bytes(gen_row["content"])
            gen_mime = str(gen_row["mime_type"])
            gen_sfx = str(gen_row["suffix"]).lower()
            is_gen_img = gen_mime in ("image/png", "image/jpeg") and gen_sfx in (
                ".png",
                ".jpg",
                ".jpeg",
            )
            max_gen_bytes = MAX_GENERATED_IMAGE_BYTES if is_gen_img else MAX_UPLOAD_BYTES
            if len(raw_bytes) > max_gen_bytes:
                limit_label = "15 MiB" if is_gen_img else "5 MiB"
                raise _export_err(
                    "export_too_large",
                    f"File exceeds the {limit_label} export limit.",
                )
            if is_gen_img:
                try:
                    verified = await asyncio.to_thread(
                        validate_file_bytes,
                        str(gen_row["display_name"] or fname),
                        raw_bytes,
                        declared_content_type=gen_mime,
                        allowed_suffixes=(".png", ".jpg", ".jpeg"),
                        max_bytes=MAX_GENERATED_IMAGE_BYTES,
                    )
                except Problem as exc:
                    err_code = (
                        "export_too_large" if exc.code == "upload_too_large" else exc.code
                    )
                    raise _export_err(
                        err_code, f"Export validation failed ({err_code})."
                    ) from exc
            else:
                verified = {
                    "display_name": str(gen_row["display_name"] or fname),
                    "mime_type": gen_mime,
                    "suffix": str(gen_row["suffix"]),
                    "width": gen_row["width"],
                    "height": gen_row["height"],
                    "page_count": None,
                    "size_bytes": int(gen_row["size_bytes"]),
                    "digest": str(gen_row["digest"]),
                    "content": raw_bytes,
                }
        elif shared_backend is not None and norm_path.startswith(shared_clean + "/"):
            rel_shared = normalize_shared_key(norm_path[len(shared_clean) :])
            shared_res = await asyncio.to_thread(shared_backend.read_text_with_revision, rel_shared)
            if shared_res is None:
                raise _export_err("file_not_found", f"Shared file not found: {norm_path}")
            file_text, _rev = shared_res
            basename = PurePosixPath(norm_path).name
            suffix = PurePosixPath(basename).suffix.lower()
            if suffix not in EXPORTABLE_TEXT_SUFFIXES:
                raise _export_err(
                    "unsupported_export_type",
                    "Working text exports must use .txt, .md, .csv, or .json.",
                )
            try:
                raw_bytes = file_text.encode("utf-8")
                if len(raw_bytes) > MAX_UPLOAD_BYTES:
                    raise _export_err("export_too_large", "File exceeds the 5 MiB export limit.")
                verified = await asyncio.to_thread(
                    validate_file_bytes,
                    basename,
                    raw_bytes,
                    allowed_suffixes=EXPORTABLE_TEXT_SUFFIXES,
                )
            except Problem as exc:
                raise _export_err(
                    exc.code, f"Export validation failed ({exc.code})."
                ) from exc
        else:
            raw_state_files = state_map.get("files")
            current_files = overlay_files(
                raw_state_files if isinstance(raw_state_files, Mapping) else None,
                coordinator.turn_overlay,
            )
            if norm_path not in current_files:
                raise _export_err("file_not_found", f"Working file not found: {norm_path}")
            basename = PurePosixPath(norm_path).name
            suffix = PurePosixPath(basename).suffix.lower()
            if suffix not in EXPORTABLE_TEXT_SUFFIXES:
                raise _export_err(
                    "unsupported_export_type",
                    "Working text exports must use .txt, .md, .csv, or .json.",
                )
            try:
                file_text = _extract_file_data_text(current_files[norm_path])
                raw_bytes = file_text.encode("utf-8")
                if len(raw_bytes) > MAX_UPLOAD_BYTES:
                    raise _export_err("export_too_large", "File exceeds the 5 MiB export limit.")
                verified = await asyncio.to_thread(
                    validate_file_bytes,
                    basename,
                    raw_bytes,
                    allowed_suffixes=EXPORTABLE_TEXT_SUFFIXES,
                )
            except Problem as exc:
                raise _export_err(
                    exc.code, f"Export validation failed ({exc.code})."
                ) from exc

        active_ref = await get_active_checkpoint_ref()
        effect_key = f"main:{model_id or 'turn'}:{call_id or norm_path}"

        def _insert_export(db: TxConn) -> dict[str, Any]:
            export_id = uid()
            now_ts = time.time()
            db.execute(
                """INSERT INTO thread_files (
                       id, ws, creator, task, run, message_seq, role, scope,
                       digest, display_name, mime_type, suffix, width, height,
                       page_count, size_bytes, created, expires_at, content
                   ) VALUES (
                       %s, %s, %s, %s, %s, NULL, 'export', 'main',
                       %s, %s, %s, %s, %s, %s,
                       %s, %s, %s, NULL, %s
                   )""",
                (
                    export_id,
                    run["ws"],
                    run["author"],
                    run["task"],
                    run["id"],
                    verified["digest"],
                    verified["display_name"],
                    verified["mime_type"],
                    verified["suffix"],
                    verified["width"],
                    verified["height"],
                    verified["page_count"],
                    verified["size_bytes"],
                    now_ts,
                    verified["content"],
                ),
            )
            return {
                "file_id": export_id,
                "display_name": verified["display_name"],
                "mime_type": verified["mime_type"],
                "suffix": verified["suffix"],
                "size_bytes": verified["size_bytes"],
                "source_path": norm_path,
                "digest": verified["digest"],
                "download_path": f"/api/threads/{run['thread_id']}/files/{export_id}",
            }

        try:
            committed, _dedup = await asyncio.to_thread(
                store.record_local_tool_effect,
                run,
                effect_key=effect_key,
                tool_name="export_file",
                scope="main",
                model_turn=model_id or None,
                call_id=call_id or None,
                args=raw_args,
                active_checkpoint_ref=active_ref,
                mutate_fn=_insert_export,
            )
        except Problem as exc:
            if exc.code == "superseded":
                raise BusinessToolError("superseded") from exc
            raise _export_err(exc.code, f"Export failed ({exc.code}).") from exc
        set_tool_receipt_meta(already_receipted=True)
        return json.dumps(committed, ensure_ascii=False)

    return StructuredTool.from_function(
        coroutine=wrap_standalone_lifecycle(
            store=store,
            run=run,
            tool_name="export_file",
            framework=True,
            self_receipted=True,
            fn=invoke_export_file,
        ),
        name="export_file",
        description=str(EXPORT_FILE_DEFINITION["description"]),
        args_schema=dict(EXPORT_FILE_DEFINITION["parameters"]),
        infer_schema=False,
        metadata={"read_only": False, "framework": True, "self_receipted": True},
    )
