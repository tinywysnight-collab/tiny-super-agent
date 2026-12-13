"""Durable reservations and acknowledgements for tools with possible side effects."""

import asyncio
import hashlib
import json
import sqlite3
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass

import httpx

from .store import Problem, Row, Store, mcp_execution_member, uid

KEY_NAMES = {"idempotency_key", "idempotencyKey"}
plugin_dispatch: ContextVar[str | None] = ContextVar("plugin_dispatch", default=None)


class LostToolReply(ValueError):
    """The plugin process exited without an acknowledgement."""


def require_confirmed_effects(db: sqlite3.Connection, sources: str) -> None:
    if db.execute(
        """WITH affected AS (SELECT task FROM runs WHERE id IN (SELECT value FROM json_each(?)))
           SELECT 1 FROM pending_tool_writes WHERE task IN affected
           UNION ALL SELECT 1 FROM pr_publication_attempts WHERE task IN affected AND NOT confirmed
           UNION ALL SELECT 1 FROM run_events e WHERE e.run IN (SELECT value FROM json_each(?))
             AND e.kind='tool_request' AND json_extract(e.data,'$.effect')=1
             AND NOT EXISTS (SELECT 1 FROM tool_calls c WHERE c.run=e.run
               AND c.name=json_extract(e.data,'$.name') AND NOT c.framework
               AND c.model_turn IS json_extract(e.data,'$.model_turn')
               AND c.call_id=json_extract(e.data,'$.id') AND c.status='completed')""",
        (sources, sources),
    ).fetchone():
        raise Problem(409, "tool_outcome_unknown")


def digest(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def dispatch_key(run_id: str, step: str, tool: str) -> str:
    return digest([run_id, step, tool])


@dataclass(frozen=True)
class Dispatch:
    key: str
    binding: str
    args_digest: str

    @classmethod
    def prepare(cls, run: Row, entry: Row, args: Row, revision: str) -> tuple["Dispatch", Row]:
        clean = {name: value for name, value in args.items() if name not in KEY_NAMES}
        step = run.get("dispatch_step")
        key = dispatch_key(run["id"], step, entry["id"]) if step else ""
        binding = digest(
            [
                run["ws"],
                run["task"],
                run["version"],
                mcp_execution_member(run),
                run.get("approval_scope"),
                entry.get("server"),
                revision,
                clean,
            ]
        )
        prepared = clean.copy()
        if key:
            for name in KEY_NAMES.intersection(entry["parameters"].get("properties", {})):
                prepared[name] = key
        return cls(key, binding, digest(clean)), prepared

    def prior(self, db: sqlite3.Connection) -> Row | None:
        if not self.key:
            return None
        row = db.execute(
            "SELECT binding,result FROM tool_dispatch_results WHERE dispatch_key=?", (self.key,)
        ).fetchone()
        if not row:
            return None
        if row["binding"] != self.binding:
            raise Problem(409, "tool_outcome_unknown")
        return {"result": json.loads(row["result"])}

    def replay(self, store: Store, run: Row) -> Row | None:
        with store.connection() as db:
            if not store._holds_lease(db, run):
                raise Problem(409, "superseded")
            return self.prior(db)

    def reserve(self, store: Store, run: Row, tool: str) -> tuple[str | None, Row | None]:
        reservation = uid()
        with store.connection(True) as db:
            if not store._holds_lease(db, run):
                raise Problem(409, "superseded")
            prior = self.prior(db)
            if prior is not None:
                return None, prior
            changed = db.execute(
                """INSERT OR IGNORE INTO pending_tool_writes(id,task,tool,arguments_digest,dispatch_key)
                   VALUES (?,?,?,?,?)""",
                (reservation, run["task"], tool, self.args_digest, self.key or None),
            ).rowcount
            if not changed:
                raise Problem(409, "tool_outcome_unknown")
        return reservation, None

    def confirm(
        self, store: Store, task: str, result: object, reservation: str | None, marker: str = ""
    ) -> None:
        with store.connection(True) as db:
            keys = {self.key: self.binding} if self.key else {}
            if marker:
                original = db.execute(
                    """UPDATE pr_publication_attempts SET confirmed=1 WHERE marker=?
                       RETURNING dispatch_key,binding""",
                    (marker,),
                ).fetchone()
                if original and original["dispatch_key"]:
                    keys[original["dispatch_key"]] = original["binding"]
            if keys:
                encoded = json.dumps(result, ensure_ascii=False)
                db.executemany(
                    """INSERT OR IGNORE INTO tool_dispatch_results(dispatch_key,task,result,binding)
                       VALUES (?,?,?,?)""",
                    [(key, task, encoded, binding) for key, binding in keys.items()],
                )
            if reservation:
                db.execute("DELETE FROM pending_tool_writes WHERE id=?", (reservation,))


def release(store: Store, reservation: str) -> None:
    with store.connection(True) as db:
        db.execute("DELETE FROM pending_tool_writes WHERE id=?", (reservation,))


async def call_plugin(
    store: Store,
    run: Row,
    name: str,
    dispatch: Dispatch,
    args: Row,
    call: Callable[[str, Row], Awaitable[object]],
) -> object:
    reservation, prior = await asyncio.to_thread(dispatch.reserve, store, run, name)
    if prior is not None:
        return prior["result"]
    token = plugin_dispatch.set(dispatch.key or None)
    try:
        result = await call(name, args)
    except (httpx.TransportError, LostToolReply) as exc:
        raise Problem(409, "tool_outcome_unknown") from exc
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in {408, 502, 503, 504}:
            raise Problem(409, "tool_outcome_unknown") from exc
        if reservation:
            await asyncio.to_thread(release, store, reservation)
        raise
    except (ValueError, KeyError, Problem):
        if reservation:
            await asyncio.to_thread(release, store, reservation)
        raise
    finally:
        plugin_dispatch.reset(token)
    await asyncio.to_thread(dispatch.confirm, store, run["task"], result, reservation)
    return result
