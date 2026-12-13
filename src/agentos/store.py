"""SQLite owns the workspace, the queue, and the execution receipts."""

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from .execution_log import execution_log, record
from .metering import Usage, measure

if TYPE_CHECKING:
    from .review_workflow import Plan
    from .workflow_routing import Request

Row = dict[str, Any]
VERIFICATION_CRITERIA_LIMIT = 1000
TOOL_NAMES: tuple[str, ...] = ()
RETIRED_TOOL_NAMES = ("weather", "github_readme")


@dataclass(frozen=True)
class WeatherObservation:
    receipt: int
    query: str
    result: Row
    member_reply: str = ""
    run_id: str = ""


CURRENT_AGENTS = """SELECT a.id, v.agent, a.display_name AS name,
                           v.version, v.instructions, v.tools, v.model,
                           (SELECT fallback FROM version_model_policy p WHERE p.agent=v.agent AND p.version=v.version) AS fallback_model_connection,
                           COALESCE((SELECT reasoning_enabled FROM version_reasoning_policy rp WHERE rp.agent=v.agent AND rp.version=v.version),0) AS reasoning_enabled,
                           COALESCE((SELECT reasoning_effort FROM version_reasoning_policy rp WHERE rp.agent=v.agent AND rp.version=v.version),'medium') AS reasoning_effort,
                           COALESCE((SELECT api_compatibility FROM version_reasoning_policy rp WHERE rp.agent=v.agent AND rp.version=v.version),'openai') AS api_compatibility,
                           COALESCE((SELECT limits FROM agent_harness_limits h WHERE h.agent=v.agent AND h.version=v.version),'{}') AS harness_limits,
                           (SELECT connection FROM version_model_connections m WHERE m.agent=v.agent AND m.version=v.version) AS model_connection,
                           (SELECT json_group_array(vs.release) FROM version_skills vs
                            WHERE vs.agent=v.agent AND vs.version=v.version) AS skill_ids,
                           (SELECT json_group_array(d.delegate) FROM version_delegates d
                            WHERE d.agent=v.agent AND d.version=v.version) AS delegate_ids
                    FROM agents a JOIN versions v ON v.agent=a.id
                    WHERE a.ws=? AND v.version=(SELECT MAX(version) FROM versions WHERE agent=a.id)"""


def agent_catalog_changed(db: sqlite3.Connection, workspace: str) -> None:
    db.execute(
        """INSERT INTO agent_catalog_revisions(ws,revision) VALUES (?,1)
           ON CONFLICT(ws) DO UPDATE SET revision=revision+1""",
        (workspace,),
    )


@dataclass(frozen=True)
class Settings:
    database: Path
    username: str = "owner"
    password: str = ""
    default_model: str = "glm-5.4"
    secure_cookie: bool = False
    native_harness: bool = False
    high_risk_agents: tuple[str, ...] = ()

    @classmethod
    def environment(cls) -> "Settings":
        return cls(
            Path(os.getenv("AGENTOS_DB", ".agentos/workspace.sqlite3")),
            os.getenv("AGENTOS_USER", "owner"),
            os.getenv("AGENTOS_PASSWORD", ""),
            os.getenv("AGENTOS_MODEL", "glm-5.4"),
            os.getenv("AGENTOS_HTTPS") == "1",
            os.getenv("AGENTOS_NATIVE_HARNESS") == "1",
            tuple(item.strip() for item in os.getenv("AGENTOS_HIGH_RISK_AGENTS", "").split(",")
                  if item.strip()),
        )


class Problem(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status = status
        self.code = code


def uid() -> str:
    return uuid4().hex


def mcp_execution_member(run: Row) -> str:
    scope = run.get("approval_scope")
    return str(scope["approver"] if scope else run["author"])


def approval_scope(db: sqlite3.Connection, run_id: str) -> Row | None:
    scope = db.execute(
        """SELECT a.message,a.destination,a.approver,p.repo,p.number FROM pr_approval_runs ar
           JOIN pr_actions a ON a.message=ar.action JOIN pr_tracks p ON p.id=a.track WHERE ar.run=?""",
        (run_id,),
    ).fetchone()
    return dict(scope) if scope else None


def password_hash(password: str, salt: str) -> str:
    return hashlib.scrypt(
        password.encode(), salt=bytes.fromhex(salt), n=2**15, r=8, p=1, maxmem=64 << 20
    ).hex()


def salted_password(password: str) -> str:
    salt = secrets.token_hex(16)
    return salt + ":" + password_hash(password, salt)


def migrate_submissions(db: sqlite3.Connection) -> None:
    # Rebuild the old workspace-wide UNIQUE key without changing run IDs or their receipts.
    db.execute("""CREATE TABLE new_runs(
        seq INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, task TEXT NOT NULL REFERENCES tasks,
        ws TEXT NOT NULL REFERENCES workspaces, author TEXT NOT NULL REFERENCES users,
        request_id TEXT NOT NULL, input TEXT NOT NULL, state TEXT NOT NULL, lease TEXT,
        lease_until REAL, UNIQUE(author,request_id))""")
    db.execute("""INSERT INTO new_runs
        SELECT r.seq,r.id,r.task,r.ws,t.owner,r.request_id,r.input,r.state,r.lease,r.lease_until
        FROM runs r JOIN tasks t ON t.id=r.task""")
    db.execute("DROP TABLE runs")
    db.execute("ALTER TABLE new_runs RENAME TO runs")
    db.execute("CREATE INDEX runs_ready ON runs(state,seq)")
    db.execute("CREATE INDEX runs_task ON runs(task,seq)")
    db.execute("INSERT INTO task_members(member,task) SELECT owner,id FROM tasks")


def one(db: sqlite3.Connection, sql: str, args: tuple[Any, ...] = ()) -> Row:
    row = db.execute(sql, args).fetchone()
    if row is None:
        raise Problem(404, "not_found")
    return dict(row)


def model_history(db: sqlite3.Connection, task: str, through_run: int) -> list[Row]:
    # A supplement submitted before a question belongs before that question in the
    # conversation. The answer run consumes both; unmerged runs keep their own turn.
    rows = db.execute(
        """WITH scoped AS (
               SELECT id, MAX(CASE WHEN state!='included' THEN seq END)
                          OVER (ORDER BY seq) AS turn FROM runs WHERE task=? AND seq<=?
           )
           SELECT r.turn AS run_seq, m.seq AS item_seq,
                  CASE WHEN m.role='user' THEN 0 ELSE 2 END AS phase,
                  m.role,m.text,NULL AS name,NULL AS args,NULL AS call_id,NULL AS model_turn
           FROM messages m JOIN scoped r ON m.run=r.id WHERE m.role IN ('user','assistant')
           UNION ALL
           SELECT r.turn,c.seq,1,'tool',c.result,c.name,c.args,c.call_id,c.model_turn
           FROM tool_calls c JOIN scoped r ON c.run=r.id WHERE c.status != 'superseded' AND NOT c.framework
           ORDER BY run_seq,phase,item_seq""",
        (task, through_run),
    )
    history: list[Row] = []
    for (_, role, _), group in groupby(
        rows, lambda r: (r["run_seq"], r["role"], r["model_turn"] or r["item_seq"])
    ):
        if role != "tool":
            history.extend({"role": role, "text": row["text"]} for row in group)
            continue
        # Before tool-call IDs were retained, each receipt is a separate tool exchange.
        results = [
            {
                "role": "tool",
                "id": row["call_id"] or f"receipt_{row['item_seq']}",
                "name": row["name"],
                "args": json.loads(row["args"]),
                "text": row["text"],
            }
            for row in group
        ]
        history.append(
            results[0] if len(results) == 1 else {"role": "tool_batch", "results": results}
        )
    return history


def route_state(task: Row) -> Row:
    launch = task.pop("launch_identity", None)
    if launch:
        task["workflow_launch"] = json.loads(launch)
    unassigned = task.pop("pending_selection")
    task["routing"] = bool(unassigned and task["status"] in ("queued", "running"))
    task["routing_failed"] = bool(unassigned and task["status"] == "failed")
    return task


def _verification_criteria(
    db: sqlite3.Connection, task: str, *, include_workflow: bool = True
) -> str:
    # Only workflow reviewers share a parent's criteria. Later ordinary turns on
    # the verifier thread must not inherit the completed workflow's criteria.
    row = db.execute(
        """SELECT c.criteria FROM task_verification_criteria c
           LEFT JOIN review_workflows w ON w.batch=c.origin_run
           WHERE c.task=COALESCE((
               SELECT l.parent_task FROM delegation_links l
               JOIN review_workflows r ON r.batch=l.batch WHERE l.child_task=?
           ), ?) AND (? OR w.batch IS NULL)""",
        (task, task, include_workflow),
    ).fetchone()
    return str(row[0]) if row else ""


class Store:
    def __init__(self, cfg: Settings):
        self.cfg = cfg

    @contextmanager
    def connection(self, write: bool = False) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.cfg.database, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        finally:
            db.close()

    def initialize(self) -> None:
        self.cfg.database.parent.mkdir(parents=True, exist_ok=True)
        with self.connection(write=True) as db:
            db.executescript(Path(__file__).with_name("schema.sql").read_text())
            # References from messages, events and receipts must survive rebuilding runs.
            db.execute("PRAGMA foreign_keys=OFF")
            db.execute("BEGIN IMMEDIATE")
            if "author" not in {c["name"] for c in db.execute("PRAGMA table_info(runs)")}:
                migrate_submissions(db)
            if db.execute("PRAGMA user_version").fetchone()[0] < 3:
                db.execute("""UPDATE versions SET tools=(
                    SELECT json_group_array(value) FROM json_each(versions.tools)
                    WHERE value NOT IN (?,?))
                    WHERE EXISTS(SELECT 1 FROM json_each(versions.tools) WHERE value IN (?,?))""",
                    RETIRED_TOOL_NAMES * 2)
                db.execute("""UPDATE versions SET instructions='Help the user with their request.'
                    WHERE agent='general' AND instructions=?""",
                    ("Help the user with their request. For weather ask for the city if missing, then query current conditions.",))
                db.execute("PRAGMA user_version=3")
            db.commit()
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            if "history_fraction" in {
                c["name"] for c in db.execute("PRAGMA table_info(version_model_policy)")
            }:
                db.execute("ALTER TABLE version_model_policy DROP COLUMN history_fraction")
            if "body_digest" not in {c["name"] for c in db.execute("PRAGMA table_info(pr_publication_attempts)")}:
                db.execute("ALTER TABLE pr_publication_attempts ADD COLUMN body_digest TEXT")
            if "created" not in {c["name"] for c in db.execute("PRAGMA table_info(messages)")}:
                db.execute("ALTER TABLE messages ADD COLUMN created REAL")
                db.execute("ALTER TABLE messages ADD COLUMN time_source TEXT NOT NULL DEFAULT 'sent'")
                db.execute("""UPDATE messages SET time_source='event', created=(
                    SELECT MAX(e.created) FROM run_events e WHERE e.run=messages.run AND (
                        (messages.role='user' AND e.kind='queued') OR
                        (messages.role='assistant' AND e.kind IN ('waiting','failed','completed'))
                    ))""")
                db.execute("""UPDATE messages SET time_source='publication', created=(
                    SELECT t.created FROM tasks t WHERE t.id=messages.task
                    ) WHERE created IS NULL""")
            # Stamp every writer, including a Worker already running during an upgrade.
            db.execute("""CREATE TRIGGER IF NOT EXISTS stamp_message AFTER INSERT ON messages
                WHEN NEW.created IS NULL BEGIN
                UPDATE messages SET created=ROUND((julianday('now')-2440587.5)*86400,3) WHERE seq=NEW.seq;
                END""")
            if "price_revision" not in {c["name"] for c in db.execute("PRAGMA table_info(model_calls)")}:
                db.execute("ALTER TABLE model_calls ADD COLUMN price_revision INTEGER REFERENCES model_connection_revisions(revision)")
            if "cached_input" not in {
                c["name"] for c in db.execute("PRAGMA table_info(model_calls)")
            }:
                db.execute("ALTER TABLE model_calls ADD COLUMN cached_input INTEGER")
            publication_columns = {c["name"] for c in db.execute("PRAGMA table_info(pr_publication_attempts)")}
            for column in ("dispatch_key", "binding"):
                if column not in publication_columns:
                    db.execute(f"ALTER TABLE pr_publication_attempts ADD COLUMN {column} TEXT")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_publication_step ON pr_publication_attempts(dispatch_key)")
            if "binding" not in {c["name"] for c in db.execute("PRAGMA table_info(tool_dispatch_results)")}:
                db.execute("ALTER TABLE tool_dispatch_results ADD COLUMN binding TEXT")
            if "dispatch_key" not in {c["name"] for c in db.execute("PRAGMA table_info(pending_tool_writes)")}:
                db.execute("ALTER TABLE pending_tool_writes ADD COLUMN dispatch_key TEXT")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_pending_step ON pending_tool_writes(dispatch_key)")
            columns = {c["name"] for c in db.execute("PRAGMA table_info(tool_calls)")}
            for col in ("call_id", "model_turn", "trust", "dispatch_key"):
                if col not in columns:
                    db.execute(f"ALTER TABLE tool_calls ADD COLUMN {col} TEXT")
            if "framework" not in columns:
                db.execute("ALTER TABLE tool_calls ADD COLUMN framework INTEGER NOT NULL DEFAULT 0")
            if "attempt" not in {
                c["name"] for c in db.execute("PRAGMA table_info(plugin_installs)")
            }:
                db.execute(
                    "ALTER TABLE plugin_installs ADD COLUMN attempt INTEGER NOT NULL DEFAULT 1"
                )
            if "display_name" not in {c["name"] for c in db.execute("PRAGMA table_info(agents)")}:
                db.execute("ALTER TABLE agents ADD COLUMN display_name TEXT NOT NULL DEFAULT ''")
                db.execute("""UPDATE agents SET display_name=(SELECT name FROM versions
                              WHERE agent=agents.id ORDER BY version DESC LIMIT 1)""")
            # Restore the approver on consent waits still open from an older Worker.
            db.execute("""UPDATE mcp_waits AS w SET member=a.approver
                FROM tasks t JOIN runs r ON r.task=t.id
                JOIN pr_approval_runs ar ON ar.run=r.id JOIN pr_actions a ON a.message=ar.action
                JOIN run_events e ON e.run=r.id AND e.kind='waiting'
                WHERE w.task=t.id AND w.question=t.question_id AND w.member!=a.approver
                AND json_extract(e.data,'$.question_id')=w.question""")
            if db.execute("PRAGMA user_version").fetchone()[0] < 4:
                db.execute("""INSERT OR IGNORE INTO run_model_bindings(run,stage,model)
                    SELECT r.id,CASE WHEN p.task IS NULL THEN 'agent' ELSE 'router' END,
                           CASE WHEN p.task IS NULL THEN t.model ELSE ? END
                    FROM runs r JOIN tasks t ON t.id=r.task LEFT JOIN pending_routes p ON p.task=t.id
                    WHERE r.state IN ('queued','running','awaiting_children')""", (self.cfg.default_model,))
                db.execute("PRAGMA user_version=4")
            if db.execute("SELECT 1 FROM users").fetchone():
                return
            if not self.cfg.password:
                raise RuntimeError("Set AGENTOS_PASSWORD before initializing the workspace")
            db.execute("INSERT INTO workspaces VALUES ('workspace')")
            db.execute(
                "INSERT INTO users(id,ws,username,password) VALUES ('owner','workspace',?,?)",
                (self.cfg.username, salted_password(self.cfg.password)),
            )
            db.execute("INSERT INTO routers VALUES ('main','workspace','owner')")
            db.execute(
                """INSERT INTO agents(id,ws,owner,display_name)
                   VALUES ('general','workspace','owner','General Agent')"""
            )
            db.execute(
                "INSERT INTO versions VALUES ('general',1,?,?,?, '')",
                (
                    "General Agent",
                    "Help the user with their request.",
                    json.dumps(TOOL_NAMES),
                ),
            )

    def add_member(self, username: str, password: str) -> None:
        if not username.strip() or len(username.strip()) > 180 or not 1 <= len(password) <= 1024:
            raise ValueError(
                "Use a login name of 1–180 characters and a password of 1–1024 characters."
            )
        encoded = salted_password(password)
        with self.connection(True) as db:
            inserted = db.execute(
                """INSERT INTO users(id,ws,username,password)
                   SELECT ?,ws,?,? FROM users WHERE id='owner'
                   ON CONFLICT(username) DO NOTHING""",
                (uid(), username.strip(), encoded),
            )
            if not inserted.rowcount:
                raise ValueError("That login name already exists.")

    def session_revisions(self, token_hashes: tuple[str, ...]) -> dict[str, int]:
        placeholders = ",".join("?" for _ in token_hashes)
        with self.connection() as db:
            rows = db.execute(
                f"""SELECT s.token, COALESCE((
                       SELECT MAX(e.seq) FROM effective_task_members m JOIN runs r ON r.task=m.task
                       JOIN run_events e ON e.run=r.id WHERE m.member=s.user AND r.ws=u.ws
                    ),0) + COALESCE(c.revision,0) AS revision
                    FROM sessions s JOIN users u ON u.id=s.user
                    LEFT JOIN agent_catalog_revisions c ON c.ws=u.ws
                    WHERE s.token IN ({placeholders}) AND s.expires>?""",
                (*token_hashes, time.time()),
            )
            return {r["token"]: r["revision"] for r in rows}

    def invite(self, user: Row, thread: str, username: str) -> None:
        with self.connection(True) as db:
            task = one(
                db,
                """SELECT t.id,t.owner FROM tasks t JOIN task_members m ON m.task=t.id
                   WHERE t.thread_id=? AND t.ws=? AND m.member=?""",
                (thread, user["ws"], user["id"]),
            )
            if task["owner"] != user["id"]:
                raise Problem(403, "access_denied")
            member = db.execute(
                "SELECT id FROM users WHERE username=? AND ws=?", (username, user["ws"])
            ).fetchone()
            if member is None:
                raise Problem(404, "member_not_found")
            added = db.execute(
                "INSERT INTO task_members(member,task) VALUES (?,?) ON CONFLICT DO NOTHING",
                (member["id"], task["id"]),
            )
            if added.rowcount:
                run = one(
                    db, "SELECT id FROM runs WHERE task=? ORDER BY seq DESC LIMIT 1", (task["id"],)
                )
                record(db, run["id"], "member_invited", {"username": username})

    def login(self, username: str, password: str, locale: str | None) -> tuple[str, Row]:
        with self.connection() as db:
            row = db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        salt, expected = (row["password"] if row else "00" * 16 + ":" + "00" * 64).split(":")
        if not hmac.compare_digest(password_hash(password, salt), expected) or not row:
            raise Problem(401, "invalid_login")
        token = secrets.token_urlsafe(32)
        with self.connection(True) as db:
            db.execute("DELETE FROM sessions WHERE expires<=?", (time.time(),))
            db.execute(
                "INSERT INTO sessions VALUES (?,?,?)",
                (self.digest(token), row["id"], time.time() + 7 * 86400),
            )
            if locale:
                db.execute("UPDATE users SET locale=? WHERE id=?", (locale, row["id"]))
        return token, self.identity(token)

    @staticmethod
    def digest(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def identity(self, token: str) -> Row:
        with self.connection() as db:
            row = db.execute(
                "SELECT u.id,u.ws,u.username,u.locale FROM users u JOIN sessions s ON s.user=u.id WHERE token=? AND expires>?",
                (self.digest(token), time.time()),
            ).fetchone()
            if not row:
                raise Problem(401, "login_required")
            return dict(row)

    def logout(self, token: str) -> None:
        with self.connection(True) as db:
            db.execute("DELETE FROM sessions WHERE token=?", (self.digest(token),))

    def locale(self, user: Row, locale: str) -> Row:
        with self.connection(True) as db:
            db.execute("UPDATE users SET locale=? WHERE id=?", (locale, user["id"]))
        return {**user, "locale": locale}

    def agents(self, user: Row) -> list[Row]:
        from .model_connections import resolve

        with self.connection() as db:
            rows = db.execute(
                CURRENT_AGENTS + " ORDER BY a.rowid",
                (user["ws"],),
            )
            return [
                dict(r)
                | {
                    "tools": json.loads(r["tools"]),
                    "delegate_ids": json.loads(r["delegate_ids"]),
                    "skill_ids": json.loads(r["skill_ids"]),
                    "harness_limits": json.loads(r["harness_limits"]),
                    "reasoning_enabled": bool(r["reasoning_enabled"]),
                    "effective_model": resolve(db, user["ws"], self.cfg.default_model, r["id"])["model"],
                }
                for r in rows
            ]

    @staticmethod
    def _delegate_candidates(db: sqlite3.Connection, run: Row) -> list[Row]:
        rows = db.execute(
            CURRENT_AGENTS + """ AND a.id IN (
                SELECT d.delegate FROM tasks t
                JOIN version_delegates d ON d.agent=t.agent_id AND d.version=t.version
                JOIN users u ON u.id=? AND u.ws=t.ws
                WHERE t.id=? AND t.ws=a.ws AND NOT EXISTS (
                    SELECT 1 FROM delegated_tasks child WHERE child.child_task=t.id)) ORDER BY a.id""",
            (run["ws"], run["author"], run["task"]),
        )
        return [dict(row) | {"tools": json.loads(row["tools"])} for row in rows]

    def delegate_candidates(self, run: Row) -> list[Row]:
        with self.connection() as db:
            return self._delegate_candidates(db, run)

    def rename_agent(self, user: Row, agent_id: str, name: str) -> Row:
        with self.connection(True) as db:
            current = one(db, CURRENT_AGENTS + " AND a.id=?", (user["ws"], agent_id))
            if name != current["name"]:
                db.execute("UPDATE agents SET display_name=? WHERE id=?", (name, agent_id))
                agent_catalog_changed(db, user["ws"])
            return {"id": agent_id, "name": name, "version": current["version"]}

    def save_agent(self, user: Row, data: Row, agent_id: str | None = None) -> Row:
        with self.connection(True) as db:
            current = one(db, CURRENT_AGENTS + " AND a.id=?", (user["ws"], agent_id)) if agent_id else None
            connection = data.get("model_connection")
            if current and "model_connection" not in data and current["model"] == data["model"]:
                connection = current["model_connection"]
            if connection:
                linked = db.execute("""SELECT v.model FROM model_connections c JOIN model_connection_revisions v
                    ON c.current_revision=v.revision WHERE c.id=? AND c.ws=?""", (connection,user["ws"])).fetchone()
                if linked is None:
                    raise Problem(422, "invalid_model_connection")
                data = data | {"model": linked["model"], "model_connection": connection}
            fallback = data.get("fallback_model_connection", current["fallback_model_connection"] if current else None)
            reasoning_enabled = bool(data.get("reasoning_enabled", bool(current["reasoning_enabled"]) if current else False))
            reasoning_effort = str(data.get("reasoning_effort", current["reasoning_effort"] if current else "medium"))
            api_compatibility = str(data.get("api_compatibility", current["api_compatibility"] if current else "openai"))
            if fallback and (connection == fallback or not db.execute(
                "SELECT 1 FROM model_connections WHERE id=? AND ws=?", (fallback, user["ws"])
            ).fetchone()):
                raise Problem(422, "invalid_model_connection")
            previous = json.loads(current["delegate_ids"]) if current else []
            delegates = sorted(set(data.get("delegate_ids", previous)))
            if delegates:
                eligible = {r[0] for r in db.execute("SELECT id FROM agents WHERE ws=?", (user["ws"],))}
                if agent_id in delegates or not set(delegates).issubset(eligible):
                    raise Problem(422, "invalid_delegate")
            prior_limits = json.loads(current["harness_limits"]) if current else {}
            limits = data.get("harness_limits", prior_limits)
            previous_skills = json.loads(current["skill_ids"]) if current else []
            skills = sorted(set(data.get("skill_ids", previous_skills)))
            if skills:
                chosen = db.execute("""SELECT DISTINCT name FROM skill_releases
                    WHERE ws=? AND id IN (SELECT value FROM json_each(?))""",
                    (user["ws"], json.dumps(skills))).fetchall()
                if len(chosen) != len(skills):
                    raise Problem(422, "invalid_skill_selection")
            data = data | {
                "delegate_ids": delegates,
                "skill_ids": skills,
                "reasoning_enabled": reasoning_enabled,
                "reasoning_effort": reasoning_effort,
                "api_compatibility": api_compatibility,
            }
            available = set(TOOL_NAMES)
            if user["ws"] == "workspace":
                available.update(
                    row["id"]
                    for row in db.execute(
                        "SELECT id FROM plugin_tools JOIN plugin_wheels USING(digest) WHERE published=1"
                    )
                )
            available.update(r[0] for r in db.execute("""SELECT t.id FROM mcp_tools t
                JOIN mcp_servers s ON s.id=t.server WHERE t.active AND s.ws=?""", (user["ws"],)))
            if any(tool not in available for tool in data["tools"]):
                raise Problem(422, "invalid_tool")
            if current:
                if data["name"] != current["name"]:
                    db.execute(
                        "UPDATE agents SET display_name=? WHERE id=?", (data["name"], agent_id)
                    )
                if (
                    current["instructions"] == data["instructions"]
                    and current["model"] == data["model"]
                    and limits == prior_limits
                    and current["model_connection"] == connection
                    and current["fallback_model_connection"] == fallback
                    and bool(current["reasoning_enabled"]) == reasoning_enabled
                    and current["reasoning_effort"] == reasoning_effort
                    and current["api_compatibility"] == api_compatibility
                    and set(json.loads(current["tools"])) == set(data["tools"])
                    and set(previous_skills) == set(skills)
                    and set(previous) == set(delegates)
                ):
                    if data["name"] != current["name"]:
                        agent_catalog_changed(db, user["ws"])
                    return {
                        **data,
                        "id": agent_id,
                        "version": current["version"],
                        "tools": json.loads(current["tools"]),
                    }
                version = current["version"] + 1
            else:
                agent_id = uid()
                version = 1
                db.execute(
                    "INSERT INTO agents(id,ws,owner,display_name) VALUES (?,?,?,?)",
                    (agent_id, user["ws"], user["id"], data["name"]),
                )
            agent_catalog_changed(db, user["ws"])
            db.execute(
                "INSERT INTO versions VALUES (?,?,?,?,?,?)",
                (
                    agent_id,
                    version,
                    data["name"],
                    data["instructions"],
                    json.dumps(data["tools"]),
                    data["model"],
                ),
            )
            db.execute(
                "INSERT INTO version_model_policy(agent,version,fallback) VALUES (?,?,?)",
                (agent_id, version, fallback),
            )
            db.execute(
                "INSERT INTO version_reasoning_policy VALUES (?,?,?,?,?)",
                (agent_id, version, int(reasoning_enabled), reasoning_effort, api_compatibility),
            )
            if limits:
                db.execute("INSERT INTO agent_harness_limits VALUES (?,?,?)", (agent_id, version, json.dumps(limits)))
            if connection:
                db.execute("INSERT INTO version_model_connections VALUES (?,?,?)", (agent_id,version,connection))
            db.executemany("INSERT INTO version_skills VALUES (?,?,?)",
                           ((agent_id, version, release) for release in skills))
            db.executemany(
                "INSERT INTO version_delegates(agent,version,delegate) VALUES (?,?,?)",
                ((agent_id, version, target) for target in delegates),
            )
        return {**data, "id": agent_id, "version": version}

    def enqueue(
        self,
        user: Row,
        text: str,
        request_id: str,
        agent: str | None = None,
        thread: str | None = None,
        question: str | None = None,
        *,
        transaction: sqlite3.Connection | None = None,
        consent: bool = False,
        reasoning_effort: str | None = None,
        review_plan: "Plan | None" = None,
        verification_criteria: str = "",
        workflow: "Request | None" = None,
    ) -> Row:
        from . import review_workflow
        from .model_connections import bind, resolve

        if not isinstance(verification_criteria, str):
            raise Problem(422, "invalid_verification_criteria")
        verification_criteria = verification_criteria.strip()
        if len(verification_criteria) > VERIFICATION_CRITERIA_LIMIT:
            raise Problem(422, "invalid_verification_criteria")
        with (nullcontext(transaction) if transaction is not None else self.connection(True)) as db:
            old = db.execute(
                """SELECT t.*,r.input,r.id AS submitted_run,c.criteria AS submitted_criteria,
                          m.member AS access,w.identity AS launch_identity,w.original
                   FROM runs r JOIN tasks t ON t.id=r.task
                   LEFT JOIN effective_task_members m ON m.task=t.id AND m.member=r.author
                   LEFT JOIN workflow_launch_history w ON w.run=r.id
                   LEFT JOIN task_verification_criteria c ON c.origin_run=r.id
                   WHERE r.ws=? AND r.author=? AND r.request_id=?""",
                (user["ws"], user["id"], request_id),
            ).fetchone()
            if old:
                previous = dict(old)
                if not previous.pop("access"):
                    raise Problem(404, "not_found")
                previous.pop("submitted_run")
                previous.pop("submitted_criteria")
                original = previous.pop("original")
                identity = previous.pop("launch_identity")
                if identity or workflow:
                    # A lost response must remain recoverable even after the catalog changes.
                    if (not identity or not workflow or original != text or agent or thread
                            or (old["submitted_criteria"] or "") != verification_criteria
                            or reasoning_effort
                            or not workflow.matches(json.loads(identity))):
                        raise Problem(409, "request_conflict")
                    previous.pop("input")
                    previous["workflow_launch"] = json.loads(identity)
                    return previous
                if (
                    old["input"] != text
                    or (old["submitted_criteria"] or "") != verification_criteria
                    or review_workflow.snapshot(db, old["submitted_run"]) != review_plan
                    or (thread and thread != old["thread_id"])
                    or (agent and agent != old["agent_id"])
                ):
                    raise Problem(409, "request_conflict")
                return previous
            submitted = text
            launch = assignment = None
            if workflow:
                if agent or thread or review_plan:
                    raise Problem(422, "workflow_conflict")
                if reasoning_effort:
                    raise Problem(422, "workflow_unsupported_options")
                launch, assignment, text = workflow.resolve(db, user["ws"])
                agent = assignment.agent_id
            batch_question = None
            resumes_synthesis = False
            mode = "resumed" if thread else "explicit"
            options: list[Row] = []
            run = uid()
            if not thread and review_plan is None and not workflow:
                from .pr_actions import routing_target
                target = routing_target(text)
                if target:
                    parts = target.rstrip("/").split("/")
                    existing = db.execute("""SELECT t.thread_id FROM pr_tracks p JOIN tasks t ON t.id=p.task
                        JOIN effective_task_members m ON m.task=t.id WHERE p.ws=? AND p.router='main'
                        AND p.repo=? AND p.number=? AND m.member=? AND (? IS NULL OR t.agent_id=?)""",
                        (user["ws"],"/".join(parts[3:5]).lower(),parts[-1],user["id"],agent,agent)).fetchone()
                    if existing:
                        thread = existing["thread_id"]
            if thread:
                task = one(
                    db,
                    """SELECT t.*,p.candidates,EXISTS(
                           SELECT 1 FROM delegated_tasks d WHERE d.child_task=t.id AND d.outcome_run IS NOT NULL
                       ) AS assignment_closed FROM tasks t JOIN effective_task_members m ON m.task=t.id
                       LEFT JOIN pending_routes p ON p.task=t.id
                       WHERE t.thread_id=? AND t.ws=? AND m.member=?""",
                    (thread, user["ws"], user["id"]),
                )
                if task.pop("assignment_closed"):
                    raise Problem(409, "child_completed")
                if verification_criteria:
                    raise Problem(409, "request_conflict")
                pending = task.pop("candidates")
                if pending is not None:
                    mode = "automatic"
                    options = json.loads(pending)
                if question:
                    wait = db.execute("SELECT member FROM mcp_waits WHERE question=?", (question,)).fetchone()
                    if wait and (not consent or wait["member"] != user["id"]):
                        raise Problem(403, "personal_authorization_required")
                if question != task["question_id"]:
                    raise Problem(409, "stale_question")
                if question:
                    batch_question = db.execute(
                        "SELECT batch FROM delegation_questions WHERE question_id=? AND reply_run IS NULL",
                        (question,),
                    ).fetchone()
                    if batch_question is None:
                        from .delegation import synthesis_question

                        batch_question = synthesis_question(db, task["id"], question)
                        resumes_synthesis = batch_question is not None
                if question is not None and not batch_question:
                    # Inputs already queued when we asked are context for this answer,
                    # not separate turns that can consume or repeat the question.
                    included = db.execute(
                        "UPDATE runs SET state='included' WHERE task=? AND state='queued' RETURNING id",
                        (task["id"],),
                    ).fetchall()
                    for item in included:
                        record(
                            db, item["id"], "included", {"answer_run": run, "question_id": question}
                        )
                if task["status"] not in ("running", "awaiting_children"):
                    task["status"] = "queued"
                task["question_id"] = None
                db.execute(
                    "UPDATE tasks SET question_id=NULL,status=? WHERE id=?",
                    (task["status"], task["id"]),
                )
            else:
                if agent is None:
                    available = [
                        dict(row)
                        for row in db.execute(
                            CURRENT_AGENTS,
                            (user["ws"],),
                        )
                    ]
                    mention = re.search(r"(?<![\w@])@", text)
                    if mention:
                        tail = text[mention.end() :]
                        matches = [
                            a
                            for a in available
                            if re.match(
                                re.escape(a["name"]) + r"(?=$|[\s,:，：。！？!?])",
                                tail,
                                re.IGNORECASE,
                            )
                        ]
                        if not matches:
                            raise Problem(422, "unknown_mention")
                        longest = max(len(a["name"]) for a in matches)
                        matches = [a for a in matches if len(a["name"]) == longest]
                        if len(matches) != 1:
                            raise Problem(409, "ambiguous_agent")
                        agent = matches[0]["id"]
                    elif len(available) == 1:
                        mode = "sole_candidate"
                        agent = available[0]["id"]
                    else:
                        mode = "automatic"
                        options = available
                        agent = "general"
                av = one(
                    db,
                    """SELECT a.id,v.version,v.model FROM agents a JOIN versions v ON a.id=v.agent
                       WHERE a.ws=? AND a.id=? ORDER BY v.version DESC LIMIT 1""",
                    (user["ws"], agent),
                )
                task_id = uid()
                db.execute(
                    "INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?,?,?,NULL,?)",
                    (
                        task_id,
                        uid(),
                        "main",
                        user["ws"],
                        user["id"],
                        av["id"],
                        av["version"],
                        resolve(db,user["ws"],self.cfg.default_model,av["id"])["model"],
                        text[:90],
                        "queued",
                        time.time(),
                    ),
                )
                task = one(db, "SELECT * FROM tasks WHERE id=?", (task_id,))
                db.execute(
                    "INSERT INTO task_members(member,task) VALUES (?,?)", (user["id"], task_id)
                )
            db.execute(
                "INSERT INTO runs(id,task,ws,author,request_id,input,state) VALUES (?,?,?,?,?,?,'queued')",
                (run, task["id"], user["ws"], user["id"], request_id, text),
            )
            # Later turns supersede private recovery data, never the active Worker's input.
            db.execute(
                """UPDATE run_harness_policy SET candidate=NULL WHERE candidate IS NOT NULL
                   AND run IN (SELECT id FROM runs WHERE task=? AND state='completed')""",
                (task["id"],),
            )
            if verification_criteria:
                db.execute(
                    "INSERT INTO task_verification_criteria(task,origin_run,criteria) VALUES (?,?,?)",
                    (task["id"], run, verification_criteria),
                )
            if reasoning_effort:
                db.execute(
                    "INSERT INTO run_reasoning_overrides(run,reasoning_effort) VALUES (?,?)",
                    (run, reasoning_effort),
                )
            db.execute(
                "INSERT INTO messages(task,run,role,text) VALUES (?,?,'user',?)",
                (task["id"], run, text),
            )
            if question:
                db.execute("""INSERT OR IGNORE INTO pr_approval_runs SELECT ?,scope.action
                    FROM run_events event JOIN pr_approval_runs scope ON scope.run=event.run
                    WHERE event.kind='waiting' AND json_extract(event.data,'$.question_id')=?""",(run,question))
            stage = "router" if options else "agent"
            setting = resolve(db, user["ws"], self.cfg.default_model, None if options else task["agent_id"])
            bind(db, run, stage, setting)
            if options and not thread:
                db.execute(
                    "INSERT INTO pending_routes VALUES (?,?,?)",
                    (run, task["id"], json.dumps(options)),
                )
            event: Row = {"mode": mode}
            if launch:
                task["workflow_launch"] = launch
                db.execute(
                    """INSERT INTO workflow_launches(task,run,definition,revision,method,original)
                       VALUES (?,?,?,?,?,?)""",
                    (task["id"], run, launch["id"], launch["revision"], launch["method"], submitted),
                )
                event.update(mode="workflow", workflow_launch=launch)
            if options:
                event["candidates"] = [a["name"] for a in options]
            else:
                name = one(db, "SELECT display_name FROM agents WHERE id=?", (task["agent_id"],))
                event.update(
                    agent=name["display_name"], agent_id=task["agent_id"], version=task["version"]
                )
            if question is not None:
                event["question_id"] = question
            if resumes_synthesis and batch_question:
                event.update(mode="synthesis", dispatch_run=batch_question["batch"])
            record(db, run, "queued", event)
            if review_plan is not None:
                review_workflow.dispatch(db, task, run, text, review_plan, self.cfg.default_model)
            elif assignment and assignment.start:
                assignment.start(db, task, run, text, self.cfg.default_model)
            if self.cfg.native_harness and (review_plan or (assignment and assignment.start)):
                # Direct workflow dispatch has no Worker claim to pin its batch budget.
                db.execute(
                    "INSERT INTO run_harness_policy(run,enabled,sources) VALUES (?,1,'[]')",
                    (run,),
                )
            if batch_question:
                from .delegation import publish_batch_question

                batch = batch_question["batch"]
                db.execute("UPDATE delegation_questions SET reply_run=? WHERE question_id=?", (run, question))
                if resumes_synthesis:
                    db.execute("UPDATE delegation_batches SET synthesis_run=? WHERE dispatch_run=?", (run, batch))
                    return task
                db.execute("UPDATE runs SET state='included' WHERE id=?", (run,))
                record(db, run, "included", {"dispatch_run": batch})
                db.execute("""UPDATE tasks SET status=(SELECT CASE WHEN synthesis_run IS NULL
                               THEN 'awaiting_children' ELSE 'queued' END FROM delegation_batches
                               WHERE dispatch_run=?) WHERE id=?""", (batch, task["id"]))
                publish_batch_question(db, batch)
                return one(db, "SELECT * FROM tasks WHERE id=?", (task["id"],))
            return task

    def claim(self, worker: tuple[str, str] | None = None) -> Row | None:
        from .rollouts import can_claim

        while True:
            with self.connection(True) as db:
                now = time.time()
                if not can_claim(db, worker, now):
                    return None
                row = db.execute(
                    """SELECT r.*,t.thread_id,t.model,t.owner,t.agent_id,t.version,v.instructions,v.tools,
                           COALESCE((SELECT limits FROM agent_harness_limits h WHERE h.agent=v.agent
                                    AND h.version=v.version),'{}') AS harness_limits,
                           (SELECT locale FROM users WHERE id=r.author) AS locale
                    FROM runs r JOIN tasks t ON r.task=t.id JOIN versions v ON v.agent=t.agent_id AND v.version=t.version
                    WHERE (r.state='queued' OR (r.state='running' AND r.lease_until<?))
                    AND t.question_id IS NULL
                    AND NOT EXISTS (
                       SELECT 1 FROM delegated_tasks d JOIN context_batches b ON b.batch=d.batch
                       WHERE d.child_task=r.task AND b.child_limit <= (
                          SELECT COUNT(*) FROM delegated_tasks sibling JOIN runs active ON active.task=sibling.child_task
                          WHERE sibling.batch=d.batch AND active.id!=r.id
                            AND active.state='running' AND active.lease_until>?))
                    AND NOT EXISTS (
                        SELECT 1 FROM delegation_batches b LEFT JOIN runs s ON s.id=b.synthesis_run
                        WHERE b.parent_task=r.task AND (s.id IS NULL OR
                            (s.id!=r.id AND s.state IN ('queued','running'))))
                    AND (EXISTS(SELECT 1 FROM delegation_batches WHERE synthesis_run=r.id)
                        OR NOT EXISTS(SELECT 1 FROM runs prior WHERE prior.task=r.task
                            AND prior.seq<r.seq AND prior.state IN ('queued','running')))
                    ORDER BY r.seq LIMIT 1""",
                    (now, now),
                ).fetchone()
                if row is None:
                    return None
                if row["state"] == "running":
                    starts = db.execute(
                        "SELECT COUNT(*) FROM run_events WHERE run=? AND kind='started'",
                        (row["id"],),
                    ).fetchone()[0]
                    if starts >= 3:
                        db.execute(
                            "UPDATE runs SET state='failed',lease=NULL,lease_until=NULL WHERE id=?",
                            (row["id"],),
                        )
                        self._publish_outcome(db, dict(row), "failed", "run_attempts_exhausted")
                        continue
                return self._start(db, row, now)

    def _start(self, db: sqlite3.Connection, row: sqlite3.Row, now: float) -> Row:
        from .delegation import accepted_results, repository_history
        from .model_connections import binding

        record(db, row["id"], "started", {"reclaimed": row["state"] == "running"})
        lease = uid()
        db.execute(
            "UPDATE runs SET state='running',lease=?,lease_until=? WHERE id=?",
            (lease, now + 120, row["id"]),
        )
        db.execute("UPDATE tasks SET status='running' WHERE id=?", (row["task"],))
        pending_route = db.execute(
            """SELECT p.candidates,original.input FROM pending_routes p
               JOIN runs original ON original.id=p.run WHERE p.task=?""",
            (row["task"],),
        ).fetchone()
        # A committed mismatch retires the interrupt, including for pre-upgrade failures.
        # The checkpoint itself still holds the thread's files and conversation history.
        checkpoint = db.execute(
            """SELECT c.checkpoint_ref,c.input_seq,
                      CASE WHEN event.kind='failed' THEN NULL ELSE c.interrupt_id END AS interrupt_id,
                      json_extract(event.data, '$.question_id') AS question_id
               FROM thread_checkpoints c LEFT JOIN run_events event
                 ON c.interrupt_id IS NOT NULL AND event.seq=(
                     SELECT e.seq FROM run_events e JOIN runs r ON r.id=e.run
                     WHERE r.task=c.task AND (e.kind IN ('waiting','delegated') OR
                         (e.kind='failed' AND json_extract(e.data,'$.error')='checkpoint_answer_missing'))
                     ORDER BY e.seq DESC LIMIT 1)
               WHERE c.task=?""",
            (row["task"],),
        ).fetchone()
        # Supplements queued during execution belong to a later run, even if their
        # message sequence precedes the assistant's published answer.
        queued = db.execute(
            """SELECT json_extract(data, '$.questions'),json_extract(data, '$.synthesis_retry'),
                      json_extract(data, '$.verification_origin'),json_extract(data, '$.stage')
               FROM run_events WHERE run=? AND kind='queued'""", (row["id"],),
        ).fetchone()
        retry = queued[1] if queued else None
        origin = queued[2] if queued else None
        synthesis = db.execute(
            """SELECT r.id,r.seq FROM delegation_batches b JOIN runs r ON r.id=b.dispatch_run
               WHERE b.synthesis_run=?""", (retry or origin or row["id"],),
        ).fetchone()
        # Earlier queued supplements can precede the synthetic run in the queue.
        # They remain ordinary turns and must not move the synthesis input cursor.
        through = synthesis["seq"] if synthesis else row["seq"]
        inputs = db.execute(
            """SELECT m.seq,m.text,
                      (SELECT json_extract(e.data,'$.question_id') FROM run_events e
                       WHERE e.run=r.id AND e.kind='queued' ORDER BY e.seq LIMIT 1) AS question_id
               FROM runs r JOIN messages m ON m.run=r.id
               WHERE r.task=? AND r.seq<=? AND m.role='user' AND m.seq>?
               AND NOT EXISTS(SELECT 1 FROM delegation_questions q WHERE q.reply_run=r.id) ORDER BY m.seq""",
            (row["task"], through, checkpoint["input_seq"] if checkpoint else 0),
        )
        clarifications = db.execute(
            """SELECT q.interrupt_id,q.prompt,r.input AS answer FROM delegation_questions q
               JOIN runs r ON r.id=q.reply_run WHERE q.batch=? ORDER BY q.position""",
            (synthesis["id"],),
        ).fetchall() if synthesis else []
        history = model_history(db, row["task"], through)
        # Only replies accepted for this batch extend its authority. A queued
        # supplement belongs to a later turn even if it arrived before the answer.
        repositories = (
            history + [{"role": "user", "text": q["answer"]} for q in clarifications]
            if synthesis else repository_history(db, row["task"], through)
        )
        run = dict(row) | binding(db, row["id"], "router" if pending_route else "agent") | {
            "harness_limits": json.loads(row["harness_limits"]),
            "delegated_assignment": history[0]["text"] if synthesis is None and repositories is not None else None,
            "forwarded_questions": json.loads(queued[0]) if queued and queued[0] else [],
            "synthesis_retry": retry,
            "dispatch_answers": {q["interrupt_id"]: q["answer"] for q in clarifications},
            "dispatch_clarifications": [{"prompt": q["prompt"], "answer": q["answer"]} for q in clarifications],
            "checkpoint_ref": json.loads(checkpoint["checkpoint_ref"]) if checkpoint else None,
            "interrupt_id": checkpoint["interrupt_id"] if checkpoint else None,
            "checkpoint_question_id": checkpoint["question_id"] if checkpoint else None,
            "checkpoint_input_seq": checkpoint["input_seq"] if checkpoint else None,
            "engine_inputs": [dict(m) for m in inputs],
            "candidates": json.loads(pending_route["candidates"]) if pending_route else [],
            "route_prompt": pending_route["input"] if pending_route else None,
            "approval_scope": approval_scope(db, row["id"]),
            "declined_mcp_server": (decline[0] if (decline := db.execute("""SELECT server FROM mcp_waits
                WHERE question=? AND member=? AND task=? AND ?='Connection declined'""",
                (checkpoint["question_id"] if checkpoint else None,row["author"],row["task"],row["input"])).fetchone()) else None),
            "lease": lease,
            "tools": json.loads(row["tools"]),
            "history": history,
            "isolated_synthesis": bool(synthesis and db.execute("SELECT 1 FROM context_batches WHERE batch=?", (synthesis["id"],)).fetchone()),
            "delegation_results": accepted_results(db, synthesis["id"]) if synthesis else None,
            "dispatch_receipts": [
                {"name": r["name"], "result": json.loads(r["result"])}
                for r in db.execute(
                    """SELECT c.name,c.result FROM tool_calls c JOIN runs r ON r.id=c.run
                       WHERE r.task=? AND c.status='completed' AND NOT c.framework AND
                          (c.run=? OR EXISTS(SELECT 1 FROM run_events e WHERE e.run=c.run AND e.kind='queued'
                              AND json_extract(e.data,'$.dispatch_run')=?))
                       ORDER BY c.seq""", (row["task"], synthesis["id"], synthesis["id"]),
                )
            ] if synthesis else [],
            "repository_history": repositories,
        }
        from . import review_workflow
        from .batch_budget import attach
        from .harness_policy import pin

        if origin:
            run.update(verification_origin=origin, verification_stage=queued[3])
        attach(db, run)
        pin(db, self.cfg, run)
        review_workflow.attach(db, run)
        run["verification_criteria"] = _verification_criteria(
            db, run["task"], include_workflow=bool(run.get("review_stage"))
        )
        return run

    def bind_route(self, run: Row, agent: Row) -> bool:
        from .model_connections import bind, binding, resolve

        with self.connection(True) as db:
            if not self._holds_lease(db, run):
                return False
            setting = resolve(db, run["ws"], self.cfg.default_model, agent["id"])
            for waiting in db.execute("""SELECT r.id FROM runs r WHERE r.task=? AND r.state IN ('running','queued')
                AND NOT EXISTS(SELECT 1 FROM run_model_bindings b WHERE b.run=r.id AND b.stage='agent')""",(run["task"],)):
                bind(db, waiting["id"], "agent", setting, agent["id"], agent["version"])
            limits = db.execute(
                "SELECT limits FROM agent_harness_limits WHERE agent=? AND version=?",
                (agent["id"], agent["version"]),
            ).fetchone()
            run.update(binding(db, run["id"], "agent"), agent_id=agent["id"], version=agent["version"],
                       harness_limits=json.loads(limits["limits"]) if limits else {})
            from .harness_policy import designate

            designate(db, self.cfg, run)
            db.execute(
                "UPDATE tasks SET agent_id=?,version=?,model=? WHERE id=?",
                (
                    agent["id"],
                    agent["version"],
                    setting["model"],
                    run["task"],
                ),
            )
            record(
                db,
                run["id"],
                "assigned",
                {
                    "agent_id": agent["id"],
                    "agent": one(db, "SELECT display_name FROM agents WHERE id=?", (agent["id"],))[
                        "display_name"
                    ],
                    "version": agent["version"],
                    "tools": json.loads(agent["tools"]),
                },
            )
            db.execute("DELETE FROM pending_routes WHERE task=?", (run["task"],))
            return True

    @staticmethod
    def _holds_lease(db: sqlite3.Connection, run: Row) -> bool:
        return (
            db.execute(
                "SELECT 1 FROM runs WHERE id=? AND state='running' AND lease=? AND lease_until>?",
                (run["id"], run["lease"], time.time()),
            ).fetchone()
            is not None
        )

    def renew(self, run: Row) -> bool:
        with self.connection(True) as db:
            now = time.time()
            return (
                db.execute(
                    "UPDATE runs SET lease_until=? WHERE id=? AND lease=? AND state='running' AND lease_until>?",
                    (now + 120, run["id"], run["lease"], now),
                ).rowcount
                == 1
            )

    @staticmethod
    def _save_checkpoint(
        db: sqlite3.Connection, run: Row, ref: Row, input_seq: int | None, interrupt_id: str | None,
    ) -> None:
        if input_seq is None:
            inputs = run["engine_inputs"]
            input_seq = inputs[-1]["seq"] if inputs else run["checkpoint_input_seq"]
        db.execute(
            """INSERT INTO thread_checkpoints(task,checkpoint_ref,interrupt_id,input_seq)
               VALUES (?,?,?,?) ON CONFLICT(task) DO UPDATE SET
               checkpoint_ref=excluded.checkpoint_ref,interrupt_id=excluded.interrupt_id,
               input_seq=excluded.input_seq""",
            (run["task"], json.dumps(ref), interrupt_id, input_seq),
        )

    def delegate(
        self, run: Row, assignments: list[Row], *, checkpoint_ref: Row, interrupt_id: str,
        checkpoint_input_seq: int | None = None, questions: list[Row] | None = None, isolated: bool = False,
    ) -> bool:
        from .delegation import create_children, publish_batch_question

        with self.connection(True) as db:
            if not self._holds_lease(db, run):
                return False
            if run.get("delegation_results") is not None:
                raise Problem(422, "invalid_delegation")
            candidates = self._delegate_candidates(db, run)
            if isolated:
                if run.get("delegated_assignment") or run.get("approval_scope"):
                    raise Problem(403, "invalid_delegation")
                candidates = [{"id": run["agent_id"], "version": run["version"], "tools": run["tools"],
                               "name": one(db, "SELECT display_name FROM agents WHERE id=?", (run["agent_id"],))["display_name"]}]
            create_children(db, run, assignments, candidates, self.cfg.default_model, isolated=isolated)
            self._save_checkpoint(db, run, checkpoint_ref, checkpoint_input_seq, interrupt_id)
            db.execute("UPDATE runs SET state='awaiting_children',lease=NULL,lease_until=NULL WHERE id=?",
                       (run["id"],))
            db.execute("UPDATE tasks SET status='awaiting_children',question_id=NULL WHERE id=?",
                       (run["task"],))
            if questions:
                db.executemany(
                    """INSERT INTO delegation_questions(question_id,batch,interrupt_id,position,prompt,options)
                       VALUES (?,?,?,?,?,?)""",
                    [(uid(), run["id"], q["id"], i, q["text"], json.dumps(q["options"]))
                     for i, q in enumerate(questions)],
                )
                publish_batch_question(db, run["id"])
            return True

    def can_deliver(self, db: sqlite3.Connection, run: Row) -> bool:
        """Check retained observations and membership under the publication write lock."""
        from .evidence_access import evidence_available

        member = db.execute(
            "SELECT 1 FROM effective_task_members WHERE task=? AND member=?",
            (run["task"], run["author"]),
        ).fetchone()
        return member is not None and evidence_available(self, run)

    def finish(
        self,
        run: Row,
        state: str,
        text: str,
        *,
        checkpoint_ref: Row | None = None,
        checkpoint_input_seq: int | None = None,
        interrupt_id: str | None = None,
        question_options: list[str] | None = None,
        partial_text: str | None = None,
        collect_results: bool = False,
        auth_server: str | None = None,
        readme_origin: tuple[str, str] | None = None,
    ) -> None:
        with self.connection(True) as db:
            if state == "completed" and run.get("verification_origin"):
                from .verification_retry import can_publish

                if not can_publish(self, db, run):
                    state, text, checkpoint_ref = "failed", "source_unavailable", None
            elif state == "completed" and run.get("native_harness") and not self.can_deliver(db, run):
                state, text, checkpoint_ref = "failed", "source_unavailable", None
            changed = db.execute(
                "UPDATE runs SET state=?,lease=NULL,lease_until=NULL WHERE id=? AND lease=? AND state='running' AND lease_until>?",
                (state, run["id"], run["lease"], time.time()),
            ).rowcount
            if not changed:
                return
            if checkpoint_ref is not None:
                self._save_checkpoint(db, run, checkpoint_ref, checkpoint_input_seq, interrupt_id)
            limit_detail = None
            if state == "failed":
                if run.get("native_harness") and not run.get("verification_origin"):
                    from .evidence_harness import failure_limit

                    limit_detail = failure_limit(db, run, text)
                if text == "source_unavailable":
                    partial_text = None
                elif collect_results or limit_detail:
                    from .delegation_evidence import partial_outcome

                    partial_text = partial_outcome(self, db, run, partial_text, limit_detail)
            if partial_text is not None:
                db.execute(
                    "INSERT INTO messages(task,run,role,text) VALUES (?,?,'assistant',?)",
                    (run["task"], run["id"], partial_text),
                )
            self._publish_outcome(db, run, state, text, question_options, readme_origin, limit_detail)
            if auth_server and state == "waiting":
                db.execute("""INSERT INTO mcp_waits SELECT question_id,id,?,? FROM tasks WHERE id=?""",
                           (auth_server, mcp_execution_member(run), run["task"]))

    @staticmethod
    def _publish_outcome(
        db: sqlite3.Connection, run: Row, state: str, text: str,
        question_options: list[str] | None = None,
        readme_origin: tuple[str, str] | None = None,
        limit_detail: Row | None = None,
    ) -> None:
        from .delegation import child_finished

        # Only an explicitly recoverable latest result may retain the frozen inputs.
        db.execute(
            """UPDATE run_harness_policy SET candidate=CASE
                 WHEN ?='completed' AND json_type(candidate,'$._retry')='object'
                   AND NOT EXISTS (SELECT 1 FROM runs WHERE task=? AND seq>?)
                   AND NOT EXISTS (SELECT 1 FROM delegated_tasks WHERE child_task=?)
                 THEN json_remove(candidate,'$._resume') END
               WHERE run=?""",
            (state, run["task"], run["seq"], run["task"], run["id"]),
        )
        event: Row = {"error": text} if state == "failed" else {}
        if state == "failed":
            if limit_detail:
                event["limit_detail"] = limit_detail
            # A failed synthesis can keep the parent's saved files and context;
            # its completed batch no longer owns a pending graph interrupt.
            db.execute(
                """UPDATE thread_checkpoints SET interrupt_id=NULL WHERE task=?
                   AND EXISTS(SELECT 1 FROM delegation_batches WHERE synthesis_run=?)""",
                (run["task"], run["id"]),
            )
        if state == "waiting":
            event["question_id"] = uid()
            if question_options:
                event["question_options"] = question_options
            if readme_origin:
                event["readme_request"], event["repository"] = readme_origin
        record(db, run["id"], state, event)
        db.execute(
            "INSERT INTO messages(task,run,role,text) VALUES (?,?,'assistant',?)",
            (run["task"], run["id"], text),
        )
        pending = db.execute(
            "SELECT 1 FROM runs WHERE task=? AND state='queued'", (run["task"],)
        ).fetchone()
        db.execute(
            "UPDATE tasks SET status=?,question_id=? WHERE id=?",
            (
                "queued" if pending and state != "waiting" else state,
                event.get("question_id"),
                run["task"],
            ),
        )
        if not pending and state in ("completed", "failed"):
            child_finished(db, run)

    def assignment_evidence(self, run: Row) -> list[Row]:
        from .delegation import assignment_evidence

        with self.connection() as db:
            return assignment_evidence(db, run["task"], run["seq"])

    def save_delegated_readme_finding(self, run: Row, receipt: int, finding: str) -> bool:
        with self.connection(True) as db:
            if not self._holds_lease(db, run):
                return False
            db.execute("INSERT INTO delegated_readme_findings VALUES (?,?)", (receipt, finding))
            return True

    def trace(self, run: Row, kind: str, data: Row) -> None:
        with self.connection(True) as db:
            if kind == "model_request" and data.get("request_id") and db.execute(
                """SELECT 1 FROM run_events WHERE run=? AND kind='model_request'
                   AND json_extract(data,'$.request_id')=?""", (run["id"], data["request_id"]),
            ).fetchone():
                return
            if kind == "model_request" and run.get("connection_id"):
                data = data | {"connection_id": run["connection_id"], "connection_name": run["connection_name"]}
            record(db, run["id"], kind, data)

    def readme_question(self, run: Row, question_id: str) -> Row | None:
        """Resolve a source clarification using the public question and original run."""
        with self.connection() as db:
            row = db.execute(
                """SELECT original.id,original.input,json_extract(w.data,'$.repository') AS repo
                   FROM runs r JOIN run_events w ON w.run=r.id AND w.kind='waiting'
                   JOIN runs original ON original.id=json_extract(w.data,'$.readme_request')
                   WHERE r.task=? AND original.task=r.task AND json_extract(w.data,'$.question_id')=?""",
                (run["task"], question_id),
            ).fetchone()
            return dict(row) if row is not None else None

    def record_readme_source(self, run: Row, decision: Row) -> bool:
        with self.connection(True) as db:
            if not self._holds_lease(db, run):
                return False
            record(db, run["id"], "readme_source", decision)
            return True

    def model_call(
        self,
        run: Row,
        call_id: str,
        model: str,
        inp: int | None,
        out: int | None,
        cached_input: int | None = None,
        decision: Row | None = None,
    ) -> None:
        with self.connection(True) as db:
            cursor = db.execute(
                "INSERT OR IGNORE INTO model_calls(id,run,model,input,output,cached_input,price_revision) VALUES (?,?,?,?,?,?,?)",
                (call_id, run["id"], model, inp, out, cached_input, run.get("revision")),
            )

            if cursor.rowcount:
                record(
                    db,
                    run["id"],
                    "model_response",
                    {
                        "model": model,
                        "call_id": call_id,
                        **({"connection_id": run["connection_id"], "connection_name": run["connection_name"]}
                           if run.get("connection_id") else {}),
                        "input": inp,
                        "output": out,
                        **(decision or {}),
                    },
                )

    def followup_results(self, run: Row, since_seq: int) -> tuple[set[str], list[WeatherObservation]]:
        with self.connection() as db:
            rows = db.execute(
                """SELECT c.seq,c.run,c.name,json_extract(c.args, '$.city') AS city,
                          CASE WHEN EXISTS(SELECT 1 FROM run_events e WHERE e.run=r.id AND e.kind='queued'
                               AND json_extract(e.data,'$.question_id') IS NOT NULL) THEN r.input ELSE '' END AS member_reply,
                          CASE WHEN c.name='weather' THEN c.result END AS weather
                   FROM tool_calls c JOIN runs r ON r.id=c.run
                   WHERE r.task=? AND r.seq BETWEEN ? AND ? AND c.status='completed'
                   AND NOT c.framework ORDER BY c.seq""",
                (run["task"], since_seq, run["seq"]),
            ).fetchall()
        return {row["name"] for row in rows}, [
            WeatherObservation(row["seq"], row["city"], json.loads(row["weather"]), row["member_reply"], row["run"])
            for row in rows if row["weather"] is not None
        ]

    def weather_observations(self, run_id: str) -> list[WeatherObservation]:
        with self.connection() as db:
            rows = db.execute(
                """SELECT seq, json_extract(args, '$.city'), result FROM tool_calls
                   WHERE run=? AND name='weather' AND status='completed'
                   AND json_type(result, '$.current')='object' ORDER BY seq DESC""",
                (run_id,),
            )
            return [WeatherObservation(seq, city, json.loads(result)) for seq, city, result in rows]

    def saved_tool_result(
        self, run: Row, call_id: str, path: str, lines: int, *, model_turn: str | None = None
    ) -> None:
        with self.connection(True) as db:
            if not self._holds_lease(db, run):
                return
            source = db.execute(
                """SELECT seq,name,model_turn FROM tool_calls WHERE run=? AND call_id=?
                   AND (? IS NULL OR model_turn=?) ORDER BY seq DESC LIMIT 1""",
                (run["id"], call_id, model_turn, model_turn),
            ).fetchone()
            if source:
                record(db, run["id"], "tool_result_saved", {
                    "receipt": source["seq"], "name": source["name"], "id": call_id,
                    "path": path, "lines": lines, "model_turn": source["model_turn"],
                })

    def tool_call(
        self,
        run: Row,
        name: str,
        args: Row,
        result: object,
        status: str,
        model_turn: str | None = None,
        call_id: str | None = None,
        *,
        framework: bool = False,
        file_evidence: Row | None = None,
        reused_receipt: int | None = None,
        mutation_key: str | None = None,
        duration_ms: int | None = None,
        grant_revision: str | None = None,
    ) -> bool:
        with self.connection(True) as db:
            # Every physical call is metered. Only the current lease can deliver evidence.
            accepted = self._holds_lease(db, run)
            receipt_run = run["id"]
            window = (
                file_evidence if framework and file_evidence and accepted
                and name == "read_shared_evidence" else {}
            )
            if reused_receipt is not None:
                if accepted:
                    record(db, receipt_run, "tool_result", {
                        "name": name, "status": status, "receipt": reused_receipt,
                        "id": call_id, "model_turn": model_turn, "reused": True,
                    })
                return accepted
            if framework:
                # A parent delegation can complete on the answer's lease. Its model
                # turn and single receipt still belong to the run that launched it.
                receipt_run = db.execute(
                    """SELECT m.run FROM model_calls m JOIN runs r ON r.id=m.run
                       WHERE r.task=? AND m.id=?""",
                    (run["task"], model_turn),
                ).fetchone()["run"]
            if model_turn is not None and call_id is not None:
                existing = db.execute(
                    "SELECT seq,status FROM tool_calls WHERE run=? AND model_turn=? AND call_id=?",
                    (receipt_run, model_turn, call_id),
                ).fetchone()
                if existing:
                    if framework and accepted and existing["status"] == "superseded":
                        # A reclaimed answer can finish the same suspended delegation.
                        # Keep the stale event and count the model tool call only once.
                        db.execute(
                            "UPDATE tool_calls SET status=?,args=COALESCE(?,args) WHERE seq=?",
                            (status, json.dumps(window) if window else None, existing["seq"]),
                        )
                        record(
                            db, receipt_run, "tool_result",
                            {"name": name, "status": status, "receipt": existing["seq"]} | window,
                        )
                        return True
                    return accepted and existing["status"] != "superseded"
            evidence: Row = window
            metadata: Row = {}
            if status == "failed":
                code = result.get("error") if isinstance(result, dict) else None
                metadata["error"] = code if isinstance(code, str) and re.fullmatch(
                    r"(?:mcp_(?:access_denied|request_failed|request_timeout|tool_failed|connection_required)"
                    r"|tool_(?:failed|outcome_unknown|http_[0-9]{3})|source_unavailable)", code
                ) else "tool_failed"
            if duration_ms is not None:
                metadata["duration_ms"] = duration_ms
            if framework and file_evidence and accepted and not window:
                source = db.execute(
                    """SELECT json_extract(e.data,'$.receipt') FROM run_events e
                       JOIN runs r ON r.id=e.run WHERE r.task=? AND e.kind='tool_result_saved'
                       AND json_extract(e.data,'$.path')=? ORDER BY e.seq DESC LIMIT 1""",
                    (run["task"], file_evidence["path"]),
                ).fetchone()
                if source:
                    evidence = file_evidence | {"source_receipt": source[0]}
            key = mutation_key
            receipt_status = status if accepted else "superseded"
            cursor = db.execute(
                "INSERT INTO tool_calls(run,name,args,result,status,model_turn,call_id,framework,trust,dispatch_key) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    receipt_run,
                    name,
                    json.dumps(args | evidence, ensure_ascii=False),
                    json.dumps(result, ensure_ascii=False),
                    receipt_status,
                    model_turn,
                    call_id,
                    framework, "external_data", key,
                ),
            )
            if grant_revision and accepted and not framework and status == "completed":
                db.execute(
                    """INSERT INTO mcp_read_scopes(receipt,member,revision)
                       SELECT ?,?,? FROM mcp_readonly_tools WHERE tool=?""",
                    (cursor.lastrowid, mcp_execution_member(run), grant_revision, name),
                )

            record(
                db,
                receipt_run,
                "tool_result",
                {"name": name, "status": receipt_status, "receipt": cursor.lastrowid, "trust": "external_data",
                 "id": call_id, "model_turn": model_turn, "user_run": run["id"], "agent_version": run["version"]}
                | ({"dispatch_key": key} if key else {})
                | metadata | evidence | ({} if accepted else {"outcome": status}),
            )
            return accepted

    def workspace_usage(self, user: Row) -> Usage:
        with self.connection() as db:
            return measure(db, workspace_member=(user["ws"], user["id"]))

    def tasks(self, user: Row) -> list[Row]:
        with self.connection() as db:
            return [
                route_state(dict(t)) | {"usage": measure(db, task=t["id"], include_children=True).model_dump()}
                for t in db.execute(
                    """SELECT tasks.*,a.display_name AS agent_name, creator.username AS creator_name,
                           (SELECT MAX(e.created) FROM runs r JOIN run_events e ON e.run=r.id
                               WHERE r.task=tasks.id AND (e.kind='assigned' OR
                                   (e.kind='failed' AND EXISTS(
                                       SELECT 1 FROM pending_routes p WHERE p.run=r.id)))) AS routing_time,
                           COALESCE((SELECT MAX(e.created) FROM runs r JOIN run_events e ON e.run=r.id
                               WHERE r.task IN (SELECT tasks.id UNION ALL
                                   SELECT child_task FROM delegation_links WHERE parent_task=tasks.id)
                           ), tasks.created) AS last_activity_at,
                           w.identity AS launch_identity,
                           COALESCE(w.original,(SELECT text FROM messages WHERE task=tasks.id
                               AND role='user' ORDER BY seq LIMIT 1)) AS prompt,
                           latest.text AS preview, reply.state AS preview_state,
                           EXISTS(SELECT 1 FROM pending_routes p WHERE p.task=tasks.id) AS pending_selection
                           FROM tasks JOIN agents a ON a.id=tasks.agent_id
                           LEFT JOIN workflow_launch_history w ON w.task=tasks.id
                           JOIN task_members m ON m.task=tasks.id JOIN users creator ON creator.id=tasks.owner
                           LEFT JOIN messages latest ON latest.seq=(
                               SELECT MAX(seq) FROM messages WHERE task=tasks.id AND role='assistant')
                           LEFT JOIN runs reply ON reply.id=latest.run
                           WHERE tasks.ws=? AND m.member=?
                           AND NOT EXISTS (SELECT 1 FROM delegated_tasks d WHERE d.child_task=tasks.id)
                           ORDER BY tasks.created DESC, tasks.id""",
                    (user["ws"], user["id"]),
                )
            ]

    def thread(self, user: Row, thread_id: str) -> Row:
        from . import review_workflow, verification_retry

        with self.connection() as db:
            t = one(
                db,
                """SELECT t.*,EXISTS(SELECT 1 FROM pending_routes p WHERE p.task=t.id) AS pending_selection,
                          a.display_name AS agent_name, creator.username AS creator_name,
                          w.identity AS launch_identity,
                          parent.thread_id AS parent_thread_id, caller.id AS caller_id,
                          caller.display_name AS caller_name,d.outcome_run IS NOT NULL AS assignment_closed,
                          COALESCE(rp.reasoning_enabled, 0) AS reasoning_enabled,
                          COALESCE(rp.reasoning_effort, 'medium') AS reasoning_effort,
                          COALESCE(rp.api_compatibility, 'openai') AS api_compatibility,
                          CASE WHEN t.question_id IS NOT NULL THEN (
                              SELECT json_extract(e.data,'$.question_options')
                              FROM runs r JOIN run_events e ON e.run=r.id
                              WHERE r.task=t.id AND e.kind='waiting'
                              AND json_extract(e.data,'$.question_id')=t.question_id
                          ) END AS question_options
                   FROM tasks t JOIN agents a ON a.id=t.agent_id
                   LEFT JOIN workflow_launch_history w ON w.task=t.id
                   JOIN users creator ON creator.id=t.owner JOIN effective_task_members m ON m.task=t.id
                   LEFT JOIN delegated_tasks d ON d.child_task=t.id
                   LEFT JOIN delegation_batches b ON b.dispatch_run=d.batch
                   LEFT JOIN tasks parent ON parent.id=b.parent_task
                   LEFT JOIN agents caller ON caller.id=parent.agent_id
                   LEFT JOIN version_reasoning_policy rp ON rp.agent=t.agent_id AND rp.version=t.version
                   WHERE t.thread_id=? AND t.ws=? AND m.member=?""",
                (thread_id, user["ws"], user["id"]),
            )
            members = db.execute(
                """SELECT u.id,u.username FROM effective_task_members m JOIN users u ON u.id=m.member
                   WHERE m.task=? ORDER BY (u.id=?) DESC,u.username""",
                (t["id"], t["owner"]),
            )
            messages = db.execute(
                """SELECT m.seq,m.role,COALESCE(w.original,m.text) AS text,
                          m.run,m.created,m.time_source,r.state AS run_state,
                          u.id AS author_id,u.username AS author_name
                   FROM messages m JOIN runs r ON m.run=r.id
                   LEFT JOIN workflow_launch_history w ON w.run=m.run AND m.role='user'
                   LEFT JOIN users u ON m.role='user' AND u.id=r.author
                   WHERE m.task=? ORDER BY m.seq""",
                (t["id"],),
            )
            calls = db.execute(
                """SELECT c.*,s.name AS server_name,mt.name AS remote_name FROM tool_calls c JOIN runs r ON c.run=r.id
                LEFT JOIN mcp_tools mt ON mt.id=c.name LEFT JOIN mcp_servers s ON s.id=mt.server AND s.ws=r.ws
                WHERE r.task=? ORDER BY c.seq""",
                (t["id"],),
            )
            children = [
                dict(child) | {
                    "question_options": json.loads(child["question_options"] or "[]"),
                    "question_text": child["preview"] if child["question_id"] else None,
                    "accepted_reply": json.loads(child["accepted_reply"]) if child["accepted_reply"] else None,
                    "usage": measure(db, task=child["id"]).model_dump(),
                }
                for child in db.execute(
                    """SELECT c.id,c.thread_id,c.title,c.agent_id,a.display_name AS agent_name,
                              c.version,c.status,c.question_id,
                              CASE WHEN c.question_id IS NOT NULL OR outcome.state!='waiting'
                                   THEN m.text END AS preview,
                              json_extract(q.data,'$.question_options') AS question_options,
                              m.created AS preview_time,m.time_source AS preview_time_source,
                              (SELECT json_object('text',r.input,'author_name',u.username,
                                          'created',answer.created,'time_source',answer.time_source,
                                          'question_id',json_extract(e.data,'$.question_id'))
                               FROM runs r JOIN users u ON u.id=r.author JOIN run_events e ON e.run=r.id
                               JOIN messages answer ON answer.run=r.id AND answer.role='user'
                               WHERE r.task=c.id AND e.kind='queued'
                                 AND json_extract(e.data,'$.question_id') IS NOT NULL
                               ORDER BY r.seq DESC LIMIT 1) AS accepted_reply
                       FROM delegation_links l JOIN tasks c ON c.id=l.child_task
                       JOIN agents a ON a.id=c.agent_id
                       LEFT JOIN messages m ON m.seq=(SELECT MAX(seq) FROM messages
                           WHERE task=c.id AND role='assistant')
                       LEFT JOIN runs outcome ON outcome.id=m.run
                       LEFT JOIN run_events q ON q.run=m.run AND q.kind='waiting'
                           AND json_extract(q.data,'$.question_id')=c.question_id
                       JOIN runs dispatch ON dispatch.id=l.batch
                       WHERE l.parent_task=? ORDER BY dispatch.seq,l.position""",
                    (t["id"],),
                )
            ]
            own_usage = measure(db, task=t["id"]).model_dump()
            history = [dict(m) for m in messages]
            caller_id, caller_name = t.pop("caller_id"), t.pop("caller_name")
            if caller_id:
                # The first user-role input to a child is supplied by its parent Agent.
                history[0].update(author_id=None, author_agent_id=caller_id, author_name=caller_name)
            return route_state(t) | {
                "workflow": review_workflow.describe(db, t, children),
                **(verification_retry.action(self, db, user, t["id"]) if t["status"] == "completed" else {}),
                "verification_criteria": _verification_criteria(db, t["id"]),
                "assignment_closed": bool(t["assignment_closed"]),
                "question_options": json.loads(t["question_options"] or "[]"),
                "reasoning_enabled": bool(t["reasoning_enabled"]),
                "can_invite": t["owner"] == user["id"] and t["parent_thread_id"] is None,
                "members": [dict(member) for member in members],
                "pr_tracking": [dict(r) for r in db.execute("""SELECT p.id,p.repo,p.number,p.interval_minutes,
                    p.pause,p.last_sync,u.username AS sync_owner FROM pr_tracks p JOIN users u ON u.id=p.sync_owner
                    WHERE p.task=?""",(t["id"],))],
                "pr_actions": [dict(r) for r in db.execute("""SELECT a.message,a.state,a.destination,p.repo,p.number,u.username AS approver
                    FROM pr_actions a JOIN pr_tracks p ON p.id=a.track LEFT JOIN users u ON u.id=a.approver
                    WHERE p.task=?""",(t["id"],))],
                "mcp_servers": [dict(s) for s in db.execute("""SELECT DISTINCT s.id,s.name,s.auth,s.github,
                    (SELECT login FROM mcp_accounts a WHERE a.server=s.id AND a.member=?) AS account,
                    EXISTS(SELECT 1 FROM mcp_credentials c WHERE c.member=? AND c.server=s.id) AS connected,
                    EXISTS(SELECT 1 FROM mcp_view_choices v WHERE v.member=? AND v.thread=? AND v.server=s.id) AS viewed,
                    (SELECT w.question FROM mcp_waits w WHERE w.server=s.id AND w.member=?
                     AND w.question=?) AS pending_question
                    FROM versions v,json_each(v.tools) granted JOIN mcp_tools tool ON tool.id=granted.value
                    JOIN mcp_servers s ON s.id=tool.server WHERE v.agent=? AND v.version=? AND s.ws=?
                    AND s.auth!='anonymous' ORDER BY s.name""",
                    (user["id"],user["id"], user["id"], thread_id, user["id"], t["question_id"],
                     t["agent_id"],t["version"],user["ws"]))],
                "execution_log": execution_log(db, t["id"]),
                "messages": history,
                "calls": [
                    dict(c) | {"args": json.loads(c["args"]), "result": json.loads(c["result"])}
                    for c in calls
                ],
                "children": children,
                "own_usage": own_usage,
                "usage": measure(db, task=t["id"], include_children=True).model_dump() if children else own_usage,
            }
