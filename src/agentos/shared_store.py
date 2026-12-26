"""Single-transaction PostgreSQL BaseStore and lease-fenced /shared/ StoreBackend."""

from __future__ import annotations

import asyncio
import contextvars
import json
import posixpath
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from typing import Any

from deepagents.backends.protocol import DeleteResult, EditResult, ReadResult, WriteResult
from deepagents.backends.store import StoreBackend
from deepagents.backends.utils import (
    create_file_data,
    file_data_to_string,
    perform_string_replacement,
    slice_read_response,
    update_file_data,
)
from langgraph.store.base import (
    BaseStore,
    GetOp,
    Item,
    ListNamespacesOp,
    Op,
    PutOp,
    Result,
    SearchItem,
    SearchOp,
)

from .db import TxConn, jsonb
from .deep_model import BusinessToolError
from .store import Problem, Row, Store, _ExpiredRunLeaseError

MAX_SHARED_FILE_BYTES = 5 * 1024 * 1024  # 5 MiB
MAX_SHARED_THREAD_BYTES = 20 * 1024 * 1024  # 20 MiB

_SHARED_TOOL_CTX: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "agentos_shared_tool_ctx",
    default=None,
)


@contextmanager
def shared_tool_call_context(
    *,
    model_turn: str | None,
    call_id: str | None,
    effect_key: str | None,
    allow_overwrite: bool = True,
    active_checkpoint_ref: Mapping[str, Any] | None = None,
) -> Iterator[None]:
    """Bind current framework tool call identity so StoreBackend mutations record tool_effects."""
    tok = _SHARED_TOOL_CTX.set(
        {
            "model_turn": model_turn,
            "call_id": call_id,
            "effect_key": effect_key,
            "allow_overwrite": allow_overwrite,
            "active_checkpoint_ref": (
                dict(active_checkpoint_ref) if active_checkpoint_ref is not None else None
            ),
        }
    )
    try:
        yield
    finally:
        _SHARED_TOOL_CTX.reset(tok)


def apply_exact_hunks(original: str, raw_hunks: Any) -> str:
    """Validate and apply non-overlapping exact-match hunks against `original` text simultaneously."""
    if not isinstance(raw_hunks, list) or not raw_hunks:
        raise Problem(422, "invalid_patch_hunks")
    spans: list[tuple[int, int, str]] = []
    for hunk in raw_hunks:
        if not isinstance(hunk, Mapping):
            raise Problem(422, "invalid_patch_hunks")
        old_val = hunk.get("old_text") if "old_text" in hunk else hunk.get("old_string")
        new_val = hunk.get("new_text") if "new_text" in hunk else hunk.get("new_string")
        if (
            not isinstance(old_val, str)
            or not old_val
            or not isinstance(new_val, str)
            or "\x00" in old_val
            or "\x00" in new_val
        ):
            raise Problem(422, "invalid_patch_hunks")
        first_idx = original.find(old_val)
        if first_idx < 0:
            raise Problem(409, "patch_hunk_not_found")
        second_idx = original.find(old_val, first_idx + 1)
        if second_idx >= 0:
            raise Problem(409, "patch_hunk_ambiguous")
        spans.append((first_idx, first_idx + len(old_val), new_val))

    spans.sort(key=lambda t: (t[0], t[1]))
    for idx in range(1, len(spans)):
        if spans[idx][0] < spans[idx - 1][1]:
            raise Problem(409, "patch_hunk_overlap")

    out_parts: list[str] = []
    cursor = 0
    for start, end, replacement in spans:
        out_parts.append(original[cursor:start])
        out_parts.append(replacement)
        cursor = end
    out_parts.append(original[cursor:])
    return "".join(out_parts)


def shared_namespace(ws: str, task_id: str) -> tuple[str, ...]:
    return ("agentos", str(ws), str(task_id), "shared")


def namespace_prefix(namespace: tuple[str, ...]) -> str:
    return ".".join(namespace)


def normalize_shared_key(rel_path: str) -> str:
    cleaned = str(rel_path or "").strip()
    if not cleaned:
        raise Problem(422, "invalid_path")
    norm = posixpath.normpath("/" + cleaned.lstrip("/"))
    if norm == "/" or norm.endswith("/") or ".." in norm.split("/"):
        raise Problem(422, "invalid_path")
    return norm


def resolve_shared_mount_prefix(
    store: Store,
    task_id: str,
    *,
    existing_state_paths: Iterable[str] = (),
) -> str:
    """Resolve and persist collision-free `tasks.shared_mount_prefix` (`/shared` or `/agentos-shared-<6hex>`)."""
    with store.connection() as db:
        row = db.execute(
            "SELECT shared_mount_prefix FROM tasks WHERE id = %s",
            (task_id,),
        ).fetchone()
    if row is not None and isinstance(row["shared_mount_prefix"], str) and row["shared_mount_prefix"]:
        return str(row["shared_mount_prefix"])

    norm_existing = {
        posixpath.normpath("/" + str(p).strip().lstrip("/"))
        for p in existing_state_paths
        if isinstance(p, str) and p.strip()
    }

    def _collides(prefix: str) -> bool:
        p_clean = prefix.rstrip("/")
        return any(path == p_clean or path.startswith(p_clean + "/") for path in norm_existing)

    chosen = "/shared"
    if _collides(chosen):
        base = f"/agentos-shared-{task_id[:6].lower()}"
        chosen = base
        idx = 2
        while _collides(chosen):
            chosen = f"{base}-{idx}"
            idx += 1

    with store.connection(True) as db:
        updated = db.execute(
            """UPDATE tasks
               SET shared_mount_prefix = COALESCE(shared_mount_prefix, %s)
               WHERE id = %s
               RETURNING shared_mount_prefix""",
            (chosen, task_id),
        ).fetchone()
    if updated is not None and updated["shared_mount_prefix"]:
        return str(updated["shared_mount_prefix"])
    return chosen


def _row_to_item(row: Mapping[str, Any]) -> Item:
    prefix_str = str(row["prefix"])
    ns = tuple(prefix_str.split(".")) if prefix_str else ()
    val = row["value"]
    val_dict = dict(val) if isinstance(val, Mapping) else json.loads(str(val or "{}"))
    created_at = row.get("created_at") or datetime.now(UTC)
    updated_at = row.get("updated_at") or created_at
    return Item(
        value=val_dict,
        key=str(row["key"]),
        namespace=ns,
        created_at=created_at,
        updated_at=updated_at,
    )


def _matches_namespace_condition(ns: tuple[str, ...], cond: Any) -> bool:
    pat = tuple(getattr(cond, "path", ()) or ())
    mtype = str(getattr(cond, "match_type", "prefix") or "prefix")
    if len(pat) > len(ns):
        return False
    target_slice = ns[: len(pat)] if mtype == "prefix" else ns[len(ns) - len(pat) :] if pat else ()
    return all(p == "*" or p == seg for p, seg in zip(pat, target_slice, strict=True))


def _is_tombstone(value: Mapping[str, Any]) -> bool:
    return bool(value.get("deleted", False))


def _matches_store_filter(value: Mapping[str, Any], flt: Mapping[str, Any]) -> bool:
    for fk, fv in flt.items():
        actual = value.get(fk)
        if isinstance(fv, Mapping) and set(fv.keys()).issubset({"$eq", "$ne", "$gt", "$gte", "$lt", "$lte"}):
            for op_key, target in fv.items():
                if op_key == "$eq" and actual != target:
                    return False
                if op_key == "$ne" and actual == target:
                    return False
                if op_key in {"$gt", "$gte", "$lt", "$lte"}:
                    if actual is None or target is None:
                        return False
                    try:
                        if op_key == "$gt" and not (actual > target):
                            return False
                        if op_key == "$gte" and not (actual >= target):
                            return False
                        if op_key == "$lt" and not (actual < target):
                            return False
                        if op_key == "$lte" and not (actual <= target):
                            return False
                    except TypeError:
                        return False
        elif actual != fv:
            return False
    return True


class AgentOSPostgresBaseStore(BaseStore):
    """LangGraph BaseStore backed by the active non-`public` schema's `store` table."""

    def __init__(self, store: Store) -> None:
        self._agentos_store = store

    def batch(self, ops: Iterable[Op]) -> list[Result]:
        op_list = list(ops)
        if not op_list:
            return []
        has_writes = any(isinstance(op, PutOp) for op in op_list)
        results: list[Result] = []
        with self._agentos_store.connection(write=has_writes) as db:
            for op in op_list:
                if isinstance(op, GetOp):
                    row = db.execute(
                        "SELECT prefix, key, value, created_at, updated_at FROM store WHERE prefix = %s AND key = %s",
                        (namespace_prefix(op.namespace), op.key),
                    ).fetchone()
                    if row is None or _is_tombstone(row["value"]):
                        results.append(None)
                    else:
                        results.append(_row_to_item(row))
                elif isinstance(op, PutOp):
                    pref = namespace_prefix(op.namespace)
                    if op.value is None:
                        prev = db.execute(
                            "SELECT value FROM store WHERE prefix = %s AND key = %s FOR UPDATE",
                            (pref, op.key),
                        ).fetchone()
                        prev_rev = (
                            int(prev["value"].get("revision") or 0)
                            if prev and isinstance(prev["value"], Mapping)
                            else 0
                        )
                        tomb = {
                            "deleted": True,
                            "revision": prev_rev + 1,
                            "modified_at": datetime.now(UTC).isoformat(),
                        }
                        db.execute(
                            """INSERT INTO store (prefix, key, value, created_at, updated_at)
                               VALUES (%s, %s, %s, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                               ON CONFLICT (prefix, key) DO UPDATE
                               SET value = EXCLUDED.value, updated_at = CURRENT_TIMESTAMP""",
                            (pref, op.key, jsonb(tomb)),
                        )
                    else:
                        prev = db.execute(
                            "SELECT value FROM store WHERE prefix = %s AND key = %s FOR UPDATE",
                            (pref, op.key),
                        ).fetchone()
                        prev_rev = (
                            int(prev["value"].get("revision") or 0)
                            if prev and isinstance(prev["value"], Mapping)
                            else 0
                        )
                        val_out = dict(op.value)
                        val_out["deleted"] = False
                        val_out["revision"] = prev_rev + 1
                        db.execute(
                            """INSERT INTO store (prefix, key, value, created_at, updated_at)
                               VALUES (%s, %s, %s, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                               ON CONFLICT (prefix, key) DO UPDATE
                               SET value = EXCLUDED.value, updated_at = CURRENT_TIMESTAMP""",
                            (pref, op.key, jsonb(val_out)),
                        )
                    results.append(None)
                elif isinstance(op, SearchOp):
                    pref = namespace_prefix(op.namespace_prefix)
                    if not pref:
                        rows = db.execute(
                            """SELECT prefix, key, value, created_at, updated_at
                               FROM store
                               WHERE NOT COALESCE((value->>'deleted')::boolean, FALSE)
                               ORDER BY prefix ASC, key ASC"""
                        ).fetchall()
                    else:
                        escaped_pref = (
                            pref.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                        )
                        rows = db.execute(
                            """SELECT prefix, key, value, created_at, updated_at
                               FROM store
                               WHERE (prefix = %s OR prefix LIKE %s ESCAPE '\\')
                                 AND NOT COALESCE((value->>'deleted')::boolean, FALSE)
                               ORDER BY prefix ASC, key ASC""",
                            (pref, escaped_pref + ".%"),
                        ).fetchall()
                    matched_items: list[SearchItem] = []
                    q_norm = op.query.strip().lower() if isinstance(op.query, str) and op.query.strip() else ""
                    q_tokens = [tok for tok in q_norm.split() if tok] if q_norm else []
                    for r in rows:
                        it = _row_to_item(r)
                        if op.filter and not _matches_store_filter(it.value, op.filter):
                            continue
                        item_score: float | None = None
                        if q_norm:
                            haystack = f"{it.key} {json.dumps(it.value, ensure_ascii=False, default=str)}".lower()
                            exact_hit = q_norm in haystack
                            tok_hits = sum(1 for tok in q_tokens if tok in haystack) if q_tokens else 0
                            if not exact_hit and tok_hits == 0:
                                continue
                            denom = max(1, len(q_tokens))
                            item_score = round(
                                (1.0 if exact_hit else 0.0) + (0.5 * tok_hits / denom),
                                6,
                            )
                        matched_items.append(
                            SearchItem(
                                namespace=it.namespace,
                                key=it.key,
                                value=it.value,
                                created_at=it.created_at,
                                updated_at=it.updated_at,
                                score=item_score,
                            )
                        )
                    if q_norm:
                        matched_items.sort(
                            key=lambda s: (-(s.score or 0.0), s.namespace, s.key)
                        )
                    off = max(0, int(op.offset))
                    lim = max(1, int(op.limit))
                    results.append(matched_items[off : off + lim])
                elif isinstance(op, ListNamespacesOp):
                    rows = db.execute(
                        """SELECT DISTINCT prefix FROM store
                           WHERE NOT COALESCE((value->>'deleted')::boolean, FALSE)
                           ORDER BY prefix ASC"""
                    ).fetchall()
                    conds = tuple(op.match_conditions or ())
                    depth_cap = int(op.max_depth) if op.max_depth is not None and int(op.max_depth) > 0 else None
                    seen_ns: set[tuple[str, ...]] = set()
                    ordered_ns: list[tuple[str, ...]] = []
                    for r in rows:
                        p_str = str(r["prefix"])
                        ns_tuple = tuple(p_str.split(".")) if p_str else ()
                        if conds and not all(_matches_namespace_condition(ns_tuple, c) for c in conds):
                            continue
                        eff_ns = ns_tuple[:depth_cap] if depth_cap is not None else ns_tuple
                        if eff_ns not in seen_ns:
                            seen_ns.add(eff_ns)
                            ordered_ns.append(eff_ns)
                    ordered_ns.sort()
                    off = max(0, int(op.offset))
                    lim = max(1, int(op.limit))
                    results.append(ordered_ns[off : off + lim])
                else:
                    results.append(None)
        return results

    async def abatch(self, ops: Iterable[Op]) -> list[Result]:
        return await asyncio.to_thread(self.batch, list(ops))


def _utf8_byte_length(content: str) -> int:
    if "\x00" in content:
        raise Problem(422, "binary_file_not_patchable")
    raw = content.encode("utf-8")
    if len(raw) > MAX_SHARED_FILE_BYTES:
        raise Problem(413, "file_too_large")
    return len(raw)


def _live_store_bytes(rows: Mapping[str, dict[str, Any]]) -> int:
    total = 0
    for val in rows.values():
        if _is_tombstone(val):
            continue
        raw_c = val.get("content", "")
        text = "\n".join(raw_c) if isinstance(raw_c, list) else str(raw_c)
        total += len(text.encode("utf-8"))
    return total


class SharedThreadBackend(StoreBackend):
    """Lease-fenced, single-transaction StoreBackend mounting a thread's `/shared/` directory."""

    def __init__(
        self,
        *,
        store: Store,
        run: Row,
        mount_prefix: str = "/shared",
    ) -> None:
        self._agentos_store = store
        self._run = run
        self.mount_prefix = mount_prefix.rstrip("/") or "/shared"
        self._ns = shared_namespace(str(run["ws"]), str(run["task"]))
        self._prefix = namespace_prefix(self._ns)
        self._pg_base_store = AgentOSPostgresBaseStore(store)
        initial_revs: dict[str, int] = {}
        cp_ref = run.get("checkpoint_ref")
        if isinstance(cp_ref, Mapping):
            raw_revs = cp_ref.get("shared_revisions")
            if isinstance(raw_revs, Mapping):
                for rk, rv in raw_revs.items():
                    if isinstance(rk, str) and isinstance(rv, int):
                        initial_revs[rk] = rv
        if run.get("sandbox_target"):
            prefix = mount_prefix.rstrip("/")
            with store.connection() as db:
                reads = db.execute(
                    """SELECT path,revision FROM sandbox_reads
                    WHERE origin=%s AND agent=%s AND scope='main' AND revision IS NOT NULL""",
                    (run.get("origin_run_id") or run["id"], run["agent_id"]),
                ).fetchall()
            for read in reads:
                if read["path"].startswith(prefix + "/"):
                    key = read["path"][len(prefix) :]
                    initial_revs[key] = max(initial_revs.get(key, 0), read["revision"])
        self.last_seen_revisions: dict[str, int] = initial_revs
        super().__init__(store=self._pg_base_store, namespace=lambda _rt: self._ns)

    def read(self, file_path: str, offset: int = 0, limit: int = 2000) -> Any:
        norm = normalize_shared_key(file_path)
        item = self._pg_base_store.get(self._ns, norm)
        if item is None or not isinstance(item.value, Mapping) or _is_tombstone(item.value):
            return ReadResult(error=f"File '{norm}' not found")
        data = self._convert_store_item_to_file_data(item)
        rev = int(item.value.get("revision") or 1)
        self.last_seen_revisions[norm] = rev
        if self._run.get("sandbox_target"):
            import hashlib

            digest = hashlib.sha256(file_data_to_string(data).encode()).hexdigest()
            self._run.setdefault("_sandbox_shared_reads", {})[norm] = (rev, digest)
        return slice_read_response(data, offset, limit)

    async def aread(self, file_path: str, offset: int = 0, limit: int = 2000) -> Any:
        return await asyncio.to_thread(self.read, file_path, offset, limit)

    def read_text_with_revision(self, rel_path: str) -> tuple[str, int] | None:
        norm = normalize_shared_key(rel_path)
        item = self._pg_base_store.get(self._ns, norm)
        if item is None or not isinstance(item.value, Mapping) or _is_tombstone(item.value):
            return None
        fd = self._convert_store_item_to_file_data(item)
        text = file_data_to_string(fd)
        rev = int(item.value.get("revision") or 1)
        self.last_seen_revisions[norm] = rev
        return text, rev

    def _run_fenced_mutation(
        self,
        *,
        effect_key: str | None,
        tool_name: str,
        model_turn: str | None,
        call_id: str | None,
        args_meta: Mapping[str, Any],
        mutate: Any,
        active_checkpoint_ref: Mapping[str, Any] | None = None,
        extra_tx_hook: Callable[[TxConn], None] | None = None,
    ) -> dict[str, Any]:
        """Execute a `/shared/` mutation atomically under tasks/runs lease lock + tool_effects dedup."""
        with suppress(_ExpiredRunLeaseError), self._agentos_store.connection(True) as db:
            accepted, lease_until = self._agentos_store._lock_and_check_lease(db, self._run)
            if not accepted or lease_until is None:
                raise BusinessToolError("superseded")

            if effect_key is not None:
                existing_eff = db.execute(
                    "SELECT result_json FROM tool_effects WHERE run = %s AND effect_key = %s",
                    (self._run["id"], effect_key),
                ).fetchone()
                if existing_eff is not None and isinstance(existing_eff["result_json"], Mapping):
                    if active_checkpoint_ref is not None:
                        db.execute(
                            """UPDATE runs
                               SET active_checkpoint_ref = %s
                               WHERE id = %s AND lease = %s AND state = 'running'""",
                            (
                                jsonb(dict(active_checkpoint_ref)),
                                self._run["id"],
                                self._run["lease"],
                            ),
                        )
                    if time.time() >= lease_until:
                        raise _ExpiredRunLeaseError
                    return dict(existing_eff["result_json"])

            # Lock all existing rows for this thread's shared prefix in deterministic key order
            locked_rows = db.execute(
                """SELECT key, value FROM store
                   WHERE prefix = %s
                   ORDER BY key ASC
                   FOR UPDATE""",
                (self._prefix,),
            ).fetchall()
            current: dict[str, dict[str, Any]] = {
                str(r["key"]): dict(r["value"])
                for r in locked_rows
                if isinstance(r["value"], Mapping)
            }

            result, updates = mutate(db, current)
            # Enforce cumulative 20 MiB thread quota over live files
            projected = dict(current)
            for k, new_val in updates.items():
                projected[k] = new_val
            if _live_store_bytes(projected) > MAX_SHARED_THREAD_BYTES:
                raise Problem(413, "shared_quota_exceeded")

            for k in sorted(updates):
                db.execute(
                    """INSERT INTO store (prefix, key, value, created_at, updated_at)
                       VALUES (%s, %s, %s, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                       ON CONFLICT (prefix, key) DO UPDATE
                       SET value = EXCLUDED.value, updated_at = CURRENT_TIMESTAMP""",
                    (self._prefix, k, jsonb(updates[k])),
                )

            if extra_tx_hook is not None:
                extra_tx_hook(db)

            if effect_key is not None:
                db.execute(
                    """INSERT INTO tool_effects (
                           run, effect_key, tool, scope, model_turn, call_id, result_json, created
                       ) VALUES (%s, %s, %s, 'main', %s, %s, %s, %s)
                       ON CONFLICT (run, effect_key) DO NOTHING""",
                    (
                        self._run["id"],
                        effect_key,
                        tool_name,
                        model_turn,
                        call_id,
                        jsonb(result),
                        time.time(),
                    ),
                )

            if active_checkpoint_ref is not None:
                ref_payload = dict(active_checkpoint_ref)
                next_revs = dict(self.last_seen_revisions)
                for k, new_val in updates.items():
                    rev = new_val.get("revision")
                    if isinstance(rev, int):
                        if _is_tombstone(new_val):
                            next_revs.pop(k, None)
                        else:
                            next_revs[k] = rev
                if next_revs:
                    ref_payload["shared_revisions"] = next_revs
                db.execute(
                    """UPDATE runs
                       SET active_checkpoint_ref = %s
                       WHERE id = %s AND lease = %s AND state = 'running'""",
                    (
                        jsonb(ref_payload),
                        self._run["id"],
                        self._run["lease"],
                    ),
                )

            if time.time() >= lease_until:
                raise _ExpiredRunLeaseError

            for k, new_val in updates.items():
                rev = new_val.get("revision")
                if isinstance(rev, int):
                    if _is_tombstone(new_val):
                        self.last_seen_revisions.pop(k, None)
                    else:
                        self.last_seen_revisions[k] = rev
            return dict(result)
        raise BusinessToolError("superseded")

    def write(
        self,
        file_path: str,
        content: str,
        *,
        expected_revision: int | None = None,
        effect_key: str | None = None,
        model_turn: str | None = None,
        call_id: str | None = None,
        allow_overwrite: bool = True,
        active_checkpoint_ref: Mapping[str, Any] | None = None,
    ) -> WriteResult:
        try:
            norm = normalize_shared_key(file_path)
            _utf8_byte_length(content)
            eff_expected = (
                expected_revision
                if expected_revision is not None
                else self.last_seen_revisions.get(norm)
            )

            def _do_write(
                _db: TxConn, current: dict[str, dict[str, Any]]
            ) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
                prev = current.get(norm)
                prev_rev = int(prev.get("revision") or 0) if prev is not None else 0
                prev_alive = prev is not None and not _is_tombstone(prev)
                if prev_alive and not allow_overwrite:
                    raise Problem(403, "edit_file_disabled")
                if eff_expected is not None and prev_rev != eff_expected:
                    raise Problem(409, "shared_file_conflict")
                if prev is not None and not _is_tombstone(prev):
                    existing_fd = create_file_data(
                        file_data_to_string(
                            {
                                "content": prev["content"],
                                "encoding": str(prev.get("encoding", "utf-8")),
                            }
                        )
                    )
                    if isinstance(prev.get("created_at"), str):
                        existing_fd["created_at"] = prev["created_at"]
                    fd = update_file_data(existing_fd, content)
                else:
                    fd = create_file_data(content)
                fd["encoding"] = "utf-8"
                new_val = self._convert_file_data_to_store_value(fd)
                new_val["deleted"] = False
                new_val["revision"] = prev_rev + 1
                return {"path": norm, "revision": prev_rev + 1}, {norm: new_val}

            res = self._run_fenced_mutation(
                effect_key=effect_key,
                tool_name="write_file",
                model_turn=model_turn,
                call_id=call_id,
                args_meta={"path": norm},
                mutate=_do_write,
                active_checkpoint_ref=active_checkpoint_ref,
            )
            return WriteResult(path=str(res["path"]))
        except Problem as exc:
            return WriteResult(error=f"Error ({exc.code}): cannot write '{file_path}'")

    async def awrite(self, file_path: str, content: str) -> WriteResult:
        ctx = _SHARED_TOOL_CTX.get() or {}
        return await asyncio.to_thread(
            self.write,
            file_path,
            content,
            effect_key=ctx.get("effect_key"),
            model_turn=ctx.get("model_turn"),
            call_id=ctx.get("call_id"),
            allow_overwrite=bool(ctx.get("allow_overwrite", True)),
            active_checkpoint_ref=ctx.get("active_checkpoint_ref"),
        )

    def edit(
        self,
        file_path: str,
        old_string: str,
        new_string: str,
        replace_all: bool = False,
        *,
        expected_revision: int | None = None,
        effect_key: str | None = None,
        model_turn: str | None = None,
        call_id: str | None = None,
        active_checkpoint_ref: Mapping[str, Any] | None = None,
    ) -> EditResult:
        try:
            norm = normalize_shared_key(file_path)
            eff_expected = (
                expected_revision
                if expected_revision is not None
                else self.last_seen_revisions.get(norm)
            )

            def _do_edit(
                _db: TxConn, current: dict[str, dict[str, Any]]
            ) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
                prev = current.get(norm)
                if prev is None or _is_tombstone(prev):
                    raise Problem(404, "file_not_found")
                prev_rev = int(prev.get("revision") or 0)
                if eff_expected is not None and prev_rev != eff_expected:
                    raise Problem(409, "shared_file_conflict")
                raw_c = prev.get("content", "")
                text = "\n".join(raw_c) if isinstance(raw_c, list) else str(raw_c)
                replaced = perform_string_replacement(text, old_string, new_string, replace_all)
                if isinstance(replaced, str):
                    raise Problem(422, "hunk_not_found")
                new_text, occ = replaced
                _utf8_byte_length(new_text)
                existing_fd = create_file_data(text)
                if isinstance(prev.get("created_at"), str):
                    existing_fd["created_at"] = prev["created_at"]
                fd = update_file_data(existing_fd, new_text)
                fd["encoding"] = "utf-8"
                new_val = self._convert_file_data_to_store_value(fd)
                new_val["deleted"] = False
                new_val["revision"] = prev_rev + 1
                return {
                    "path": norm,
                    "occurrences": int(occ),
                    "revision": prev_rev + 1,
                }, {norm: new_val}

            res = self._run_fenced_mutation(
                effect_key=effect_key,
                tool_name="edit_file",
                model_turn=model_turn,
                call_id=call_id,
                args_meta={"path": norm},
                mutate=_do_edit,
                active_checkpoint_ref=active_checkpoint_ref,
            )
            return EditResult(path=str(res["path"]), occurrences=int(res["occurrences"]))
        except Problem as exc:
            return EditResult(error=f"Error ({exc.code}): cannot edit '{file_path}'")

    async def aedit(
        self,
        file_path: str,
        old_string: str,
        new_string: str,
        replace_all: bool = False,
    ) -> EditResult:
        ctx = _SHARED_TOOL_CTX.get() or {}
        return await asyncio.to_thread(
            self.edit,
            file_path,
            old_string,
            new_string,
            replace_all,
            effect_key=ctx.get("effect_key"),
            model_turn=ctx.get("model_turn"),
            call_id=ctx.get("call_id"),
            active_checkpoint_ref=ctx.get("active_checkpoint_ref"),
        )

    def delete_file(
        self,
        file_path: str,
        *,
        expected_revision: int | None = None,
        effect_key: str | None = None,
        model_turn: str | None = None,
        call_id: str | None = None,
        active_checkpoint_ref: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        norm = normalize_shared_key(file_path)
        eff_expected = (
            expected_revision
            if expected_revision is not None
            else self.last_seen_revisions.get(norm)
        )

        def _do_delete(
            _db: TxConn, current: dict[str, dict[str, Any]]
        ) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
            prefix = norm + "/"
            exact = current.get(norm)
            if exact is not None and not _is_tombstone(exact):
                prev_rev = int(exact.get("revision") or 0)
                if eff_expected is not None and prev_rev != eff_expected:
                    raise Problem(409, "shared_file_conflict")
                tomb = {
                    "deleted": True,
                    "revision": prev_rev + 1,
                    "modified_at": datetime.now(UTC).isoformat(),
                }
                return {"path": norm, "deleted": True, "revision": prev_rev + 1}, {norm: tomb}
            nested_keys = [
                k for k, v in current.items() if k.startswith(prefix) and not _is_tombstone(v)
            ]
            if not nested_keys:
                raise Problem(404, "file_not_found")
            now_iso = datetime.now(UTC).isoformat()
            updates: dict[str, dict[str, Any]] = {}
            max_rev = 0
            for nk in sorted(nested_keys):
                nprev = current[nk]
                nrev = int(nprev.get("revision") or 0)
                seen_n = self.last_seen_revisions.get(nk)
                if seen_n is not None and nrev != seen_n:
                    raise Problem(409, "shared_file_conflict")
                updates[nk] = {
                    "deleted": True,
                    "revision": nrev + 1,
                    "modified_at": now_iso,
                }
                max_rev = max(max_rev, nrev + 1)
            return {
                "path": norm,
                "deleted": True,
                "deleted_count": len(updates),
                "revision": max_rev,
            }, updates

        return self._run_fenced_mutation(
            effect_key=effect_key,
            tool_name="delete",
            model_turn=model_turn,
            call_id=call_id,
            args_meta={"path": norm},
            mutate=_do_delete,
            active_checkpoint_ref=active_checkpoint_ref,
        )

    def delete(
        self,
        file_path: str,
        *,
        expected_revision: int | None = None,
        effect_key: str | None = None,
        model_turn: str | None = None,
        call_id: str | None = None,
        active_checkpoint_ref: Mapping[str, Any] | None = None,
    ) -> DeleteResult:
        try:
            res = self.delete_file(
                file_path,
                expected_revision=expected_revision,
                effect_key=effect_key,
                model_turn=model_turn,
                call_id=call_id,
                active_checkpoint_ref=active_checkpoint_ref,
            )
            return DeleteResult(path=str(res["path"]))
        except Problem as exc:
            return DeleteResult(error=f"Error ({exc.code}): cannot delete '{file_path}'")

    async def adelete(self, file_path: str) -> DeleteResult:
        ctx = _SHARED_TOOL_CTX.get() or {}
        return await asyncio.to_thread(
            self.delete,
            file_path,
            effect_key=ctx.get("effect_key"),
            model_turn=ctx.get("model_turn"),
            call_id=ctx.get("call_id"),
            active_checkpoint_ref=ctx.get("active_checkpoint_ref"),
        )

    def apply_shared_batch(
        self,
        operations: Sequence[Mapping[str, Any]],
        *,
        expected_revisions: Mapping[str, int] | None = None,
        effect_key: str | None = None,
        model_turn: str | None = None,
        call_id: str | None = None,
        active_checkpoint_ref: Mapping[str, Any] | None = None,
        extra_tx_hook: Callable[[TxConn], None] | None = None,
    ) -> dict[str, Any]:
        """Atomically validate and apply a batch of `/shared/` operations in one DB transaction."""

        def _do_batch(
            _db: TxConn, current: dict[str, dict[str, Any]]
        ) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
            working: dict[str, dict[str, Any]] = {k: dict(v) for k, v in current.items()}
            touched: set[str] = set()
            checked_cas: set[str] = set()
            exp_map = expected_revisions or {}

            def _check_cas(key: str) -> None:
                if key in checked_cas:
                    return
                checked_cas.add(key)
                want_rev = exp_map.get(key)
                if want_rev is None:
                    want_rev = self.last_seen_revisions.get(key)
                if want_rev is None:
                    return
                cur_row = working.get(key)
                cur_rev = int(cur_row.get("revision") or 0) if cur_row is not None else 0
                if cur_rev != want_rev:
                    raise Problem(409, "shared_file_conflict")

            def _apply_hunks(text: str, hunks: Any) -> str:
                return apply_exact_hunks(text, list(hunks) if isinstance(hunks, Sequence) else hunks)

            summary_ops: list[dict[str, Any]] = []
            for op in operations:
                kind = str(op.get("op") or "")
                if kind == "add":
                    norm = normalize_shared_key(str(op["rel_path"]))
                    _check_cas(norm)
                    prev = working.get(norm)
                    if prev is not None and not _is_tombstone(prev):
                        raise Problem(409, "file_already_exists")
                    content = str(op.get("content") or "")
                    _utf8_byte_length(content)
                    prev_rev = int(prev.get("revision") or 0) if prev is not None else 0
                    fd = create_file_data(content)
                    fd["encoding"] = "utf-8"
                    val = self._convert_file_data_to_store_value(fd)
                    val["deleted"] = False
                    val["revision"] = prev_rev + 1
                    working[norm] = val
                    touched.add(norm)
                    summary_ops.append({"op": "add", "path": self.mount_prefix + norm})
                elif kind == "update":
                    norm = normalize_shared_key(str(op["rel_path"]))
                    _check_cas(norm)
                    prev = working.get(norm)
                    if prev is None or _is_tombstone(prev):
                        raise Problem(404, "file_not_found")
                    raw_c = prev.get("content", "")
                    text = "\n".join(raw_c) if isinstance(raw_c, list) else str(raw_c)
                    hunks = list(op.get("hunks") or ())
                    if not hunks:
                        raise Problem(422, "invalid_patch")
                    new_text = _apply_hunks(text, hunks)
                    _utf8_byte_length(new_text)
                    prev_rev = int(prev.get("revision") or 0)
                    existing_fd = create_file_data(text)
                    if isinstance(prev.get("created_at"), str):
                        existing_fd["created_at"] = prev["created_at"]
                    fd = update_file_data(existing_fd, new_text)
                    fd["encoding"] = "utf-8"
                    val = self._convert_file_data_to_store_value(fd)
                    val["deleted"] = False
                    val["revision"] = prev_rev + 1
                    working[norm] = val
                    touched.add(norm)
                    summary_ops.append({"op": "update", "path": self.mount_prefix + norm})
                elif kind == "delete":
                    norm = normalize_shared_key(str(op["rel_path"]))
                    _check_cas(norm)
                    prev = working.get(norm)
                    if prev is None or _is_tombstone(prev):
                        raise Problem(404, "file_not_found")
                    prev_rev = int(prev.get("revision") or 0)
                    working[norm] = {
                        "deleted": True,
                        "revision": prev_rev + 1,
                        "modified_at": datetime.now(UTC).isoformat(),
                    }
                    touched.add(norm)
                    summary_ops.append({"op": "delete", "path": self.mount_prefix + norm})
                elif kind == "move":
                    src_norm = normalize_shared_key(str(op["rel_source"]))
                    dst_norm = normalize_shared_key(str(op["rel_destination"]))
                    _check_cas(src_norm)
                    _check_cas(dst_norm)
                    prev_src = working.get(src_norm)
                    if prev_src is None or _is_tombstone(prev_src):
                        raise Problem(404, "file_not_found")
                    prev_dst = working.get(dst_norm)
                    if prev_dst is not None and not _is_tombstone(prev_dst):
                        raise Problem(409, "file_already_exists")
                    raw_c = prev_src.get("content", "")
                    text = "\n".join(raw_c) if isinstance(raw_c, list) else str(raw_c)
                    hunks = list(op.get("hunks") or ())
                    new_text = _apply_hunks(text, hunks) if hunks else text
                    _utf8_byte_length(new_text)
                    src_rev = int(prev_src.get("revision") or 0)
                    dst_rev = int(prev_dst.get("revision") or 0) if prev_dst is not None else 0
                    working[src_norm] = {
                        "deleted": True,
                        "revision": src_rev + 1,
                        "modified_at": datetime.now(UTC).isoformat(),
                    }
                    fd = create_file_data(new_text)
                    fd["encoding"] = "utf-8"
                    val = self._convert_file_data_to_store_value(fd)
                    val["deleted"] = False
                    val["revision"] = dst_rev + 1
                    working[dst_norm] = val
                    touched.add(src_norm)
                    touched.add(dst_norm)
                    summary_ops.append(
                        {
                            "op": "move",
                            "source": self.mount_prefix + src_norm,
                            "destination": self.mount_prefix + dst_norm,
                        }
                    )
                else:
                    raise Problem(422, "invalid_patch")

            updates = {k: working[k] for k in touched}
            return {"ok": True, "applied": len(summary_ops), "operations": summary_ops}, updates

        return self._run_fenced_mutation(
            effect_key=effect_key,
            tool_name="apply_patch",
            model_turn=model_turn,
            call_id=call_id,
            args_meta={"count": len(operations)},
            mutate=_do_batch,
            active_checkpoint_ref=active_checkpoint_ref,
            extra_tx_hook=extra_tx_hook,
        )
