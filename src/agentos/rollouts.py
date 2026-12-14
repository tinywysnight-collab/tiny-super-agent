"""Persist wheel delivery, per-process loading receipts and fleet admission."""

import hashlib
import json
import sqlite3
import time

from .store import RETIRED_TOOL_NAMES, Problem, Row, Store, one

HEARTBEAT_TTL = 30.0


def can_claim(db: sqlite3.Connection, worker: tuple[str, str] | None, now: float) -> bool:
    if worker is None:
        # Standalone Workers serve installations that have not enabled fleet management.
        managed = db.execute(
            "SELECT 1 FROM plugin_workers UNION ALL SELECT 1 FROM plugin_wheels LIMIT 1"
        )
        return managed.fetchone() is None
    row = db.execute(
        """SELECT 1 FROM plugin_workers w WHERE worker_id=? AND instance=? AND phase='active'
           AND last_seen>=? AND NOT EXISTS (
               SELECT 1 FROM plugin_wheels p WHERE published=1 AND NOT EXISTS (
                   SELECT 1 FROM plugin_installs i WHERE i.digest=p.digest AND i.worker_id=w.worker_id
                   AND i.instance=w.instance AND i.status='ready'))""",
        (*worker, now - HEARTBEAT_TTL),
    ).fetchone()
    return row is not None


def _current(db: sqlite3.Connection, worker_id: str, instance: str) -> Row:
    row = db.execute(
        "SELECT last_seen,phase FROM plugin_workers WHERE worker_id=? AND instance=? AND phase!='drained'",
        (worker_id, instance),
    ).fetchone()
    if row is None:
        raise Problem(409, "stale_worker_instance")
    return dict(row)


def _touch(
    db: sqlite3.Connection, worker_id: str, instance: str, now: float
) -> tuple[str, str] | None:
    # A returning process keeps its loaded tools, but must catch up before claiming again.
    worker = _current(db, worker_id, instance)
    rejoining = worker["last_seen"] < now - HEARTBEAT_TTL
    db.execute(
        "UPDATE plugin_workers SET phase=?,last_seen=? WHERE worker_id=? AND instance=?",
        ("starting" if rejoining else worker["phase"], now, worker_id, instance),
    )
    return (worker_id, instance) if rejoining else None


def _retire(db: sqlite3.Connection, worker_id: str, instance: str) -> None:
    # Keep the delivery snapshot of already published packages for the administrator.
    db.execute(
        """UPDATE plugin_installs SET target=0,status='drained' WHERE worker_id=? AND instance=?
           AND digest IN (SELECT digest FROM plugin_wheels WHERE published=0)""",
        (worker_id, instance),
    )


def _advance(db: sqlite3.Connection, now: float, joining: tuple[str, str] | None = None) -> None:
    online_since = now - HEARTBEAT_TTL
    # A new process starts with an assignment for every wheel, including pending releases.
    db.execute(
        """UPDATE plugin_workers AS w SET phase='active' WHERE phase='starting' AND last_seen>=?
           AND NOT EXISTS (
               SELECT 1 FROM plugin_installs i WHERE i.worker_id=w.worker_id AND i.instance=w.instance
               AND i.status!='ready')""",
        (online_since,),
    )
    # With no targets, adopt an admitted Worker or the first process joining the pool.
    db.execute(
        """UPDATE plugin_installs SET target=1 WHERE rowid IN (
             SELECT (SELECT i.rowid FROM plugin_installs i JOIN plugin_workers w USING(worker_id,instance)
                     WHERE i.digest=p.digest AND w.phase!='drained' AND w.last_seen>=?
                     AND (w.phase='active' OR (w.worker_id,w.instance)=(?,?))
                     ORDER BY (w.phase='active') DESC,i.rowid LIMIT 1)
             FROM plugin_wheels p WHERE p.published=0 AND NOT EXISTS (
                 SELECT 1 FROM plugin_installs i WHERE i.digest=p.digest AND i.target=1))""",
        (online_since, *(joining or (None, None))),
    )
    # Offline recipients keep their target flag. A graceful drain revokes that flag
    # and admission in this same transaction. Delivery alone never publishes a package.
    db.execute(
        """UPDATE plugin_wheels AS p SET published=1 WHERE published=0 AND manifest IS NOT NULL
           AND EXISTS (SELECT 1 FROM plugin_workers WHERE phase='active' AND last_seen>=?)
           AND NOT EXISTS (
               SELECT 1 FROM plugin_installs i JOIN plugin_workers w USING(worker_id,instance)
               WHERE i.digest=p.digest AND (i.target=1 OR (w.phase='active' AND w.last_seen>=?))
               AND i.status!='ready')""",
        (online_since, online_since),
    )


def _instructions(db: sqlite3.Connection, worker_id: str, instance: str, now: float) -> Row:
    rows = db.execute(
        """SELECT p.digest,p.name,p.version,p.filename,i.attempt FROM plugin_wheels p
           JOIN plugin_installs i USING(digest) WHERE i.worker_id=? AND i.instance=?
           AND i.status='pending' ORDER BY p.rowid""",
        (worker_id, instance),
    )
    return {
        "eligible": can_claim(db, (worker_id, instance), now),
        "assignments": [dict(r) for r in rows],
    }


def _detail(db: sqlite3.Connection, digest: str, now: float) -> Row:
    wheel = one(
        db,
        "SELECT digest,name,version,filename,published FROM plugin_wheels WHERE digest=?",
        (digest,),
    )
    rows = db.execute(
        """SELECT i.worker_id,i.instance,i.status,i.error,i.target,w.phase,w.last_seen,w.instance AS current
           FROM plugin_installs i JOIN plugin_workers w USING(worker_id)
           WHERE digest=? ORDER BY worker_id,i.rowid""",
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
        str(r[0])
        for r in db.execute("SELECT id FROM plugin_tools WHERE digest=? ORDER BY id", (digest,))
    ]
    return wheel | {
        "workers": workers,
        "state": state,
        "ready": ready,
        "total": total,
        "tools": tools,
    }


def _record_tools(db: sqlite3.Connection, digest: str, tools: list[Row]) -> str | None:
    if not tools:
        return "Wheel has no tool entry points"
    definitions: dict[str, Row] = {}
    for tool in tools:
        if not all(
            isinstance(tool.get(k), str) and tool[k].strip() for k in ("id", "label", "description")
        ):
            return "Invalid tool metadata"
        params = tool.get("parameters")
        if not isinstance(params, dict) or params.get("type") != "object":
            return "Invalid tool parameter schema"
        tool_id = tool["id"]
        if tool_id in definitions or tool_id in (*RETIRED_TOOL_NAMES, "ask_user"):
            return f"Tool ID conflict: {tool_id}"
        definitions[tool_id] = {k: tool[k] for k in ("id", "label", "description", "parameters")}
    manifest = json.dumps(definitions, sort_keys=True)
    existing = one(db, "SELECT manifest FROM plugin_wheels WHERE digest=?", (digest,))["manifest"]
    if existing is not None:
        return None if existing == manifest else "Tool definitions differ between Workers"
    for tool_id in definitions:
        if db.execute("SELECT 1 FROM plugin_tools WHERE id=? UNION ALL SELECT 1 FROM mcp_tools WHERE id=?", (tool_id,tool_id)).fetchone():
            return f"Tool ID conflict: {tool_id}"
    db.executemany(
        "INSERT INTO plugin_tools VALUES(?,?,?)",
        ((tool_id, digest, json.dumps(definition)) for tool_id, definition in definitions.items()),
    )
    db.execute("UPDATE plugin_wheels SET manifest=? WHERE digest=?", (manifest, digest))
    return None


class Rollouts:
    def __init__(self, store: Store):
        self.store = store

    def upload(self, name: str, version: str, filename: str, content: bytes) -> Row:
        digest = hashlib.sha256(content).hexdigest()
        with self.store.connection(True) as db:
            existing = db.execute(
                "SELECT digest,version FROM plugin_wheels WHERE name=?", (name,)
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
                "INSERT INTO plugin_wheels(digest,name,version,filename,content) VALUES(?,?,?,?,?)",
                (digest, name, version, filename, content),
            )
            db.execute(
                """INSERT INTO plugin_installs(digest,worker_id,instance,target)
                   SELECT ?,worker_id,instance,phase='active' AND last_seen>=?
                   FROM plugin_workers WHERE phase!='drained'""",
                (digest, now - HEARTBEAT_TTL),
            )
            _advance(db, now)
            return _detail(db, digest, now)

    def download(
        self, digest: str, worker_id: str | None = None, instance: str | None = None
    ) -> bytes:
        with self.store.connection() as db:
            if worker_id is not None or instance is not None:
                if worker_id is None or instance is None:
                    raise Problem(409, "stale_worker_instance")
                _current(db, worker_id, instance)
                one(
                    db,
                    "SELECT 1 FROM plugin_installs WHERE digest=? AND worker_id=? AND instance=?",
                    (digest, worker_id, instance),
                )
            return bytes(
                one(db, "SELECT content FROM plugin_wheels WHERE digest=?", (digest,))["content"]
            )

    def register(self, worker_id: str, instance: str) -> Row:
        with self.store.connection(True) as db:
            current = db.execute(
                "SELECT instance,phase FROM plugin_workers WHERE worker_id=?", (worker_id,)
            ).fetchone()
            now = time.time()
            if current is not None and current["instance"] == instance:
                joining = _touch(db, worker_id, instance, now)
            else:
                joining = (worker_id, instance)
                if db.execute(
                    "SELECT 1 FROM plugin_instances WHERE worker_id=? AND instance=?",
                    (worker_id, instance),
                ).fetchone():
                    raise Problem(409, "stale_worker_instance")
                old = current["instance"] if current else None
                db.execute(
                    """INSERT INTO plugin_workers VALUES(?,?,'starting',?)
                       ON CONFLICT(worker_id) DO UPDATE SET instance=excluded.instance,phase='starting',last_seen=excluded.last_seen""",
                    (worker_id, instance, now),
                )
                db.execute("INSERT INTO plugin_instances VALUES(?,?)", (worker_id, instance))
                # A restarted target must reconfirm its own receipt. Other joining
                # processes catch up without inflating the original rollout denominator.
                db.execute(
                    """INSERT INTO plugin_installs(digest,worker_id,instance,target)
                       SELECT p.digest,?,?,coalesce(old.target,0) AND p.published=0 FROM plugin_wheels p
                       LEFT JOIN plugin_installs old ON old.digest=p.digest AND old.worker_id=? AND old.instance=?""",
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
        with self.store.connection(True) as db:
            assignment = (digest, worker_id, instance)
            entry = one(
                db,
                "SELECT status,attempt FROM plugin_installs WHERE digest=? AND worker_id=? AND instance=?",
                assignment,
            )
            now = time.time()
            if attempt != entry["attempt"]:
                _current(db, worker_id, instance)
                return _instructions(db, worker_id, instance, now) | {"accepted": False}
            joining = _touch(db, worker_id, instance, now)
            status = entry["status"]
            if status == "pending":
                failure = error or _record_tools(db, digest, tools or [])
                status = "failed" if failure else "ready"
                db.execute(
                    """UPDATE plugin_installs SET status=?,error=? WHERE digest=? AND worker_id=? AND instance=?""",
                    (status, failure, *assignment),
                )
            _advance(db, now, joining)
            return _instructions(db, worker_id, instance, now) | {"accepted": status == "ready"}

    def drain(self, worker_id: str, instance: str) -> Row:
        with self.store.connection(True) as db:
            _current(db, worker_id, instance)
            db.execute("UPDATE plugin_workers SET phase='drained' WHERE worker_id=?", (worker_id,))
            _retire(db, worker_id, instance)
            _advance(db, time.time())
            return {"eligible": False, "assignments": []}

    def retry(self, digest: str, worker_id: str) -> Row:
        with self.store.connection(True) as db:
            result = db.execute(
                """UPDATE plugin_installs SET status='pending',error=NULL,attempt=attempt+1 WHERE digest=? AND worker_id=?
                   AND status='failed' AND instance=(SELECT instance FROM plugin_workers WHERE worker_id=? AND phase!='drained')""",
                (digest, worker_id, worker_id),
            )
            if not result.rowcount:
                raise Problem(409, "install_not_failed")
            return _detail(db, digest, time.time())

    def catalog(self) -> list[Row]:
        with self.store.connection() as db:
            return [
                json.loads(row["definition"])
                for row in db.execute(
                    "SELECT definition FROM plugin_tools JOIN plugin_wheels USING(digest) WHERE published=1 ORDER BY id"
                )
            ]

    def revision(self) -> int:
        with self.store.connection() as db:
            return int(
                db.execute("""SELECT (SELECT count(*) FROM plugin_wheels WHERE published=1) +
                    COALESCE((SELECT revision FROM mcp_catalog_revision WHERE id=1),0)""").fetchone()[0]
            )

    def list(self) -> list[Row]:
        with self.store.connection() as db:
            now = time.time()
            return [
                _detail(db, r["digest"], now)
                for r in db.execute("SELECT digest FROM plugin_wheels ORDER BY rowid DESC")
            ]
