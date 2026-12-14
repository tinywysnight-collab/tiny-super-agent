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
from typing import Any
from uuid import uuid4

from .execution_log import execution_log, record
from .metering import Usage, measure

Row = dict[str, Any]
TOOL_NAMES: tuple[str, ...] = ()
RETIRED_TOOL_NAMES = ("weather", "github_readme")
DEFAULT_MAX_INPUT_TOKENS = 2_000_000
DEFAULT_MAX_MODEL_CALLS = 80
DEFAULT_MAX_RUN_SECONDS = 1800
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")


def parse_verify_directive(text: str) -> tuple[str, str | None]:
    fence: str | None = None
    kept: list[str] = []
    rubric: str | None = None
    for line in text.splitlines():
        match = _FENCE_RE.match(line)
        if match:
            marker = match.group(1)
            stripped = line.lstrip()
            if fence is None:
                fence = marker
            elif stripped.startswith(fence[0] * len(fence)) and not stripped.lstrip(fence[0]).strip():
                fence = None
            kept.append(line)
            continue
        if fence is None and re.match(r"^\s*/verify(?:\s|$)", line):
            if rubric is not None:
                raise Problem(422, "invalid_verification_criteria")
            criteria = re.sub(r"^\s*/verify\s*", "", line).strip()
            if not criteria:
                raise Problem(422, "invalid_verification_criteria")
            rubric = criteria
            continue
        kept.append(line)
    if rubric is None:
        return text, None
    prompt = "\n".join(kept).strip()
    if not prompt:
        raise Problem(422, "invalid_verification_criteria")
    return prompt, rubric


CURRENT_AGENTS = """SELECT a.id, v.agent, a.display_name AS name,
                           v.version, v.instructions, v.tools, v.model,
                           (SELECT connection FROM version_model_connections m WHERE m.agent=v.agent AND m.version=v.version) AS model_connection,
                           COALESCE(p.api_compatibility, 'openai') AS api_compatibility,
                           COALESCE(p.reasoning_enabled, 0) AS reasoning_enabled,
                           COALESCE(p.reasoning_effort, 'medium') AS reasoning_effort,
                           p.fallback_connection AS fallback_model_connection,
                           COALESCE(p.max_input_tokens, 2000000) AS max_input_tokens,
                           COALESCE(p.max_model_calls, 80) AS max_model_calls,
                           COALESCE(p.max_run_seconds, 1800) AS max_run_seconds,
                           (SELECT json_group_array(vs.release) FROM version_skills vs
                            WHERE vs.agent=v.agent AND vs.version=v.version) AS skill_ids,
                           (SELECT json_group_array(d.delegate) FROM version_delegates d
                            WHERE d.agent=v.agent AND d.version=v.version) AS delegate_ids
                    FROM agents a JOIN versions v ON v.agent=a.id
                    LEFT JOIN version_reasoning_policy p ON p.agent=v.agent AND p.version=v.version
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

    @classmethod
    def environment(cls) -> "Settings":
        return cls(
            Path(os.getenv("AGENTOS_DB", ".agentos/workspace.sqlite3")),
            os.getenv("AGENTOS_USER", "owner"),
            os.getenv("AGENTOS_PASSWORD", ""),
            os.getenv("AGENTOS_MODEL", "glm-5.4"),
            os.getenv("AGENTOS_HTTPS") == "1",
        )


class Problem(Exception):
    def __init__(self, status: int, code: str, *, definite: bool = True):
        super().__init__(code)
        self.status = status
        self.code = code
        self.definite = definite


def uid() -> str:
    return uuid4().hex


def mcp_execution_member(run: Row) -> str:
    return str(run["author"])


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
    unassigned = task.pop("pending_selection")
    task["routing"] = bool(unassigned and task["status"] in ("queued", "running"))
    task["routing_failed"] = bool(unassigned and task["status"] == "failed")
    return task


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
            mcp_cols = {c["name"] for c in db.execute("PRAGMA table_info(mcp_servers)")}
            mcp_sql = str(
                (
                    db.execute(
                        "SELECT sql FROM sqlite_master WHERE type='table' AND name='mcp_servers'"
                    ).fetchone()
                    or {"sql": ""}
                )["sql"]
                or ""
            )
            if "deleted" not in mcp_cols or "UNIQUE" in mcp_sql.upper():
                has_secret = "shared_secret" in mcp_cols
                has_rev = "shared_revision" in mcp_cols
                has_del = "deleted" in mcp_cols
                db.execute("""CREATE TABLE new_mcp_servers(
                    id TEXT PRIMARY KEY, ws TEXT NOT NULL REFERENCES workspaces, name TEXT NOT NULL,
                    url TEXT NOT NULL, auth TEXT NOT NULL, github INTEGER NOT NULL,
                    client_id TEXT, client_secret BLOB, callback TEXT,
                    shared_secret BLOB, shared_revision TEXT, deleted INTEGER NOT NULL DEFAULT 0)""")
                db.execute(
                    f"""INSERT INTO new_mcp_servers(
                        id,ws,name,url,auth,github,client_id,client_secret,callback,
                        shared_secret,shared_revision,deleted)
                    SELECT id,ws,name,url,auth,github,client_id,client_secret,callback,
                        {"shared_secret" if has_secret else "NULL"},
                        {"shared_revision" if has_rev else "NULL"},
                        {"deleted" if has_del else "0"}
                    FROM mcp_servers"""
                )
                db.execute("DROP TABLE mcp_servers")
                db.execute("ALTER TABLE new_mcp_servers RENAME TO mcp_servers")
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
            columns = {c["name"] for c in db.execute("PRAGMA table_info(tool_calls)")}
            for col in ("call_id", "model_turn", "server_name", "remote_name"):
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
            self._migrate(db)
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

    @staticmethod
    def _migrate(db: sqlite3.Connection) -> None:
        if "context_window" not in {
            c["name"] for c in db.execute("PRAGMA table_info(model_connection_revisions)")
        }:
            db.execute(
                "ALTER TABLE model_connection_revisions ADD COLUMN context_window INTEGER NOT NULL DEFAULT 128000"
            )
        if "rubric" not in {c["name"] for c in db.execute("PRAGMA table_info(tasks)")}:
            db.execute("ALTER TABLE tasks ADD COLUMN rubric TEXT")
        run_cols = {c["name"] for c in db.execute("PRAGMA table_info(runs)")}
        if "reasoning_effort" not in run_cols:
            db.execute("ALTER TABLE runs ADD COLUMN reasoning_effort TEXT")
        if "mode" not in run_cols:
            db.execute("ALTER TABLE runs ADD COLUMN mode TEXT NOT NULL DEFAULT 'normal'")
        if "read_only" not in {c["name"] for c in db.execute("PRAGMA table_info(mcp_tools)")}:
            db.execute("ALTER TABLE mcp_tools ADD COLUMN read_only INTEGER NOT NULL DEFAULT 0")
        db.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS mcp_servers_active_name ON mcp_servers(ws,name) WHERE deleted=0"
        )
        if "invalidated" not in {c["name"] for c in db.execute("PRAGMA table_info(mcp_waits)")}:
            db.execute("ALTER TABLE mcp_waits ADD COLUMN invalidated INTEGER NOT NULL DEFAULT 0")
        db.execute(
            """UPDATE tool_calls
               SET server_name=COALESCE(
                       server_name,
                       (SELECT s.name FROM runs r
                        JOIN mcp_tools mt ON mt.id=tool_calls.name
                        JOIN mcp_servers s ON s.id=mt.server AND s.ws=r.ws
                        WHERE r.id=tool_calls.run)
                   ),
                   remote_name=COALESCE(
                       remote_name,
                       (SELECT mt.name FROM runs r
                        JOIN mcp_tools mt ON mt.id=tool_calls.name
                        JOIN mcp_servers s ON s.id=mt.server AND s.ws=r.ws
                        WHERE r.id=tool_calls.run)
                   )
               WHERE NOT framework AND (server_name IS NULL OR remote_name IS NULL)
                 AND EXISTS (
                     SELECT 1 FROM runs r
                     JOIN mcp_tools mt ON mt.id=tool_calls.name
                     JOIN mcp_servers s ON s.id=mt.server AND s.ws=r.ws
                     WHERE r.id=tool_calls.run
                 )"""
        )
        if "subagent_name" not in {
            c["name"] for c in db.execute("PRAGMA table_info(task_delegate_versions)")
        }:
            db.execute("ALTER TABLE task_delegate_versions ADD COLUMN subagent_name TEXT")
        if "args_hash" not in {
            c["name"] for c in db.execute("PRAGMA table_info(pending_tool_writes)")
        }:
            db.execute("ALTER TABLE pending_tool_writes ADD COLUMN args_hash TEXT")
        legacy_writes = db.execute(
            "SELECT task,call_key,run,tool FROM pending_tool_writes WHERE args_hash IS NULL"
        ).fetchall()
        if legacy_writes:
            from .pending_writes import args_digest, write_keys

            for w in legacy_writes:
                receipts = db.execute(
                    """SELECT args,call_id,model_turn FROM tool_calls
                       WHERE run=? AND name=? AND call_id IS NOT NULL""",
                    (w["run"], w["tool"]),
                ).fetchall()
                for rc in receipts:
                    try:
                        parsed = json.loads(rc["args"])
                    except ValueError:
                        continue
                    if not isinstance(parsed, dict):
                        continue
                    key_new, _ = write_keys(
                        {"id": w["run"]}, w["tool"], str(rc["call_id"]), None, parsed
                    )
                    if key_new == w["call_key"]:
                        db.execute(
                            "UPDATE pending_tool_writes SET args_hash=? WHERE task=? AND call_key=?",
                            (args_digest(parsed), w["task"], w["call_key"]),
                        )
                        break
        db.execute(
            """INSERT OR IGNORE INTO task_delegate_versions(task,delegate,version)
               SELECT t.id,d.delegate,(SELECT MAX(v.version) FROM versions v WHERE v.agent=d.delegate)
               FROM tasks t JOIN version_delegates d ON d.agent=t.agent_id AND d.version=t.version
               WHERE NOT EXISTS(SELECT 1 FROM pending_routes p WHERE p.task=t.id)"""
        )
        has_pr_approval_runs = (
            db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='pr_approval_runs'"
            ).fetchone()
            is not None
        )
        if has_pr_approval_runs:
            unfinished = db.execute(
                """SELECT r.id AS run_id, r.task AS task_id, r.state AS run_state,
                          t.status AS task_status, t.question_id AS task_question_id
                   FROM pr_approval_runs ar
                   JOIN runs r ON r.id=ar.run
                   JOIN tasks t ON t.id=r.task
                   WHERE r.state IN ('queued','running','awaiting_children')
                      OR (
                          r.state='waiting'
                          AND t.status='waiting'
                          AND t.question_id IS NOT NULL
                          AND EXISTS (
                              SELECT 1 FROM run_events e
                              WHERE e.run=r.id AND e.kind='waiting'
                                AND (
                                    json_extract(e.data,'$.question_id')=t.question_id
                                    OR (
                                        json_type(e.data,'$.pending_questions')='array'
                                        AND EXISTS (
                                            SELECT 1 FROM json_each(e.data,'$.pending_questions') pq
                                            WHERE json_extract(pq.value,'$.question_id')=t.question_id
                                        )
                                    )
                                )
                          )
                      )"""
            ).fetchall()
            for row in unfinished:
                db.execute(
                    "UPDATE runs SET state='failed', lease=NULL, lease_until=NULL WHERE id=?",
                    (row["run_id"],),
                )
                record(db, row["run_id"], "failed", {"error": "retired_pr_approval"})
                other_active = db.execute(
                    """SELECT 1 FROM runs
                       WHERE task=? AND id!=? AND state IN ('queued','running','awaiting_children')
                       LIMIT 1""",
                    (row["task_id"], row["run_id"]),
                ).fetchone()
                if other_active is None and row["task_status"] in (
                    "queued",
                    "running",
                    "waiting",
                    "awaiting_children",
                ):
                    db.execute("DELETE FROM thread_checkpoints WHERE task=?", (row["task_id"],))
                    db.execute("DELETE FROM mcp_waits WHERE task=?", (row["task_id"],))
                    db.execute(
                        "UPDATE tasks SET status='failed', question_id=NULL WHERE id=?",
                        (row["task_id"],),
                    )

    @staticmethod
    def _is_retired_pr_approval(
        db: sqlite3.Connection, run_id: str, failed_err: str | None
    ) -> bool:
        if failed_err == "retired_pr_approval":
            return True
        has_table = (
            db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='pr_approval_runs'"
            ).fetchone()
            is not None
        )
        if not has_table:
            return False
        return (
            db.execute(
                "SELECT 1 FROM pr_approval_runs WHERE run=? LIMIT 1", (run_id,)
            ).fetchone()
            is not None
        )

    @staticmethod
    def _authorized_channel_scope(user: Row) -> tuple[bool, tuple[str, ...]]:
        from .channels import authorized_repos_for_user, is_workspace_admin, load_channel_map

        if is_workspace_admin(user):
            return True, ()
        snap = load_channel_map()
        return False, tuple(sorted(authorized_repos_for_user(snap, str(user["username"]))))

    @staticmethod
    def _channel_thread_repo(db: sqlite3.Connection, task_id: str) -> str | None:
        row = db.execute(
            """SELECT ct.repo FROM channel_threads ct
               WHERE ct.task=?
                  OR ct.task IN (SELECT parent_task FROM delegation_links WHERE child_task=?)
               LIMIT 1""",
            (task_id, task_id),
        ).fetchone()
        return str(row["repo"]) if row is not None else None

    @staticmethod
    def _can_access_task_row(
        db: sqlite3.Connection,
        user: Row,
        task_id: str,
        task_ws: str,
        task_owner: str,
    ) -> bool:
        from .channels import is_workspace_admin, load_channel_map, repo_authorized

        if task_ws != user["ws"]:
            return False
        repo = Store._channel_thread_repo(db, task_id)
        if repo is not None:
            if is_workspace_admin(user) or user["id"] == task_owner:
                return True
            return repo_authorized(load_channel_map(), str(user["username"]), repo)
        return (
            db.execute(
                "SELECT 1 FROM effective_task_members WHERE task=? AND member=? LIMIT 1",
                (task_id, user["id"]),
            ).fetchone()
            is not None
        )

    def can_access_task(
        self,
        ws: str,
        user_id: str,
        task_id: str,
        *,
        db: sqlite3.Connection | None = None,
    ) -> bool:
        with nullcontext(db) if db is not None else self.connection() as conn:
            user = conn.execute(
                "SELECT id, ws, username FROM users WHERE id=? AND ws=?",
                (user_id, ws),
            ).fetchone()
            task = conn.execute(
                "SELECT id, ws, owner FROM tasks WHERE id=? AND ws=?",
                (task_id, ws),
            ).fetchone()
            if user is None or task is None:
                return False
            return self._can_access_task_row(
                conn, dict(user), str(task["id"]), str(task["ws"]), str(task["owner"])
            )

    @staticmethod
    def _pin_task_delegates(
        db: sqlite3.Connection, task_id: str, ws: str, agent_id: str, version: int
    ) -> None:
        from .deep_graph import specialist_subagent_names

        db.execute("DELETE FROM task_delegate_versions WHERE task=?", (task_id,))
        rows = [
            dict(r)
            for r in db.execute(
                """SELECT a.id, a.display_name AS name,
                          (SELECT MAX(v.version) FROM versions v WHERE v.agent=d.delegate) AS version
                   FROM version_delegates d JOIN agents a ON a.id=d.delegate
                   WHERE d.agent=? AND d.version=? AND a.ws=?
                   ORDER BY a.id""",
                (agent_id, version, ws),
            ).fetchall()
        ]
        names = specialist_subagent_names(rows)
        db.executemany(
            """INSERT INTO task_delegate_versions(task,delegate,version,subagent_name)
               VALUES (?,?,?,?)""",
            [(task_id, r["id"], r["version"], names[str(r["id"])]) for r in rows],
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
        from .channels import load_channel_map

        placeholders = ",".join("?" for _ in token_hashes)
        snap = load_channel_map()
        with self.connection() as db:
            sessions = db.execute(
                f"""SELECT s.token, u.id AS user_id, u.ws, u.username,
                           COALESCE(c.revision, 0) AS catalog_rev
                    FROM sessions s JOIN users u ON u.id=s.user
                    LEFT JOIN agent_catalog_revisions c ON c.ws=u.ws
                    WHERE s.token IN ({placeholders}) AND s.expires>?""",
                (*token_hashes, time.time()),
            ).fetchall()
            if not sessions:
                return {}
            ws_channel_digests: dict[str, str | None] = {}
            revisions: dict[str, int] = {}
            for row in sessions:
                ws = str(row["ws"])
                if ws not in ws_channel_digests:
                    has_channels = (
                        db.execute(
                            "SELECT 1 FROM event_channels WHERE ws=? LIMIT 1", (ws,)
                        ).fetchone()
                        is not None
                        or db.execute(
                            "SELECT 1 FROM channel_threads WHERE ws=? LIMIT 1", (ws,)
                        ).fetchone()
                        is not None
                    )
                    if has_channels:
                        ch_rows = [
                            tuple(r)
                            for r in db.execute(
                                """SELECT id,name,agent_id,trigger_handle,events,repositories,
                                          interval_seconds,enabled,error,last_sync
                                   FROM event_channels WHERE ws=? ORDER BY id""",
                                (ws,),
                            ).fetchall()
                        ]
                        ws_channel_digests[ws] = hashlib.sha256(
                            json.dumps(
                                {"map": snap.digest, "channels": ch_rows},
                                separators=(",", ":"),
                            ).encode("utf-8")
                        ).hexdigest()
                    else:
                        ws_channel_digests[ws] = None
                user_row: Row = {
                    "id": str(row["user_id"]),
                    "ws": ws,
                    "username": str(row["username"]),
                }
                ordinary_seq = int(
                    db.execute(
                        """SELECT COALESCE(MAX(e.seq), 0)
                           FROM effective_task_members m
                           JOIN runs r ON r.task=m.task
                           JOIN run_events e ON e.run=r.id
                           WHERE m.member=? AND r.ws=?
                             AND r.task NOT IN (SELECT task FROM channel_threads)
                             AND r.task NOT IN (
                                 SELECT l.child_task FROM delegation_links l
                                 JOIN channel_threads ct ON ct.task=l.parent_task
                             )""",
                        (user_row["id"], ws),
                    ).fetchone()[0]
                )
                channel_seq = 0
                if ws_channel_digests[ws] is not None:
                    is_admin, allowed_repos = self._authorized_channel_scope(user_row)
                    if allowed_repos:
                        repo_ph = ",".join("?" for _ in allowed_repos)
                        repo_pred = f"ct.repo IN ({repo_ph})"
                        repo_args: tuple[object, ...] = allowed_repos
                    else:
                        repo_pred = "0"
                        repo_args = ()
                    admin_flag = 1 if is_admin else 0
                    channel_seq = int(
                        db.execute(
                            f"""SELECT COALESCE(MAX(e.seq), 0)
                                FROM runs r
                                JOIN run_events e ON e.run=r.id
                                WHERE r.ws=? AND (
                                    r.task IN (
                                        SELECT t.id FROM tasks t
                                        JOIN channel_threads ct ON ct.task=t.id
                                        WHERE t.ws=? AND (? OR t.owner=? OR {repo_pred})
                                    )
                                    OR r.task IN (
                                        SELECT l.child_task FROM delegation_links l
                                        JOIN tasks t ON t.id=l.parent_task
                                        JOIN channel_threads ct ON ct.task=t.id
                                        WHERE t.ws=? AND (? OR t.owner=? OR {repo_pred})
                                    )
                                )""",
                            (
                                ws,
                                ws,
                                admin_flag,
                                user_row["id"],
                                *repo_args,
                                ws,
                                admin_flag,
                                user_row["id"],
                                *repo_args,
                            ),
                        ).fetchone()[0]
                    )
                base_rev = max(ordinary_seq, channel_seq) + int(row["catalog_rev"])
                ch_digest = ws_channel_digests[ws]
                if ch_digest is not None:
                    revisions[str(row["token"])] = (
                        (int(ch_digest[:8], 16) + 1) * 1_000_000 + base_rev
                    )
                else:
                    revisions[str(row["token"])] = base_rev
            return revisions

    def invite(self, user: Row, thread: str, username: str) -> None:
        with self.connection(True) as db:
            task = one(
                db,
                "SELECT id,ws,owner FROM tasks WHERE thread_id=? AND ws=?",
                (thread, user["ws"]),
            )
            if not self._can_access_task_row(
                db, user, str(task["id"]), str(task["ws"]), str(task["owner"])
            ):
                raise Problem(404, "not_found")
            if self._channel_thread_repo(db, str(task["id"])) is not None:
                raise Problem(403, "channel_membership_managed")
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

    @staticmethod
    def _format_agent(row: sqlite3.Row | Row, effective_model: str | None = None) -> Row:
        item = dict(row)
        limits = {
            "max_input_tokens": int(item.pop("max_input_tokens", DEFAULT_MAX_INPUT_TOKENS)),
            "max_model_calls": int(item.pop("max_model_calls", DEFAULT_MAX_MODEL_CALLS)),
            "max_run_seconds": int(item.pop("max_run_seconds", DEFAULT_MAX_RUN_SECONDS)),
        }
        result = item | {
            "tools": json.loads(item["tools"]) if isinstance(item["tools"], str) else item["tools"],
            "delegate_ids": (
                json.loads(item["delegate_ids"])
                if isinstance(item["delegate_ids"], str)
                else item["delegate_ids"]
            ),
            "skill_ids": (
                json.loads(item["skill_ids"])
                if isinstance(item["skill_ids"], str)
                else item["skill_ids"]
            ),
            "api_compatibility": str(item.get("api_compatibility") or "openai"),
            "reasoning_enabled": bool(item.get("reasoning_enabled", False)),
            "reasoning_effort": str(item.get("reasoning_effort") or "medium"),
            "fallback_model_connection": item.get("fallback_model_connection"),
            "harness_limits": limits,
        }
        if effective_model is not None:
            result["effective_model"] = effective_model
        return result

    def agents(self, user: Row) -> list[Row]:
        from .model_connections import resolve

        with self.connection() as db:
            rows = db.execute(
                CURRENT_AGENTS + " ORDER BY a.rowid",
                (user["ws"],),
            )
            return [
                self._format_agent(
                    r, resolve(db, user["ws"], self.cfg.default_model, r["id"])["model"]
                )
                for r in rows
            ]

    def _delegate_candidates(self, db: sqlite3.Connection, run: Row) -> list[Row]:
        from .model_connections import binding, resolve

        rows = db.execute(
            """SELECT a.id, v.agent, a.display_name AS name, tdv.subagent_name,
                      v.version, v.instructions, v.tools, v.model,
                      (SELECT connection FROM version_model_connections m
                       WHERE m.agent=v.agent AND m.version=v.version) AS model_connection,
                      COALESCE(p.api_compatibility, 'openai') AS api_compatibility,
                      COALESCE(p.reasoning_enabled, 0) AS reasoning_enabled,
                      COALESCE(p.reasoning_effort, 'medium') AS reasoning_effort,
                      p.fallback_connection AS fallback_model_connection,
                      COALESCE(p.max_input_tokens, 2000000) AS max_input_tokens,
                      COALESCE(p.max_model_calls, 80) AS max_model_calls,
                      COALESCE(p.max_run_seconds, 1800) AS max_run_seconds
               FROM tasks t
               JOIN version_delegates d ON d.agent=t.agent_id AND d.version=t.version
               JOIN agents a ON a.id=d.delegate AND a.ws=t.ws
               JOIN users u ON u.id=? AND u.ws=t.ws
               LEFT JOIN task_delegate_versions tdv ON tdv.task=t.id AND tdv.delegate=a.id
               JOIN versions v ON v.agent=a.id AND v.version=COALESCE(
                   tdv.version,
                   (SELECT MAX(v2.version) FROM versions v2 WHERE v2.agent=a.id)
               )
               LEFT JOIN version_reasoning_policy p ON p.agent=v.agent AND p.version=v.version
               WHERE t.id=?
               ORDER BY a.id""",
            (run["author"], run["task"]),
        ).fetchall()
        result: list[Row] = []
        for row in rows:
            sub_id = str(row["id"])
            bound = (
                binding(db, run["id"], f"sub:{sub_id}")
                if run.get("id")
                else {}
            )
            if not bound:
                bound = resolve(db, run["ws"], self.cfg.default_model, sub_id)
            result.append(
                dict(row)
                | {
                    "tools": json.loads(row["tools"]),
                    "model_binding": bound,
                }
            )
        return result

    def delegate_candidates(self, run: Row) -> list[Row]:
        with self.connection() as db:
            return self._delegate_candidates(db, run)

    def _bind_delegate_models(
        self,
        db: sqlite3.Connection,
        run_id: str,
        ws: str,
        task_id: str,
        *,
        agent_id: str | None = None,
        version: int | None = None,
    ) -> None:
        from .model_connections import bind, resolve

        if agent_id is None or version is None:
            t = one(db, "SELECT agent_id, version FROM tasks WHERE id=?", (task_id,))
            agent_id, version = str(t["agent_id"]), int(t["version"])
        delegates = db.execute(
            """SELECT d.delegate,
                      COALESCE(
                          tdv.version,
                          (SELECT MAX(v.version) FROM versions v WHERE v.agent=d.delegate)
                      ) AS version
               FROM version_delegates d
               LEFT JOIN task_delegate_versions tdv ON tdv.task=? AND tdv.delegate=d.delegate
               WHERE d.agent=? AND d.version=?""",
            (task_id, agent_id, version),
        ).fetchall()
        for row in delegates:
            sub_id = str(row["delegate"])
            setting = resolve(db, ws, self.cfg.default_model, sub_id)
            bind(db, run_id, f"sub:{sub_id}", setting, agent=sub_id)

    @staticmethod
    def _active_pending_questions(
        db: sqlite3.Connection,
        task_id: str,
        fallback_interrupt_id: str | None = None,
    ) -> list[Row]:
        row = db.execute(
            """SELECT json_extract(e.data, '$.question_id') AS qid,
                      json_extract(e.data, '$.question_options') AS opts,
                      json_extract(e.data, '$.pending_questions') AS pending
               FROM run_events e JOIN runs r ON r.id=e.run
               WHERE r.task=? AND e.kind='waiting'
               ORDER BY e.seq DESC LIMIT 1""",
            (task_id,),
        ).fetchone()
        if row is None:
            return []
        event_qid = row["qid"]
        if row["pending"]:
            items: list[Row] = json.loads(row["pending"])
            if len(items) == 1:
                items[0] = {
                    **items[0],
                    "question_id": event_qid,
                    "interrupt_id": items[0].get("interrupt_id") or fallback_interrupt_id,
                }
            return items
        return [
            {
                "question_id": event_qid,
                "interrupt_id": fallback_interrupt_id,
                "text": "",
                "options": json.loads(row["opts"]) if row["opts"] else [],
                "mcp_server": None,
            }
        ]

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
            if current and "model" not in data:
                data = data | {"model": current["model"]}
            connection = data.get("model_connection")
            if current and "model_connection" not in data and current["model"] == data["model"]:
                connection = current["model_connection"]
            if connection:
                linked = db.execute("""SELECT v.model FROM model_connections c JOIN model_connection_revisions v
                    ON c.current_revision=v.revision WHERE c.id=? AND c.ws=?""", (connection,user["ws"])).fetchone()
                if linked is None:
                    raise Problem(422, "invalid_model_connection")
                data = data | {"model": linked["model"], "model_connection": connection}
            if current and "fallback_model_connection" not in data:
                fallback = current["fallback_model_connection"]
            else:
                fallback = data.get("fallback_model_connection")
            if fallback:
                exists = db.execute(
                    "SELECT 1 FROM model_connections WHERE id=? AND ws=?",
                    (fallback, user["ws"]),
                ).fetchone()
                if exists is None:
                    raise Problem(422, "invalid_model_connection")
            api_compat = str(
                data["api_compatibility"]
                if "api_compatibility" in data
                else (current["api_compatibility"] if current else "openai")
            )
            reasoning_enabled = bool(
                data["reasoning_enabled"]
                if "reasoning_enabled" in data
                else (current["reasoning_enabled"] if current else False)
            )
            reasoning_effort = str(
                data["reasoning_effort"]
                if "reasoning_effort" in data
                else (current["reasoning_effort"] if current else "medium")
            )
            prior_limits = {
                "max_input_tokens": int(current["max_input_tokens"]) if current else DEFAULT_MAX_INPUT_TOKENS,
                "max_model_calls": int(current["max_model_calls"]) if current else DEFAULT_MAX_MODEL_CALLS,
                "max_run_seconds": int(current["max_run_seconds"]) if current else DEFAULT_MAX_RUN_SECONDS,
            }
            raw_limits = data.get("harness_limits")
            limits = {
                key: int(raw_limits[key]) if isinstance(raw_limits, dict) and raw_limits.get(key) is not None else prior_limits[key]
                for key in ("max_input_tokens", "max_model_calls", "max_run_seconds")
            }
            previous = json.loads(current["delegate_ids"]) if current else []
            delegates = sorted(set(data.get("delegate_ids", previous)))
            if delegates:
                eligible = {r[0] for r in db.execute("SELECT id FROM agents WHERE ws=?", (user["ws"],))}
                if agent_id in delegates or not set(delegates).issubset(eligible):
                    raise Problem(422, "invalid_delegate")
            previous_skills = json.loads(current["skill_ids"]) if current else []
            skills = sorted(set(data.get("skill_ids", previous_skills)))
            if skills:
                chosen = db.execute("""SELECT DISTINCT name FROM skill_releases
                    WHERE ws=? AND id IN (SELECT value FROM json_each(?))""",
                    (user["ws"], json.dumps(skills))).fetchall()
                if len(chosen) != len(skills):
                    raise Problem(422, "invalid_skill_selection")
            data = data | {
                "model_connection": connection,
                "fallback_model_connection": fallback,
                "api_compatibility": api_compat,
                "reasoning_enabled": reasoning_enabled,
                "reasoning_effort": reasoning_effort,
                "harness_limits": limits,
                "delegate_ids": delegates,
                "skill_ids": skills,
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
                JOIN mcp_servers s ON s.id=t.server WHERE t.active AND NOT s.deleted AND s.ws=?""", (user["ws"],)))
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
                    and current["model_connection"] == connection
                    and current["fallback_model_connection"] == fallback
                    and current["api_compatibility"] == api_compat
                    and bool(current["reasoning_enabled"]) == reasoning_enabled
                    and current["reasoning_effort"] == reasoning_effort
                    and prior_limits == limits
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
            if connection:
                db.execute("INSERT INTO version_model_connections VALUES (?,?,?)", (agent_id,version,connection))
            db.execute(
                """INSERT INTO version_reasoning_policy(
                       agent,version,api_compatibility,reasoning_enabled,reasoning_effort,
                       fallback_connection,max_input_tokens,max_model_calls,max_run_seconds
                   ) VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    agent_id,
                    version,
                    api_compat,
                    int(reasoning_enabled),
                    reasoning_effort,
                    fallback,
                    limits["max_input_tokens"],
                    limits["max_model_calls"],
                    limits["max_run_seconds"],
                ),
            )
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
    ) -> Row:
        from .model_connections import bind, resolve

        explicit_new_task = not thread
        rubric: str | None = None
        if explicit_new_task:
            text, rubric = parse_verify_directive(text)
        with (nullcontext(transaction) if transaction is not None else self.connection(True)) as db:
            old = db.execute(
                """SELECT t.*,r.input,r.mode AS run_mode,r.reasoning_effort AS run_reasoning_effort,
                          (SELECT json_extract(e.data,'$.rubric') FROM run_events e
                           WHERE e.run=r.id AND e.kind='queued' LIMIT 1) AS run_rubric,
                          (SELECT json_type(e.data,'$.rubric') IS NOT NULL FROM run_events e
                           WHERE e.run=r.id AND e.kind='queued' LIMIT 1) AS has_run_rubric,
                          (SELECT json_extract(e.data,'$.question_id') FROM run_events e
                           WHERE e.run=r.id AND e.kind='queued' LIMIT 1) AS run_question_id
                   FROM runs r JOIN tasks t ON t.id=r.task
                   WHERE r.ws=? AND r.author=? AND r.request_id=?""",
                (user["ws"], user["id"], request_id),
            ).fetchone()
            if old:
                if not self._can_access_task_row(
                    db, user, str(old["id"]), str(old["ws"]), str(old["owner"])
                ):
                    raise Problem(404, "not_found")
                old_rubric = (
                    old["run_rubric"]
                    if old["has_run_rubric"]
                    else (old["rubric"] if explicit_new_task else None)
                )
                if (
                    old["run_mode"] != "normal"
                    or old["input"] != text
                    or (explicit_new_task and old_rubric != rubric)
                    or old["run_reasoning_effort"] != reasoning_effort
                    or old["run_question_id"] != question
                    or (thread and thread != old["thread_id"])
                    or (agent and agent != old["agent_id"])
                ):
                    raise Problem(409, "request_conflict")
                result = dict(old)
                result.pop("input", None)
                result.pop("run_mode", None)
                result.pop("run_reasoning_effort", None)
                result.pop("run_rubric", None)
                result.pop("has_run_rubric", None)
                result.pop("run_question_id", None)
                return result
            mode = "resumed" if thread else "explicit"
            options: list[Row] = []
            run = uid()
            if thread:
                task = one(
                    db,
                    """SELECT t.*,p.candidates,EXISTS(
                           SELECT 1 FROM delegated_tasks d WHERE d.child_task=t.id AND d.outcome_run IS NOT NULL
                       ) AS assignment_closed FROM tasks t
                       LEFT JOIN pending_routes p ON p.task=t.id
                       WHERE t.thread_id=? AND t.ws=?""",
                    (thread, user["ws"]),
                )
                if not self._can_access_task_row(
                    db, user, str(task["id"]), str(task["ws"]), str(task["owner"])
                ):
                    raise Problem(404, "not_found")
                if task.pop("assignment_closed"):
                    raise Problem(409, "child_completed")
                pending = task.pop("candidates")
                if pending is not None:
                    mode = "automatic"
                    options = json.loads(pending)
                if question:
                    wait = db.execute("SELECT member FROM mcp_waits WHERE question=?", (question,)).fetchone()
                    if wait and (not consent or wait["member"] != user["id"]):
                        raise Problem(403, "personal_authorization_required")
                    valid_qids = (
                        {
                            q["question_id"]
                            for q in self._active_pending_questions(db, task["id"])
                            if q.get("question_id")
                        }
                        if task["question_id"] is not None
                        else set()
                    )
                    if task["question_id"] is not None:
                        valid_qids.add(task["question_id"])
                    if question not in valid_qids:
                        raise Problem(409, "stale_question")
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
                elif task["question_id"] is not None:
                    raise Problem(409, "stale_question")
                if task["status"] != "running":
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
                    """INSERT INTO tasks(
                           id,thread_id,router_id,ws,owner,agent_id,version,model,title,status,question_id,created,rubric
                       ) VALUES (?,?,?,?,?,?,?,?,?,?,NULL,?,?)""",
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
                        rubric,
                    ),
                )
                if not options:
                    self._pin_task_delegates(db, task_id, user["ws"], av["id"], av["version"])
                task = one(db, "SELECT * FROM tasks WHERE id=?", (task_id,))
                db.execute(
                    "INSERT INTO task_members(member,task) VALUES (?,?)", (user["id"], task_id)
                )
            db.execute(
                """INSERT INTO runs(id,task,ws,author,request_id,input,state,reasoning_effort,mode)
                   VALUES (?,?,?,?,?,?,'queued',?,'normal')""",
                (run, task["id"], user["ws"], user["id"], request_id, text, reasoning_effort),
            )
            db.execute(
                "INSERT INTO messages(task,run,role,text) VALUES (?,?,'user',?)",
                (task["id"], run, text),
            )
            stage = "router" if options else "agent"
            setting = resolve(db, user["ws"], self.cfg.default_model, None if options else task["agent_id"])
            bind(
                db,
                run,
                stage,
                setting,
                agent=None if options else task["agent_id"],
            )
            if not options:
                self._bind_delegate_models(db, run, user["ws"], task["id"])
            if options and not thread:
                db.execute(
                    "INSERT INTO pending_routes VALUES (?,?,?)",
                    (run, task["id"], json.dumps(options)),
                )
            event: Row = {"mode": mode}
            if options:
                event["candidates"] = [a["name"] for a in options]
            else:
                name = one(db, "SELECT display_name FROM agents WHERE id=?", (task["agent_id"],))
                event.update(
                    agent=name["display_name"], agent_id=task["agent_id"], version=task["version"]
                )
            if question is not None:
                event["question_id"] = question
                wait_rubric_row = db.execute(
                    """SELECT json_extract(q.data,'$.rubric') AS rubric,
                              json_type(q.data,'$.rubric') IS NOT NULL AS has_rubric
                       FROM run_events w
                       JOIN run_events q ON q.run=w.run AND q.kind='queued'
                       WHERE w.kind='waiting'
                         AND (
                             json_extract(w.data,'$.question_id')=?
                             OR EXISTS (
                                 SELECT 1 FROM json_each(w.data,'$.pending_questions') pq
                                 WHERE json_extract(pq.value,'$.question_id')=?
                             )
                         )
                       ORDER BY w.seq DESC LIMIT 1""",
                    (question, question),
                ).fetchone()
                if wait_rubric_row and wait_rubric_row["has_rubric"]:
                    event["rubric"] = wait_rubric_row["rubric"]
            elif explicit_new_task:
                event["rubric"] = rubric
            record(db, run, "queued", event)
            return task

    @staticmethod
    def task_is_idle(db: sqlite3.Connection, task_id: str) -> bool:
        t = db.execute("SELECT status, question_id FROM tasks WHERE id=?", (task_id,)).fetchone()
        if t is None or t["status"] not in ("completed", "failed") or t["question_id"] is not None:
            return False
        active = db.execute(
            """SELECT 1 FROM runs
               WHERE task=? AND state IN ('queued','running','awaiting_children')
               LIMIT 1""",
            (task_id,),
        ).fetchone()
        return active is None

    def enqueue_channel_run(
        self,
        db: sqlite3.Connection,
        *,
        ws: str,
        task_id: str,
        author_id: str,
        request_id: str,
        prompt: str,
        source_meta: Row | None = None,
    ) -> str:
        from .model_connections import bind, resolve

        task = one(db, "SELECT * FROM tasks WHERE id=? AND ws=?", (task_id, ws))
        db.execute(
            "DELETE FROM thread_checkpoints WHERE task=? AND interrupt_id IS NOT NULL",
            (task_id,),
        )
        run_id = uid()
        db.execute(
            """INSERT INTO runs(id,task,ws,author,request_id,input,state,reasoning_effort,mode)
               VALUES (?,?,?,?,?,?,'queued',NULL,'channel')""",
            (run_id, task_id, ws, author_id, request_id, prompt),
        )
        db.execute(
            "INSERT INTO messages(task,run,role,text) VALUES (?,?,'user',?)",
            (task_id, run_id, prompt),
        )
        db.execute(
            "UPDATE tasks SET status='queued', question_id=NULL WHERE id=?",
            (task_id,),
        )
        has_pinned = db.execute(
            "SELECT 1 FROM task_delegate_versions WHERE task=? LIMIT 1", (task_id,)
        ).fetchone()
        if has_pinned is None:
            self._pin_task_delegates(
                db, task_id, ws, str(task["agent_id"]), int(task["version"])
            )
        setting = resolve(db, ws, self.cfg.default_model, str(task["agent_id"]))
        bind(
            db,
            run_id,
            "agent",
            setting,
            agent=str(task["agent_id"]),
            version=int(task["version"]),
        )
        self._bind_delegate_models(
            db,
            run_id,
            ws,
            task_id,
            agent_id=str(task["agent_id"]),
            version=int(task["version"]),
        )
        name = one(db, "SELECT display_name FROM agents WHERE id=?", (task["agent_id"],))
        event: Row = {
            "mode": "channel",
            "agent": name["display_name"],
            "agent_id": task["agent_id"],
            "version": task["version"],
        }
        if source_meta:
            event.update(source_meta)
        record(db, run_id, "queued", event)
        return run_id

    def promote_next_deferred_channel_event(
        self, db: sqlite3.Connection, task_id: str | None = None
    ) -> int:
        if task_id is not None:
            candidates = [task_id]
        else:
            candidates = [
                str(r[0])
                for r in db.execute(
                    """SELECT DISTINCT deferred_task FROM channel_events
                       WHERE deferred_task IS NOT NULL AND deferred_prompt IS NOT NULL
                       ORDER BY created ASC, rowid ASC"""
                ).fetchall()
            ]
        promoted = 0
        for tid in candidates:
            if not self.task_is_idle(db, tid):
                continue
            row = db.execute(
                """SELECT rowid, ws, provider, repo, event_key, deferred_author, deferred_prompt
                   FROM channel_events
                   WHERE deferred_task=? AND deferred_prompt IS NOT NULL
                   ORDER BY created ASC, rowid ASC
                   LIMIT 1""",
                (tid,),
            ).fetchone()
            if row is None or not row["deferred_author"] or not row["deferred_prompt"]:
                continue
            cleared = db.execute(
                """UPDATE channel_events
                   SET deferred_task=NULL, deferred_author=NULL, deferred_prompt=NULL
                   WHERE rowid=? AND deferred_prompt IS NOT NULL""",
                (row["rowid"],),
            ).rowcount
            if not cleared:
                continue
            self.enqueue_channel_run(
                db,
                ws=str(row["ws"]),
                task_id=tid,
                author_id=str(row["deferred_author"]),
                request_id=f"ch:{row['provider']}:{row['repo']}:{row['event_key']}",
                prompt=str(row["deferred_prompt"]),
                source_meta={"channel_event": str(row["event_key"]), "repo": str(row["repo"])},
            )
            promoted += 1
        return promoted

    def claim(self, worker: tuple[str, str] | None = None) -> Row | None:
        from .channels import reconcile_revoked_channel_waits
        from .rollouts import can_claim

        while True:
            with self.connection(True) as db:
                now = time.time()
                if not can_claim(db, worker, now):
                    return None
                reconcile_revoked_channel_waits(self, db=db)
                self.promote_next_deferred_channel_event(db)
                row = db.execute(
                    """SELECT r.*,t.thread_id,t.model,t.owner,t.agent_id,t.version,t.rubric,
                              v.instructions,v.tools,
                              COALESCE(p.api_compatibility,'openai') AS api_compatibility,
                              COALESCE(p.reasoning_enabled,0) AS reasoning_enabled,
                              COALESCE(p.reasoning_effort,'medium') AS default_reasoning_effort,
                              p.fallback_connection AS fallback_model_connection,
                              COALESCE(p.max_input_tokens,2000000) AS max_input_tokens,
                              COALESCE(p.max_model_calls,80) AS max_model_calls,
                              COALESCE(p.max_run_seconds,1800) AS max_run_seconds,
                              (SELECT locale FROM users WHERE id=r.author) AS locale
                    FROM runs r JOIN tasks t ON r.task=t.id
                    JOIN versions v ON v.agent=t.agent_id AND v.version=t.version
                    LEFT JOIN version_reasoning_policy p ON p.agent=v.agent AND p.version=v.version
                    WHERE (r.state='queued' OR (r.state='running' AND r.lease_until<?))
                    AND t.question_id IS NULL
                    AND NOT EXISTS(
                        SELECT 1 FROM runs prior WHERE prior.task=r.task
                        AND prior.seq<r.seq AND prior.state IN ('queued','running')
                    )
                    ORDER BY r.seq LIMIT 1""",
                    (now,),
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
                        self._clear_consumed_mcp_interrupt(db, str(row["task"]), str(row["id"]))
                        self._publish_outcome(db, dict(row), "failed", "run_attempts_exhausted")
                        self.promote_next_deferred_channel_event(db, str(row["task"]))
                        continue
                return self._start(db, row, now)

    @staticmethod
    def _start(db: sqlite3.Connection, row: sqlite3.Row, now: float) -> Row:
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
        checkpoint = db.execute(
            """SELECT c.checkpoint_ref,c.input_seq,
                      CASE WHEN event.kind='failed' THEN NULL ELSE c.interrupt_id END AS interrupt_id,
                      json_extract(event.data, '$.question_id') AS question_id
               FROM thread_checkpoints c LEFT JOIN run_events event
                 ON c.interrupt_id IS NOT NULL AND event.seq=(
                     SELECT e.seq FROM run_events e JOIN runs r ON r.id=e.run
                     WHERE r.task=c.task AND (e.kind='waiting' OR
                         (e.kind='failed' AND json_extract(e.data,'$.error')='checkpoint_answer_missing'))
                     ORDER BY e.seq DESC LIMIT 1)
               WHERE c.task=?""",
            (row["task"],),
        ).fetchone()
        inputs = db.execute(
            """SELECT m.seq,m.text,
                      (SELECT json_extract(e.data,'$.question_id') FROM run_events e
                       WHERE e.run=r.id AND e.kind='queued' ORDER BY e.seq LIMIT 1) AS question_id
               FROM runs r JOIN messages m ON m.run=r.id
               WHERE r.task=? AND r.seq<=? AND m.role='user' AND m.seq>?
               ORDER BY m.seq""",
            (row["task"], row["seq"], checkpoint["input_seq"] if checkpoint else 0),
        )
        active_interrupt = checkpoint["interrupt_id"] if checkpoint else None
        pending_questions = (
            Store._active_pending_questions(db, row["task"], active_interrupt)
            if active_interrupt
            else []
        )
        queued_ev_row = db.execute(
            """SELECT json_extract(data,'$.question_id') AS qid,
                      json_extract(data,'$.rubric') AS rubric,
                      json_type(data,'$.rubric') IS NOT NULL AS has_rubric
               FROM run_events WHERE run=? AND kind='queued' LIMIT 1""",
            (row["id"],),
        ).fetchone()
        answered_qid = (
            queued_ev_row["qid"]
            if queued_ev_row and queued_ev_row["qid"]
            else (checkpoint["question_id"] if checkpoint else None)
        )
        run_rubric = (
            queued_ev_row["rubric"]
            if queued_ev_row and queued_ev_row["has_rubric"]
            else row["rubric"]
        )
        history = model_history(db, row["task"], row["seq"])
        checkpoint_ref = json.loads(checkpoint["checkpoint_ref"]) if checkpoint else None
        rerun_from_checkpoint = False
        if row["mode"] == "rerun":
            failed_ev = db.execute(
                """SELECT json_extract(e.data, '$.failed_checkpoint_ref') AS ref
                   FROM run_events e JOIN runs r ON r.id=e.run
                   WHERE r.task=? AND r.seq<? AND e.kind='failed'
                   ORDER BY e.seq DESC LIMIT 1""",
                (row["task"], row["seq"]),
            ).fetchone()
            if failed_ev and failed_ev["ref"]:
                checkpoint_ref = json.loads(failed_ev["ref"])
                active_interrupt = None
                pending_questions = []
                rerun_from_checkpoint = True
        return dict(row) | binding(db, row["id"], "router" if pending_route else "agent") | {
            "rubric": run_rubric,
            "checkpoint_ref": checkpoint_ref,
            "rerun_from_checkpoint": rerun_from_checkpoint,
            "interrupt_id": active_interrupt,
            "checkpoint_question_id": checkpoint["question_id"] if checkpoint else None,
            "pending_questions": pending_questions,
            "checkpoint_input_seq": checkpoint["input_seq"] if checkpoint else None,
            "engine_inputs": [dict(m) for m in inputs],
            "candidates": json.loads(pending_route["candidates"]) if pending_route else [],
            "route_prompt": pending_route["input"] if pending_route else None,
            "declined_mcp_server": (
                decline[0]
                if (
                    decline := db.execute(
                        """SELECT server FROM mcp_waits
                           WHERE question=? AND member=? AND task=? AND ?='Connection declined'""",
                        (answered_qid, row["author"], row["task"], row["input"]),
                    ).fetchone()
                )
                else None
            ),
            "lease": lease,
            "tools": json.loads(row["tools"]),
            "history": history,
        }

    def bind_route(self, run: Row, agent: Row) -> bool:
        from .model_connections import bind, binding, resolve

        with self.connection(True) as db:
            if not self._holds_lease(db, run):
                return False
            setting = resolve(db, run["ws"], self.cfg.default_model, agent["id"])
            for waiting in db.execute("""SELECT r.id FROM runs r WHERE r.task=? AND r.state IN ('running','queued')
                AND NOT EXISTS(SELECT 1 FROM run_model_bindings b WHERE b.run=r.id AND b.stage='agent')""",(run["task"],)):
                bind(db, waiting["id"], "agent", setting, agent=agent["id"], version=agent["version"])
            self._pin_task_delegates(db, run["task"], run["ws"], agent["id"], agent["version"])
            for waiting in db.execute(
                "SELECT r.id FROM runs r WHERE r.task=? AND r.state IN ('running','queued')",
                (run["task"],),
            ):
                self._bind_delegate_models(
                    db,
                    waiting["id"],
                    run["ws"],
                    run["task"],
                    agent_id=agent["id"],
                    version=agent["version"],
                )
            policy = db.execute(
                """SELECT COALESCE(api_compatibility,'openai') AS api_compatibility,
                          COALESCE(reasoning_enabled,0) AS reasoning_enabled,
                          COALESCE(reasoning_effort,'medium') AS default_reasoning_effort,
                          fallback_connection AS fallback_model_connection,
                          COALESCE(max_input_tokens,2000000) AS max_input_tokens,
                          COALESCE(max_model_calls,80) AS max_model_calls,
                          COALESCE(max_run_seconds,1800) AS max_run_seconds
                   FROM version_reasoning_policy WHERE agent=? AND version=?""",
                (agent["id"], agent["version"]),
            ).fetchone()
            run.update(
                binding(db, run["id"], "agent"),
                agent_id=agent["id"],
                version=agent["version"],
                **(dict(policy) if policy else {}),
            )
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

    @staticmethod
    def _clear_consumed_mcp_interrupt(
        db: sqlite3.Connection, task_id: str, run_id: str
    ) -> None:
        answered_mcp = db.execute(
            """SELECT 1 FROM run_events qe
               JOIN mcp_waits w
                 ON w.question=json_extract(qe.data,'$.question_id')
                AND w.task=?
               WHERE qe.run=? AND qe.kind='queued'
               LIMIT 1""",
            (task_id, run_id),
        ).fetchone()
        if answered_mcp is not None:
            db.execute(
                "DELETE FROM thread_checkpoints WHERE task=? AND interrupt_id IS NOT NULL",
                (task_id,),
            )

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
        auth_server: str | None = None,
        pending_questions: list[Row] | None = None,
        failed_checkpoint_ref: Row | None = None,
        rubric_summary: Row | None = None,
    ) -> None:
        with self.connection(True) as db:
            changed = db.execute(
                "UPDATE runs SET state=?,lease=NULL,lease_until=NULL WHERE id=? AND lease=? AND state='running' AND lease_until>?",
                (state, run["id"], run["lease"], time.time()),
            ).rowcount
            if not changed:
                return
            if state == "failed":
                self._clear_consumed_mcp_interrupt(db, str(run["task"]), str(run["id"]))
            if checkpoint_ref is not None:
                self._save_checkpoint(db, run, checkpoint_ref, checkpoint_input_seq, interrupt_id)
            elif state == "failed" and failed_checkpoint_ref is not None:
                has_cp = db.execute(
                    "SELECT 1 FROM thread_checkpoints WHERE task=?", (run["task"],)
                ).fetchone()
                if has_cp is None:
                    self._save_checkpoint(db, run, failed_checkpoint_ref, checkpoint_input_seq, None)
            draft_seq: int | None = None
            if partial_text is not None:
                cur = db.execute(
                    "INSERT INTO messages(task,run,role,text) VALUES (?,?,'assistant',?)",
                    (run["task"], run["id"], partial_text),
                )
                draft_seq = cur.lastrowid
            published = self._publish_outcome(
                db,
                run,
                state,
                text,
                question_options,
                interrupt_id=interrupt_id,
                auth_server=auth_server,
                pending_questions=pending_questions,
                failed_checkpoint_ref=failed_checkpoint_ref,
                draft_seq=draft_seq,
                rubric_summary=rubric_summary,
            )
            if state == "waiting":
                member = mcp_execution_member(run)
                for q in published.get("pending_questions") or ():
                    if q.get("mcp_server") and q.get("question_id"):
                        db.execute(
                            "INSERT OR IGNORE INTO mcp_waits(question,task,server,member) VALUES (?,?,?,?)",
                            (q["question_id"], run["task"], q["mcp_server"], member),
                        )
            elif state in ("completed", "failed"):
                self.promote_next_deferred_channel_event(db, str(run["task"]))

    @staticmethod
    def _publish_outcome(
        db: sqlite3.Connection,
        run: Row,
        state: str,
        text: str,
        question_options: list[str] | None = None,
        *,
        interrupt_id: str | None = None,
        auth_server: str | None = None,
        pending_questions: list[Row] | None = None,
        failed_checkpoint_ref: Row | None = None,
        draft_seq: int | None = None,
        rubric_summary: Row | None = None,
    ) -> Row:
        event: Row = {"error": text} if state == "failed" else {}
        if state == "failed":
            if failed_checkpoint_ref is not None:
                event["failed_checkpoint_ref"] = failed_checkpoint_ref
            if draft_seq is not None:
                event["unverified"] = True
                event["draft_message_seq"] = draft_seq
        if rubric_summary:
            event.update(rubric_summary)
        if state == "waiting":
            if pending_questions:
                first = pending_questions[0]
                event["question_id"] = first["question_id"]
                if first.get("options"):
                    event["question_options"] = first["options"]
                event["pending_questions"] = pending_questions
            else:
                qid = uid()
                event["question_id"] = qid
                if question_options:
                    event["question_options"] = question_options
                event["pending_questions"] = [
                    {
                        "question_id": qid,
                        "interrupt_id": interrupt_id,
                        "text": text,
                        "options": question_options or [],
                        "mcp_server": auth_server,
                    }
                ]
        record(db, run["id"], state, event)
        cur = db.execute(
            "INSERT INTO messages(task,run,role,text) VALUES (?,?,'assistant',?)",
            (run["task"], run["id"], text),
        )
        if state == "completed" and event.get("unverified"):
            db.execute(
                "UPDATE run_events SET data=json_set(data, '$.unverified_message_seq', ?) WHERE run=? AND kind='completed'",
                (cur.lastrowid, run["id"]),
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
        return event

    def task_completed_tool_calls(self, task_id: str) -> set[tuple[str, str]]:
        with self.connection() as db:
            rows = db.execute(
                """SELECT DISTINCT c.model_turn, c.call_id
                   FROM tool_calls c JOIN runs r ON r.id=c.run
                   WHERE r.task=? AND NOT c.framework AND c.status='completed'
                     AND c.model_turn IS NOT NULL AND c.call_id IS NOT NULL""",
                (task_id,),
            ).fetchall()
        return {(str(r["model_turn"]), str(r["call_id"])) for r in rows}

    @staticmethod
    def _tool_snapshot_names(
        db: sqlite3.Connection,
        run_id: str,
        tool_id: str,
        *,
        framework: bool = False,
    ) -> tuple[str | None, str | None]:
        if framework:
            return None, None
        row = db.execute(
            """SELECT s.name AS server_name, mt.name AS remote_name
               FROM runs r
               JOIN mcp_tools mt ON mt.id=?
               JOIN mcp_servers s ON s.id=mt.server AND s.ws=r.ws
               WHERE r.id=?""",
            (tool_id, run_id),
        ).fetchone()
        if row is None:
            return None, None
        return str(row["server_name"]), str(row["remote_name"])

    def task_business_receipts(self, task_id: str) -> list[Row]:
        with self.connection() as db:
            rows = db.execute(
                """SELECT c.seq, c.run, COALESCE(c.remote_name, mt.name, c.name) AS tool,
                          c.name AS tool_id, c.status, c.args, c.result
                   FROM tool_calls c JOIN runs r ON r.id=c.run
                   LEFT JOIN mcp_tools mt ON mt.id=c.name
                   WHERE r.task=? AND NOT c.framework AND c.status != 'superseded'
                   ORDER BY c.seq""",
                (task_id,),
            ).fetchall()
            return [
                {
                    "seq": r["seq"],
                    "run": r["run"],
                    "tool": r["tool"],
                    "tool_id": r["tool_id"],
                    "status": r["status"],
                    "args": json.loads(r["args"]),
                    "result": json.loads(r["result"]),
                }
                for r in rows
            ]

    @staticmethod
    def _rerun_blocked_by_writes(
        db: sqlite3.Connection, task_id: str, latest_run_id: str, failed_err: str | None
    ) -> bool:
        from .pending_writes import has_uncertain_writes

        if failed_err in {"tool_outcome_unknown", "write_replay_ambiguous"} or has_uncertain_writes(
            db, task_id
        ):
            return True
        completed_write = db.execute(
            "SELECT 1 FROM pending_tool_writes WHERE task=? AND run=? AND state='completed' LIMIT 1",
            (task_id, latest_run_id),
        ).fetchone()
        if completed_write is None:
            return False
        failed_cp = db.execute(
            """SELECT json_extract(data, '$.failed_checkpoint_ref') AS ref FROM run_events
               WHERE run=? AND kind='failed' ORDER BY seq DESC LIMIT 1""",
            (latest_run_id,),
        ).fetchone()
        return failed_cp is None or failed_cp["ref"] is None

    def rerun(self, user: Row, task_id: str, request_id: str) -> Row:
        from .model_connections import bind, resolve

        with self.connection(True) as db:
            existing = db.execute(
                "SELECT task, input, mode FROM runs WHERE ws=? AND author=? AND request_id=?",
                (user["ws"], user["id"], request_id),
            ).fetchone()
            if existing is not None:
                if existing["task"] != task_id or existing["mode"] != "rerun":
                    raise Problem(409, "request_conflict")
                existing_task = one(db, "SELECT * FROM tasks WHERE id=?", (task_id,))
                if not self._can_access_task_row(
                    db,
                    user,
                    str(existing_task["id"]),
                    str(existing_task["ws"]),
                    str(existing_task["owner"]),
                ):
                    raise Problem(404, "not_found")
                return existing_task

            task = one(
                db,
                "SELECT * FROM tasks WHERE id=? AND ws=?",
                (task_id, user["ws"]),
            )
            if not self._can_access_task_row(
                db, user, str(task["id"]), str(task["ws"]), str(task["owner"])
            ):
                raise Problem(404, "not_found")
            latest = db.execute(
                "SELECT * FROM runs WHERE task=? ORDER BY seq DESC LIMIT 1",
                (task_id,),
            ).fetchone()
            if task["status"] != "failed" or latest is None or latest["state"] != "failed":
                raise Problem(409, "task_not_failed")

            now = time.time()
            db.execute(
                "UPDATE pending_tool_writes SET state='uncertain', updated_at=? WHERE task=? AND state='pending'",
                (now, task_id),
            )
            failed_err_row = db.execute(
                """SELECT json_extract(data, '$.error') AS err FROM run_events
                   WHERE run=? AND kind='failed' ORDER BY seq DESC LIMIT 1""",
                (latest["id"],),
            ).fetchone()
            failed_err = failed_err_row["err"] if failed_err_row else None
            if self._is_retired_pr_approval(db, str(latest["id"]), failed_err):
                raise Problem(409, "retired_pr_approval")
            if self._rerun_blocked_by_writes(db, task_id, latest["id"], failed_err):
                raise Problem(409, "rerun_write_outcome_unknown")

            new_run = uid()
            db.execute(
                """INSERT INTO runs(id,task,ws,author,request_id,input,state,reasoning_effort,mode)
                   VALUES (?,?,?,?,?,?,'queued',?,'rerun')""",
                (
                    new_run,
                    task_id,
                    user["ws"],
                    user["id"],
                    request_id,
                    latest["input"],
                    latest["reasoning_effort"],
                ),
            )
            pending_route = db.execute(
                "SELECT 1 FROM pending_routes WHERE task=?", (task_id,)
            ).fetchone()
            stage = "router" if pending_route else "agent"
            setting = resolve(
                db,
                user["ws"],
                self.cfg.default_model,
                None if pending_route else task["agent_id"],
            )
            bind(
                db,
                new_run,
                stage,
                setting,
                agent=None if pending_route else task["agent_id"],
            )
            if not pending_route:
                self._bind_delegate_models(
                    db,
                    new_run,
                    user["ws"],
                    task_id,
                    agent_id=task["agent_id"],
                    version=task["version"],
                )
            latest_rubric_row = db.execute(
                """SELECT json_extract(data,'$.rubric') AS rubric,
                          json_type(data,'$.rubric') IS NOT NULL AS has_rubric
                   FROM run_events WHERE run=? AND kind='queued' LIMIT 1""",
                (latest["id"],),
            ).fetchone()
            name = one(db, "SELECT display_name FROM agents WHERE id=?", (task["agent_id"],))
            record(
                db,
                new_run,
                "queued",
                {
                    "mode": "rerun",
                    "resumed_from_run": latest["id"],
                    "agent": name["display_name"],
                    "agent_id": task["agent_id"],
                    "version": task["version"],
                    **(
                        {"rubric": latest_rubric_row["rubric"]}
                        if latest_rubric_row and latest_rubric_row["has_rubric"]
                        else {}
                    ),
                },
            )
            db.execute(
                "UPDATE tasks SET status='queued', question_id=NULL WHERE id=?",
                (task_id,),
            )
            return one(db, "SELECT * FROM tasks WHERE id=?", (task_id,))

    def trace(self, run: Row, kind: str, data: Row) -> None:
        with self.connection(True) as db:
            if kind == "model_request" and run.get("connection_id"):
                data = data | {"connection_id": run["connection_id"], "connection_name": run["connection_name"]}
            record(db, run["id"], kind, data)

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

    def saved_tool_result(self, run: Row, call_id: str, path: str, lines: int) -> None:
        with self.connection(True) as db:
            if not self._holds_lease(db, run):
                return
            source = db.execute(
                "SELECT seq,name FROM tool_calls WHERE run=? AND call_id=? ORDER BY seq DESC LIMIT 1",
                (run["id"], call_id),
            ).fetchone()
            if source:
                record(db, run["id"], "tool_result_saved", {
                    "receipt": source["seq"], "name": source["name"], "id": call_id,
                    "path": path, "lines": lines,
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
    ) -> bool:
        with self.connection(True) as db:
            # Every physical call is metered. Only the current lease can deliver evidence.
            accepted = self._holds_lease(db, run)
            receipt_run = run["id"]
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
                            "UPDATE tool_calls SET status=? WHERE seq=?", (status, existing["seq"])
                        )
                        record(
                            db, receipt_run, "tool_result",
                            {"name": name, "status": status, "receipt": existing["seq"]},
                        )
                        return True
                    return accepted and existing["status"] != "superseded"
            evidence: Row = {}
            if framework and file_evidence and accepted:
                source = db.execute(
                    """SELECT json_extract(e.data,'$.receipt') FROM run_events e
                       JOIN runs r ON r.id=e.run WHERE r.task=? AND e.kind='tool_result_saved'
                       AND json_extract(e.data,'$.path')=? ORDER BY e.seq DESC LIMIT 1""",
                    (run["task"], file_evidence["path"]),
                ).fetchone()
                if source:
                    evidence = file_evidence | {"source_receipt": source[0]}
            receipt_status = status if accepted else "superseded"
            srv_name, rem_name = self._tool_snapshot_names(
                db, receipt_run, name, framework=bool(framework)
            )
            cursor = db.execute(
                """INSERT INTO tool_calls(
                       run,name,args,result,status,model_turn,call_id,framework,
                       server_name,remote_name
                   ) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    receipt_run,
                    name,
                    json.dumps(args | evidence, ensure_ascii=False),
                    json.dumps(result, ensure_ascii=False),
                    receipt_status,
                    model_turn,
                    call_id,
                    framework,
                    srv_name,
                    rem_name,
                ),
            )

            record(
                db,
                receipt_run,
                "tool_result",
                {"name": name, "status": receipt_status, "receipt": cursor.lastrowid}
                | evidence | ({} if accepted else {"outcome": status}),
            )
            return accepted

    def workspace_usage(self, user: Row) -> Usage:
        with self.connection() as db:
            return measure(
                db,
                workspace_member=(user["ws"], user["id"]),
                channel_scope=self._authorized_channel_scope(user),
            )

    def tasks(self, user: Row) -> list[Row]:
        is_admin, allowed_repos = self._authorized_channel_scope(user)
        if allowed_repos:
            repo_ph = ",".join("?" for _ in allowed_repos)
            repo_pred = f"ct.repo IN ({repo_ph})"
            repo_args: tuple[object, ...] = allowed_repos
        else:
            repo_pred = "0"
            repo_args = ()
        with self.connection() as db:
            return [
                route_state(dict(t)) | {"usage": measure(db, task=t["id"], include_children=True).model_dump()}
                for t in db.execute(
                    f"""SELECT tasks.*,a.display_name AS agent_name, creator.username AS creator_name,
                           ct.provider AS channel_provider, ct.repo AS channel_repo,
                           ct.item_number AS channel_item_number, ct.item_kind AS channel_item_kind,
                           (SELECT MAX(e.created) FROM runs r JOIN run_events e ON e.run=r.id
                               WHERE r.task=tasks.id AND (e.kind='assigned' OR
                                   (e.kind='failed' AND EXISTS(
                                       SELECT 1 FROM pending_routes p WHERE p.run=r.id)))) AS routing_time,
                           COALESCE((SELECT MAX(e.created) FROM runs r JOIN run_events e ON e.run=r.id
                               WHERE r.task IN (SELECT tasks.id UNION ALL
                                   SELECT child_task FROM delegation_links WHERE parent_task=tasks.id)
                           ), tasks.created) AS last_activity_at,
                           (SELECT text FROM messages WHERE task=tasks.id AND role='user' ORDER BY seq LIMIT 1) AS prompt,
                           latest.text AS preview, reply.state AS preview_state,
                           EXISTS(SELECT 1 FROM pending_routes p WHERE p.task=tasks.id) AS pending_selection
                           FROM tasks JOIN agents a ON a.id=tasks.agent_id
                           JOIN users creator ON creator.id=tasks.owner
                           LEFT JOIN channel_threads ct ON ct.task=tasks.id
                           LEFT JOIN messages latest ON latest.seq=(
                               SELECT MAX(seq) FROM messages WHERE task=tasks.id AND role='assistant')
                           LEFT JOIN runs reply ON reply.id=latest.run
                           WHERE tasks.ws=?
                           AND NOT EXISTS (SELECT 1 FROM delegated_tasks d WHERE d.child_task=tasks.id)
                           AND (
                               (ct.task IS NULL AND EXISTS(
                                   SELECT 1 FROM task_members m WHERE m.task=tasks.id AND m.member=?
                               ))
                               OR (ct.task IS NOT NULL AND (? OR tasks.owner=? OR {repo_pred}))
                           )
                           ORDER BY tasks.created DESC, tasks.id""",
                    (user["ws"], user["id"], 1 if is_admin else 0, user["id"], *repo_args),
                )
            ]

    def thread(self, user: Row, thread_id: str) -> Row:
        from .channels import is_workspace_admin, load_channel_map

        with self.connection() as db:
            t = one(
                db,
                """SELECT t.*,EXISTS(SELECT 1 FROM pending_routes p WHERE p.task=t.id) AS pending_selection,
                          a.display_name AS agent_name, creator.username AS creator_name,
                          parent.thread_id AS parent_thread_id, caller.id AS caller_id,
                          caller.display_name AS caller_name,d.outcome_run IS NOT NULL AS assignment_closed,
                          ct.provider AS channel_provider, ct.repo AS channel_repo,
                          ct.item_number AS channel_item_number, ct.item_kind AS channel_item_kind,
                          CASE WHEN t.question_id IS NOT NULL THEN (
                              SELECT json_extract(e.data,'$.question_options')
                              FROM runs r JOIN run_events e ON e.run=r.id
                              WHERE r.task=t.id AND e.kind='waiting'
                              AND json_extract(e.data,'$.question_id')=t.question_id
                          ) END AS question_options
                   FROM tasks t JOIN agents a ON a.id=t.agent_id
                   JOIN users creator ON creator.id=t.owner
                   LEFT JOIN delegated_tasks d ON d.child_task=t.id
                   LEFT JOIN delegation_batches b ON b.dispatch_run=d.batch
                   LEFT JOIN tasks parent ON parent.id=b.parent_task
                   LEFT JOIN agents caller ON caller.id=parent.agent_id
                   LEFT JOIN channel_threads ct ON ct.task=COALESCE(b.parent_task, t.id)
                   WHERE t.thread_id=? AND t.ws=?""",
                (thread_id, user["ws"]),
            )
            if not self._can_access_task_row(
                db, user, str(t["id"]), str(t["ws"]), str(t["owner"])
            ):
                raise Problem(404, "not_found")
            is_channel_thread = t["channel_repo"] is not None
            if is_channel_thread:
                snap = load_channel_map()
                repo_users = (
                    snap.repo_members.get(str(t["channel_repo"]).lower(), frozenset())
                    if snap.status == "ok"
                    else frozenset()
                )
                all_ws_users = [
                    dict(u)
                    for u in db.execute(
                        "SELECT id,ws,username FROM users WHERE ws=? ORDER BY (id=?) DESC,username",
                        (user["ws"], t["owner"]),
                    ).fetchall()
                ]
                members_list = [
                    {"id": u["id"], "username": u["username"]}
                    for u in all_ws_users
                    if is_workspace_admin(u)
                    or u["id"] == t["owner"]
                    or u["username"] in repo_users
                ]
            else:
                members_list = [
                    dict(member)
                    for member in db.execute(
                        """SELECT u.id,u.username FROM effective_task_members m JOIN users u ON u.id=m.member
                           WHERE m.task=? ORDER BY (u.id=?) DESC,u.username""",
                        (t["id"], t["owner"]),
                    )
                ]
            messages = db.execute(
                """SELECT m.seq,m.role,m.text,m.run,m.created,m.time_source,r.state AS run_state,
                          u.id AS author_id,u.username AS author_name
                   FROM messages m JOIN runs r ON m.run=r.id
                   LEFT JOIN users u ON m.role='user' AND u.id=r.author
                   WHERE m.task=? ORDER BY m.seq""",
                (t["id"],),
            )
            calls = db.execute(
                """SELECT c.seq, c.run, c.name, c.args, c.result, c.status,
                          c.model_turn, c.call_id, c.framework,
                          COALESCE(c.server_name, s.name) AS server_name,
                          COALESCE(c.remote_name, mt.name) AS remote_name
                   FROM tool_calls c JOIN runs r ON c.run=r.id
                   LEFT JOIN mcp_tools mt ON mt.id=c.name
                   LEFT JOIN mcp_servers s ON s.id=mt.server AND s.ws=r.ws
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
            unverified_seqs: dict[int, Row] = {}
            for ev in db.execute(
                """SELECT e.kind, e.data FROM run_events e JOIN runs r ON r.id=e.run
                   WHERE r.task=? AND e.kind IN ('failed','completed')""",
                (t["id"],),
            ):
                ev_data = json.loads(ev["data"])
                if ev["kind"] == "failed" and ev_data.get("draft_message_seq"):
                    unverified_seqs[int(ev_data["draft_message_seq"])] = {
                        "unverified": True,
                        "failure_error": ev_data.get("error"),
                    }
                elif ev["kind"] == "completed" and ev_data.get("unverified_message_seq"):
                    unverified_seqs[int(ev_data["unverified_message_seq"])] = {
                        "unverified": True,
                        "rubric_result": ev_data.get("rubric_result"),
                    }
            for msg in history:
                if msg["seq"] in unverified_seqs:
                    msg.update(unverified_seqs[msg["seq"]])

            can_rerun = False
            rerun_blocked_reason: str | None = None
            if t["status"] == "failed":
                last_failed = db.execute(
                    """SELECT r.id,
                              (SELECT json_extract(e.data,'$.error') FROM run_events e
                               WHERE e.run=r.id AND e.kind='failed' ORDER BY e.seq DESC LIMIT 1) AS err
                       FROM runs r WHERE r.task=? ORDER BY r.seq DESC LIMIT 1""",
                    (t["id"],),
                ).fetchone()
                if last_failed is not None:
                    if self._is_retired_pr_approval(db, str(last_failed["id"]), last_failed["err"]):
                        rerun_blocked_reason = "retired_pr_approval"
                    elif self._rerun_blocked_by_writes(
                        db, t["id"], last_failed["id"], last_failed["err"]
                    ):
                        rerun_blocked_reason = "rerun_write_outcome_unknown"
                    else:
                        can_rerun = True
            active_questions = (
                self._active_pending_questions(db, t["id"])
                if t["status"] == "waiting" and t["question_id"] is not None
                else []
            )
            active_qids = {q["question_id"] for q in active_questions if q.get("question_id")}
            if t["question_id"]:
                active_qids.add(t["question_id"])
            mcp_rows = db.execute(
                """SELECT DISTINCT s.id,s.name,s.auth,s.github,s.url,
                       (SELECT login FROM mcp_accounts a WHERE a.server=s.id AND a.member=?) AS account,
                       EXISTS(SELECT 1 FROM mcp_credentials c WHERE c.member=? AND c.server=s.id) AS connected,
                       EXISTS(SELECT 1 FROM mcp_view_choices v WHERE v.member=? AND v.thread=? AND v.server=s.id) AS viewed
                   FROM versions v,json_each(v.tools) granted
                   JOIN mcp_tools tool ON tool.id=granted.value
                   JOIN mcp_servers s ON s.id=tool.server
                   WHERE s.ws=? AND NOT s.deleted AND tool.active AND s.auth IN ('bearer','oauth') AND (
                       (v.agent=? AND v.version=?)
                       OR EXISTS (
                           SELECT 1 FROM version_delegates d
                           LEFT JOIN task_delegate_versions tdv ON tdv.task=? AND tdv.delegate=d.delegate
                           WHERE d.agent=? AND d.version=? AND v.agent=d.delegate
                           AND v.version=COALESCE(
                               tdv.version,
                               (SELECT MAX(v2.version) FROM versions v2 WHERE v2.agent=d.delegate)
                           )
                       )
                   )
                   ORDER BY s.name""",
                (
                    user["id"],
                    user["id"],
                    user["id"],
                    thread_id,
                    user["ws"],
                    t["agent_id"],
                    t["version"],
                    t["id"],
                    t["agent_id"],
                    t["version"],
                ),
            ).fetchall()
            mcp_servers: list[Row] = []
            seen_mcp: set[str] = set()
            for srv in mcp_rows:
                wait_rows = db.execute(
                    "SELECT question,invalidated FROM mcp_waits WHERE server=? AND member=? AND task=? ORDER BY rowid DESC",
                    (srv["id"], user["id"], t["id"]),
                ).fetchall()
                active_wait = next((w for w in wait_rows if w["question"] in active_qids), None)
                pending_q = active_wait["question"] if active_wait else None
                skip_only = bool(active_wait and active_wait["invalidated"])
                seen_mcp.add(srv["id"])
                mcp_servers.append(
                    dict(srv) | {"pending_question": pending_q, "skip_only": skip_only}
                )
            if active_qids:
                orphan_waits = db.execute(
                    """SELECT w.server,w.question,w.invalidated,s.name,s.auth,s.github,s.url,s.deleted
                       FROM mcp_waits w JOIN mcp_servers s ON s.id=w.server
                       WHERE w.member=? AND w.task=? AND s.ws=? ORDER BY w.rowid DESC""",
                    (user["id"], t["id"], user["ws"]),
                ).fetchall()
                for w in orphan_waits:
                    if w["question"] in active_qids and w["server"] not in seen_mcp:
                        seen_mcp.add(w["server"])
                        mcp_servers.append(
                            {
                                "id": w["server"],
                                "name": w["name"],
                                "auth": w["auth"],
                                "github": w["github"],
                                "url": w["url"],
                                "account": None,
                                "connected": 0,
                                "viewed": 0,
                                "pending_question": w["question"],
                                "skip_only": True,
                            }
                        )
            return route_state(t) | {
                "assignment_closed": bool(t["assignment_closed"]),
                "can_rerun": can_rerun,
                "rerun_blocked_reason": rerun_blocked_reason,
                "question_options": json.loads(t["question_options"] or "[]"),
                "pending_questions": active_questions,
                "can_invite": (
                    t["owner"] == user["id"]
                    and t["parent_thread_id"] is None
                    and not is_channel_thread
                ),
                "members": members_list,
                "mcp_servers": mcp_servers,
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
