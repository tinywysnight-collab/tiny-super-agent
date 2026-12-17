"""Persist wheel delivery, per-process loading receipts and fleet admission."""

from __future__ import annotations

import hashlib
import time
from typing import TYPE_CHECKING

from .db import TxConn, jsonb

if TYPE_CHECKING:
    from .store import Row, Store

HEARTBEAT_TTL = 30.0


def can_claim(db: TxConn, worker: tuple[str, str] | None, now: float) -> bool:
    if worker is None:
        managed = db.execute(
            "SELECT 1 FROM plugin_workers UNION ALL SELECT 1 FROM plugin_wheels LIMIT 1"
        )
        return managed.fetchone() is None
    row = db.execute(
        """SELECT 1
           FROM plugin_workers w
           WHERE worker_id = %s AND instance = %s AND phase = 'active'
             AND last_seen >= %s
             AND NOT EXISTS (
                 SELECT 1 FROM plugin_wheels p
                 WHERE published = TRUE
                   AND NOT EXISTS (
                       SELECT 1 FROM plugin_installs i
                       WHERE i.digest = p.digest
                         AND i.worker_id = w.worker_id
                         AND i.instance = w.instance
                         AND i.status = 'ready'
                   )
             )""",
        (*worker, now - HEARTBEAT_TTL),
    ).fetchone()
    return row is not None


def _current(db: TxConn, worker_id: str, instance: str) -> Row:
    from .store import Problem

    row = db.execute(
        "SELECT last_seen, phase FROM plugin_workers WHERE worker_id = %s AND instance = %s AND phase != 'drained'",
        (worker_id, instance),
    ).fetchone()
    if row is None:
        raise Problem(409, "stale_worker_instance")
    return dict(row)


def _touch(
    db: TxConn, worker_id: str, instance: str, now: float
) -> tuple[str, str] | None:
    worker = _current(db, worker_id, instance)
    rejoining = worker["last_seen"] < now - HEARTBEAT_TTL
    db.execute(
        "UPDATE plugin_workers SET phase = %s, last_seen = %s WHERE worker_id = %s AND instance = %s",
        ("starting" if rejoining else worker["phase"], now, worker_id, instance),
    )
    return (worker_id, instance) if rejoining else None


def _retire(db: TxConn, worker_id: str, instance: str) -> None:
    db.execute(
        """UPDATE plugin_installs
           SET target = FALSE, status = 'drained'
           WHERE worker_id = %s AND instance = %s
             AND digest IN (SELECT digest FROM plugin_wheels WHERE published = FALSE)""",
        (worker_id, instance),
    )


def _advance(
    db: TxConn,
    now: float,
    joining: tuple[str, str] | None = None,
) -> None:
    online_since = now - HEARTBEAT_TTL
    db.execute(
        """UPDATE plugin_workers AS w
           SET phase = 'active'
           WHERE phase = 'starting' AND last_seen >= %s
             AND NOT EXISTS (
                 SELECT 1 FROM plugin_installs i
                 WHERE i.worker_id = w.worker_id
                   AND i.instance = w.instance
                   AND i.status != 'ready'
             )""",
        (online_since,),
    )
    join_worker, join_instance = joining or (None, None)
    db.execute(
        """UPDATE plugin_installs
           SET target = TRUE
           WHERE seq IN (
               SELECT (
                   SELECT i.seq
                   FROM plugin_installs i
                   JOIN plugin_workers w USING (worker_id, instance)
                   WHERE i.digest = p.digest
                     AND w.phase != 'drained'
                     AND w.last_seen >= %s
                     AND (
                         w.phase = 'active'
                         OR (w.worker_id = %s::text AND w.instance = %s::text)
                     )
                   ORDER BY (w.phase = 'active') DESC, i.seq ASC
                   LIMIT 1
               )
               FROM plugin_wheels p
               WHERE p.published = FALSE
                 AND NOT EXISTS (
                     SELECT 1 FROM plugin_installs i
                     WHERE i.digest = p.digest AND i.target = TRUE
                 )
           )""",
        (online_since, join_worker, join_instance),
    )
    db.execute(
        """UPDATE plugin_wheels AS p
           SET published = TRUE
           WHERE published = FALSE
             AND manifest IS NOT NULL
             AND EXISTS (
                 SELECT 1 FROM plugin_workers
                 WHERE phase = 'active' AND last_seen >= %s
             )
             AND NOT EXISTS (
                 SELECT 1
                 FROM plugin_installs i
                 JOIN plugin_workers w USING (worker_id, instance)
                 WHERE i.digest = p.digest
                   AND (i.target = TRUE OR (w.phase = 'active' AND w.last_seen >= %s))
                   AND i.status != 'ready'
             )""",
        (online_since, online_since),
    )


def _instructions(db: TxConn, worker_id: str, instance: str, now: float) -> Row:
    rows = db.execute(
        """SELECT p.digest, p.name, p.version, p.filename, i.attempt
           FROM plugin_wheels p
           JOIN plugin_installs i USING (digest)
           WHERE i.worker_id = %s AND i.instance = %s AND i.status = 'pending'
           ORDER BY p.seq""",
        (worker_id, instance),
    )
    return {
        "eligible": can_claim(db, (worker_id, instance), now),
        "assignments": [dict(r) for r in rows],
    }


def _detail(db: TxConn, digest: str, now: float) -> Row:
    from .store import one

    wheel = one(
        db,
        "SELECT digest, name, version, filename, published FROM plugin_wheels WHERE digest = %s",
        (digest,),
    )
    rows = db.execute(
        """SELECT i.worker_id, i.instance, i.status, i.error, i.target,
                  w.phase, w.last_seen, w.instance AS current
           FROM plugin_installs i
           JOIN plugin_workers w USING (worker_id)
           WHERE digest = %s
           ORDER BY worker_id, i.seq""",
        (digest,),
    )
    workers: list[Row] = []
    ready = total = 0
    for r in rows:
        retired = r["instance"] != r["current"] or r["phase"] == "drained"
        target = bool(r["target"])
        total += target
        ready += target and r["status"] == "ready"
        workers.append(
            {
                "worker_id": r["worker_id"],
                "instance": r["instance"],
                "target": target,
                "status": "drained" if retired else r["status"],
                "error": r["error"],
                "online": not retired and r["last_seen"] >= now - HEARTBEAT_TTL,
            }
        )
    state = "published" if wheel.pop("published") else ("installing" if total else "waiting")
    tools = [
        str(r["id"])
        for r in db.execute(
            "SELECT id FROM plugin_tools WHERE digest = %s ORDER BY id",
            (digest,),
        )
    ]
    return wheel | {
        "workers": workers,
        "state": state,
        "ready": ready,
        "total": total,
        "tools": tools,
    }


def _record_tools(db: TxConn, digest: str, tools: list[Row]) -> str | None:
    from .store import RESERVED_TOOL_NAMES, WEB_SEARCH, one

    if not tools:
        return "Wheel has no tool entry points"
    definitions: dict[str, Row] = {}
    for tool in tools:
        if not all(
            isinstance(tool.get(k), str) and tool[k].strip()
            for k in ("id", "label", "description")
        ):
            return "Invalid tool metadata"
        params = tool.get("parameters")
        if not isinstance(params, dict) or params.get("type") != "object":
            return "Invalid tool parameter schema"
        tool_id = str(tool["id"])
        legacy = tool_id == WEB_SEARCH and db.execute(
            "SELECT 1 FROM plugin_tools WHERE id = %s AND digest = %s", (tool_id, digest)
        ).fetchone() is not None
        if tool_id in definitions or (tool_id in RESERVED_TOOL_NAMES and not legacy):
            return f"Tool ID conflict: {tool_id}"
        definitions[tool_id] = {k: tool[k] for k in ("id", "label", "description", "parameters")}
    existing = one(
        db,
        "SELECT manifest FROM plugin_wheels WHERE digest = %s",
        (digest,),
    )["manifest"]
    if existing is not None:
        return None if existing == definitions else "Tool definitions differ between Workers"
    for tool_id in sorted(definitions):
        if db.execute(
            "SELECT 1 FROM plugin_tools WHERE id = %s UNION ALL SELECT 1 FROM mcp_tools WHERE id = %s",
            (tool_id, tool_id),
        ).fetchone():
            return f"Tool ID conflict: {tool_id}"
    db.executemany(
        "INSERT INTO plugin_tools (id, digest, definition) VALUES (%s, %s, %s)",
        [(tool_id, digest, jsonb(definitions[tool_id])) for tool_id in sorted(definitions)],
    )
    db.execute(
        "UPDATE plugin_wheels SET manifest = %s WHERE digest = %s",
        (jsonb(definitions), digest),
    )
    return None


class Rollouts:
    def __init__(self, store: Store) -> None:
        self.store = store

    def upload(self, name: str, version: str, filename: str, content: bytes) -> Row:
        from .store import Problem

        digest = hashlib.sha256(content).hexdigest()
        with self.store.connection(True) as db:
            db.execute("SELECT id FROM workspaces WHERE id = 'workspace' FOR UPDATE")
            existing = db.execute(
                "SELECT digest, version FROM plugin_wheels WHERE name = %s",
                (name,),
            ).fetchone()
            now = time.time()
            if existing:
                if existing["digest"] == digest:
                    return _detail(db, digest, now)
                code = (
                    "wheel_conflict"
                    if existing["version"] == version
                    else "wheel_upgrade_unsupported"
                )
                raise Problem(409, code)
            db.execute(
                """INSERT INTO plugin_wheels (digest, name, version, filename, content)
                   VALUES (%s, %s, %s, %s, %s)""",
                (digest, name, version, filename, content),
            )
            db.execute(
                """INSERT INTO plugin_installs (digest, worker_id, instance, target)
                   SELECT %s, worker_id, instance, (phase = 'active' AND last_seen >= %s)
                   FROM plugin_workers
                   WHERE phase != 'drained'""",
                (digest, now - HEARTBEAT_TTL),
            )
            _advance(db, now)
            return _detail(db, digest, now)

    def download(
        self,
        digest: str,
        worker_id: str | None = None,
        instance: str | None = None,
    ) -> bytes:
        from .store import Problem, one

        with self.store.connection() as db:
            if worker_id is not None or instance is not None:
                if worker_id is None or instance is None:
                    raise Problem(409, "stale_worker_instance")
                _current(db, worker_id, instance)
                one(
                    db,
                    "SELECT 1 FROM plugin_installs WHERE digest = %s AND worker_id = %s AND instance = %s",
                    (digest, worker_id, instance),
                )
            return bytes(
                one(db, "SELECT content FROM plugin_wheels WHERE digest = %s", (digest,))["content"]
            )

    def register(self, worker_id: str, instance: str) -> Row:
        from .store import Problem

        with self.store.connection(True) as db:
            current = db.execute(
                "SELECT instance, phase FROM plugin_workers WHERE worker_id = %s",
                (worker_id,),
            ).fetchone()
            now = time.time()
            if current is not None and current["instance"] == instance:
                joining = _touch(db, worker_id, instance, now)
            else:
                joining = (worker_id, instance)
                if db.execute(
                    "SELECT 1 FROM plugin_instances WHERE worker_id = %s AND instance = %s",
                    (worker_id, instance),
                ).fetchone():
                    raise Problem(409, "stale_worker_instance")
                old = current["instance"] if current else None
                db.execute(
                    """INSERT INTO plugin_workers (worker_id, instance, phase, last_seen)
                       VALUES (%s, %s, 'starting', %s)
                       ON CONFLICT (worker_id) DO UPDATE
                       SET instance = EXCLUDED.instance,
                           phase = 'starting',
                           last_seen = EXCLUDED.last_seen""",
                    (worker_id, instance, now),
                )
                db.execute(
                    "INSERT INTO plugin_instances (worker_id, instance) VALUES (%s, %s)",
                    (worker_id, instance),
                )
                db.execute(
                    """INSERT INTO plugin_installs (digest, worker_id, instance, target)
                       SELECT p.digest, %s, %s, COALESCE(old.target, FALSE) AND NOT p.published
                       FROM plugin_wheels p
                       LEFT JOIN plugin_installs old
                         ON old.digest = p.digest
                        AND old.worker_id = %s
                        AND old.instance = %s::text""",
                    (worker_id, instance, worker_id, old),
                )
                if old is not None:
                    _retire(db, worker_id, old)
            _advance(db, now, joining)
            return _instructions(db, worker_id, instance, now)

    def heartbeat(self, worker_id: str, instance: str) -> Row:
        with self.store.connection(True) as db:
            now = time.time()
            joining = _touch(db, worker_id, instance, now)
            _advance(db, now, joining)
            return _instructions(db, worker_id, instance, now)

    def report(
        self,
        worker_id: str,
        instance: str,
        digest: str,
        tools: list[Row] | None,
        error: str | None,
        attempt: int = 1,
    ) -> Row:
        from .store import one

        with self.store.connection(True) as db:
            assignment = (digest, worker_id, instance)
            entry = one(
                db,
                "SELECT status, attempt FROM plugin_installs WHERE digest = %s AND worker_id = %s AND instance = %s",
                assignment,
            )
            now = time.time()
            if attempt != entry["attempt"]:
                _current(db, worker_id, instance)
                return _instructions(db, worker_id, instance, now) | {"accepted": False}
            joining = _touch(db, worker_id, instance, now)
            status = str(entry["status"])
            if status == "pending":
                failure = error or _record_tools(db, digest, tools or [])
                status = "failed" if failure else "ready"
                db.execute(
                    """UPDATE plugin_installs SET status = %s, error = %s
                       WHERE digest = %s AND worker_id = %s AND instance = %s""",
                    (status, failure, *assignment),
                )
            _advance(db, now, joining)
            return _instructions(db, worker_id, instance, now) | {"accepted": status == "ready"}

    def drain(self, worker_id: str, instance: str) -> Row:
        with self.store.connection(True) as db:
            _current(db, worker_id, instance)
            db.execute(
                "UPDATE plugin_workers SET phase = 'drained' WHERE worker_id = %s",
                (worker_id,),
            )
            _retire(db, worker_id, instance)
            _advance(db, time.time())
            return {"eligible": False, "assignments": []}

    def retry(self, digest: str, worker_id: str) -> Row:
        from .store import Problem

        with self.store.connection(True) as db:
            result = db.execute(
                """UPDATE plugin_installs
                   SET status = 'pending', error = NULL, attempt = attempt + 1
                   WHERE digest = %s AND worker_id = %s AND status = 'failed'
                     AND instance = (
                         SELECT instance FROM plugin_workers
                         WHERE worker_id = %s AND phase != 'drained'
                     )""",
                (digest, worker_id, worker_id),
            )
            if not result.rowcount:
                raise Problem(409, "install_not_failed")
            return _detail(db, digest, time.time())

    def catalog(self) -> list[Row]:
        with self.store.connection() as db:
            return [
                dict(row["definition"])
                for row in db.execute(
                    """SELECT definition
                       FROM plugin_tools
                       JOIN plugin_wheels USING (digest)
                       WHERE published = TRUE
                       ORDER BY id"""
                )
            ]

    def revision(self) -> int:
        with self.store.connection() as db:
            row = db.execute(
                """SELECT (SELECT COUNT(*) FROM plugin_wheels WHERE published = TRUE) +
                          COALESCE((SELECT revision FROM mcp_catalog_revision WHERE id = 1), 0) AS rev"""
            ).fetchone()
            assert row is not None
            return int(row["rev"])

    def list(self) -> list[Row]:
        with self.store.connection() as db:
            now = time.time()
            return [
                _detail(db, str(r["digest"]), now)
                for r in db.execute("SELECT digest FROM plugin_wheels ORDER BY seq DESC")
            ]
